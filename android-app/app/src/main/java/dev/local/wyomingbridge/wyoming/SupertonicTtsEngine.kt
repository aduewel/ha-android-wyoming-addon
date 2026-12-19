package dev.local.wyomingbridge.wyoming

import android.content.Context
import android.util.Log
import com.k2fsa.sherpa.onnx.GenerationConfig
import com.k2fsa.sherpa.onnx.OfflineTts
import com.k2fsa.sherpa.onnx.OfflineTtsConfig
import com.k2fsa.sherpa.onnx.OfflineTtsModelConfig
import com.k2fsa.sherpa.onnx.OfflineTtsSupertonicModelConfig
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Optional on-device Supertonic 3 INT8 TTS backend powered by sherpa-onnx.
 * Model files live under `<filesDir>/supertonic/` so the APK stays small and
 * works even when the phone is in airplane mode.
 */
object SupertonicTtsEngine {
    private const val TAG = "SupertonicTtsEngine"
    private const val VOICE_PREFIX = "supertonic-"
    private const val NUM_SPEAKERS = 10
    private const val NUM_THREADS = 2
    private const val NUM_STEPS = 5
    private const val CHUNK_BYTES = 4096

    private val ADVERTISED_LOCALES = listOf("de-DE", "en-US")
    private val EXPRESSION_TAG_REGEX =
        Regex(
            "</?(?:laugh|sigh|breath|surprise|scream|throatclear|sad|angry|cough|yawn)\\s*/?>",
            RegexOption.IGNORE_CASE,
        )
    private val CLOSING_EXPRESSION_TAG_REGEX =
        Regex(
            "</(?:laugh|sigh|breath|surprise|scream|throatclear|sad|angry|cough|yawn)\\s*>",
            RegexOption.IGNORE_CASE,
        )
    private val MULTI_SPACE_REGEX = Regex("\\s{2,}")

    private val REQUIRED_FILES =
        listOf(
            "duration_predictor.int8.onnx",
            "text_encoder.int8.onnx",
            "vector_estimator.int8.onnx",
            "vocoder.int8.onnx",
            "tts.json",
            "unicode_indexer.bin",
            "voice.bin",
        )

    @Volatile private var cachedTts: OfflineTts? = null

    fun modelDir(context: Context): File = File(context.filesDir, "supertonic")

    fun isAvailable(context: Context): Boolean {
        val dir = modelDir(context)
        return REQUIRED_FILES.all { File(dir, it).exists() }
    }

    fun isSupertonicVoice(voiceName: String): Boolean = voiceName.startsWith(VOICE_PREFIX)

    /**
     * Parses `supertonic-<locale>-s<sid>` (e.g. `supertonic-de-DE-s0` -> `("de", 0)`).
     */
    fun parseVoiceId(voiceName: String): Pair<String, Int>? {
        if (!isSupertonicVoice(voiceName)) return null
        val rest = voiceName.removePrefix(VOICE_PREFIX)
        val idx = rest.lastIndexOf("-s")
        if (idx <= 0) return null
        val locale = rest.substring(0, idx)
        val sid = rest.substring(idx + 2).toIntOrNull()?.coerceIn(0, NUM_SPEAKERS - 1) ?: return null
        val lang = locale.substringBefore('-').lowercase().ifEmpty { "en" }
        return lang to sid
    }

    /**
     * Strips all 10 Supertonic inline expression tags (including accidental closing
     * or self-closing variants like `</laugh>` / `<breath/>`) before passing text
     * to Google TTS so they are not spoken literally.
     */
    fun stripExpressionTags(text: String): String =
        EXPRESSION_TAG_REGEX.replace(text, " ").replace(MULTI_SPACE_REGEX, " ").trim()

    /**
     * Strips accidental closing tags (`</laugh>`, `</sigh>`, etc.) before passing
     * text to Supertonic 3, keeping valid standalone tags intact.
     */
    fun stripClosingExpressionTags(text: String): String =
        CLOSING_EXPRESSION_TAG_REGEX.replace(text, " ").replace(MULTI_SPACE_REGEX, " ").trim()

    fun buildVoiceEntries(): List<JSONObject> =
        buildList {
            for (locale in ADVERTISED_LOCALES) {
                for (sid in 0 until NUM_SPEAKERS) {
                    add(
                        JSONObject()
                            .put("name", "$VOICE_PREFIX$locale-s$sid")
                            .put("description", "Supertonic 3 · Voice $sid ($locale)")
                            .put("languages", JSONArray(listOf(locale)))
                            .put("quality", 500)
                            .put("latency", 100)
                            .put("installed", true),
                    )
                }
            }
        }

    @Synchronized
    private fun getOrCreate(context: Context): OfflineTts? {
        cachedTts?.let { return it }
        if (!isAvailable(context)) return null

        val dir = modelDir(context)
        val t0 = System.nanoTime()
        val cfg =
            OfflineTtsConfig(
                model = OfflineTtsModelConfig(
                    supertonic = OfflineTtsSupertonicModelConfig(
                        durationPredictor = File(dir, "duration_predictor.int8.onnx").absolutePath,
                        textEncoder = File(dir, "text_encoder.int8.onnx").absolutePath,
                        vectorEstimator = File(dir, "vector_estimator.int8.onnx").absolutePath,
                        vocoder = File(dir, "vocoder.int8.onnx").absolutePath,
                        ttsJson = File(dir, "tts.json").absolutePath,
                        unicodeIndexer = File(dir, "unicode_indexer.bin").absolutePath,
                        voiceStyle = File(dir, "voice.bin").absolutePath,
                    ),
                    numThreads = NUM_THREADS,
                    debug = false,
                    provider = "cpu",
                ),
                maxNumSentences = 1,
            )
        val tts = OfflineTts(assetManager = null, config = cfg)
        cachedTts = tts
        Log.i(TAG, "Initialized Supertonic 3 (${NUM_THREADS}T) in ${(System.nanoTime() - t0) / 1_000_000}ms")
        return tts
    }

    fun synthesize(context: Context, text: String, voiceName: String, session: WyomingServer.Session) {
        val (lang, sid) = parseVoiceId(voiceName) ?: ("de" to 0)
        val tts =
            try {
                getOrCreate(context)
            } catch (e: Exception) {
                Log.e(TAG, "Supertonic init failed", e)
                BridgeStats.recordTtsError()
                session.send(Event("error", JSONObject().put("text", "Supertonic init failed: ${e.message}")))
                return
            }
        if (tts == null) {
            BridgeStats.recordTtsError()
            session.send(Event("error", JSONObject().put("text", "Supertonic model not installed")))
            return
        }

        val startNs = System.nanoTime()
        var firstAudioNs = 0L
        var totalSamples = 0
        val rate = tts.sampleRate()
        val format = JSONObject().put("rate", rate).put("width", 2).put("channels", 1)

        try {
            val cleanText = stripClosingExpressionTags(text)
            val genCfg = GenerationConfig(sid = sid, speed = 1.0f, numSteps = NUM_STEPS, extra = mapOf("lang" to lang))
            tts.generateWithConfigAndCallback(text = cleanText, config = genCfg) { samples ->
                if (samples.isEmpty()) return@generateWithConfigAndCallback 1
                if (firstAudioNs == 0L) {
                    firstAudioNs = System.nanoTime()
                    session.send(Event("audio-start", format))
                }
                totalSamples += samples.size
                val pcm = ByteArray(samples.size * 2)
                val bb = ByteBuffer.wrap(pcm).order(ByteOrder.LITTLE_ENDIAN)
                for (s in samples) {
                    bb.putShort((s.coerceIn(-1.0f, 1.0f) * 32767.0f).toInt().toShort())
                }
                var offset = 0
                while (offset < pcm.size) {
                    val end = minOf(offset + CHUNK_BYTES, pcm.size)
                    session.send(Event("audio-chunk", JSONObject(format.toString()), pcm.copyOfRange(offset, end)))
                    offset = end
                }
                1
            }
            if (firstAudioNs == 0L) {
                BridgeStats.recordTtsError()
                session.send(Event("error", JSONObject().put("text", "Supertonic produced empty audio")))
                return
            }
            session.send(Event("audio-stop"))
            val endNs = System.nanoTime()
            val ttfbMs = (firstAudioNs - startNs) / 1_000_000
            val streamMs = (endNs - firstAudioNs) / 1_000_000
            val totalMs = (endNs - startNs) / 1_000_000
            BridgeStats.recordTtsSuccess(ttfbMs, streamMs, totalMs)
            Log.i(TAG, "Synthesized $totalSamples samples ($lang, sid=$sid) ttfb=${ttfbMs}ms total=${totalMs}ms")
        } catch (e: Exception) {
            Log.e(TAG, "Supertonic synthesis failed", e)
            BridgeStats.recordTtsError()
            session.send(Event("error", JSONObject().put("text", "Supertonic synthesis failed: ${e.message}")))
        }
    }

    @Synchronized
    fun release() {
        cachedTts?.release()
        cachedTts = null
    }
}
