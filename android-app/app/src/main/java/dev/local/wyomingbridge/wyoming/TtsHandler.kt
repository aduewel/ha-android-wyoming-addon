package dev.local.wyomingbridge.wyoming

import android.content.Context
import android.os.Handler
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.Executors

/**
 * Wyoming TTS handler: synthesizes text with the offline [TextToSpeech]
 * engine, streams the resulting WAV back as audio-start/audio-chunk/audio-stop
 * events.
 */
class TtsHandler(
    private val context: Context,
    private val mainHandler: Handler,
) : WyomingServer.SessionHandler {

    private var tts: TextToSpeech? = null
    private var ready = false
    private var session: WyomingServer.Session? = null
    private val ioExecutor = Executors.newSingleThreadExecutor()

    init {
        reinitTts()
        SupertonicTtsEngine.runSelfTestIfNeeded(context)
    }

    private fun reinitTts(
        onReady: (() -> Unit)? = null,
        onFailed: (() -> Unit)? = null,
    ) {
        mainHandler.post {
            try {
                tts?.stop()
                tts?.shutdown()
            } catch (_: Exception) {
            }
            tts = null
            ready = false
            tts =
                TextToSpeech(context) { status ->
                    ready = status == TextToSpeech.SUCCESS
                    if (ready) {
                        Log.i(TAG, "TextToSpeech initialized")
                        onReady?.invoke()
                    } else {
                        Log.e(TAG, "TextToSpeech init failed: $status")
                        onFailed?.invoke()
                    }
                }
        }
    }

    override fun onConnect(session: WyomingServer.Session) {
        this.session = session
    }

    override fun onEvent(event: Event, session: WyomingServer.Session) {
        this.session = session
        when (event.type) {
            "describe" -> session.send(Event("info", InfoBuilder.build(emptyList(), installedVoices())))

            "synthesize" -> {
                val text = event.data.optString("text")
                if (text.isEmpty()) {
                    session.send(Event("error", JSONObject().put("text", "Empty synthesize request")))
                    return
                }
                val voiceName = event.data.optJSONObject("voice")?.optString("name").orEmpty()
                synthesize(text, voiceName, session)
            }
        }
    }

    override fun onDisconnect(session: WyomingServer.Session) {
        this.session = null
    }

    fun destroy() {
        ioExecutor.shutdown()
        SupertonicTtsEngine.release()
        mainHandler.post {
            tts?.stop()
            tts?.shutdown()
            tts = null
        }
    }

    /** Offline voices currently installed on the device.
     *
     * Google TTS reports every supported language as available via
     * [TextToSpeech.isLanguageAvailable] and even sets
     * [Voice.isNetworkConnectionRequired] to false, so those alone do not
     * tell whether the offline data is actually on the device. The reliable
     * signal is the [Voice.features] set containing
     * [TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED] ("notInstalled"). The
     * legacy `xx-XX-language` alias voices are hidden as well: they only
     * point at one of the neural `-local` voices and clutter the Home
     * Assistant picker. Each entry carries a readable [VoiceNaming]
     * description while `name` stays the exact engine ID.
     */
    fun installedVoices(): List<JSONObject> {
        val engine = tts ?: return emptyList()
        val googleVoices =
            engine.voices
                .filter {
                    !it.isNetworkConnectionRequired &&
                        !it.features.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED) &&
                        !VoiceNaming.isLegacyAlias(it)
                }
                .sortedWith(compareBy({ it.locale.toLanguageTag() }, { -it.quality }))
                .map { voice ->
                    JSONObject()
                        .put("name", voice.name)
                        .put("description", VoiceNaming.description(voice))
                        .put("languages", JSONArray(listOf(voice.locale.toLanguageTag())))
                        .put("quality", voice.quality)
                        .put("latency", voice.latency)
                        .put("installed", true)
                }
        return if (SupertonicTtsEngine.isAvailable(context)) {
            googleVoices + SupertonicTtsEngine.buildVoiceEntries()
        } else {
            SupertonicTtsEngine.runSelfTestIfNeeded(context)
            googleVoices
        }
    }

    private fun synthesize(
        text: String,
        voiceName: String,
        session: WyomingServer.Session,
        retried: Boolean = false,
    ) {
        if (SupertonicTtsEngine.isSupertonicVoice(voiceName)) {
            ioExecutor.execute { SupertonicTtsEngine.synthesize(context, text, voiceName, session) }
            return
        }
        val cleanText = SupertonicTtsEngine.stripExpressionTags(text)
        mainHandler.post {
            val engine = tts
            if (engine == null || !ready) {
                if (!retried) {
                    Log.w(TAG, "TextToSpeech not ready; re-initializing and retrying")
                    reinitTts(
                        onReady = { synthesize(text, voiceName, session, retried = true) },
                        onFailed = { session.send(Event("error", JSONObject().put("text", "TextToSpeech not ready"))) },
                    )
                } else {
                    session.send(Event("error", JSONObject().put("text", "TextToSpeech not ready")))
                }
                return@post
            }
            if (voiceName.isNotEmpty()) {
                val target = engine.voices.firstOrNull { it.name == voiceName }
                if (target != null) {
                    val res = engine.setVoice(target)
                    if (res != TextToSpeech.SUCCESS) {
                        Log.w(TAG, "setVoice($voiceName) returned $res")
                    }
                } else {
                    Log.w(TAG, "Voice not found on engine: $voiceName")
                }
            }
            val file = File.createTempFile("wyoming-tts", ".wav", context.cacheDir)
            val utteranceId = "wyoming-${System.nanoTime()}"
            val synthStartNs = System.nanoTime()
            engine.setOnUtteranceProgressListener(
                object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {}

                    override fun onDone(utteranceId: String?) {
                        val synthDoneNs = System.nanoTime()
                        ioExecutor.execute { streamWav(file, session, synthStartNs, synthDoneNs) }
                    }

                    @Deprecated("Deprecated in Java")
                    override fun onError(utteranceId: String?) {
                        file.delete()
                        BridgeStats.recordTtsError()
                        session.send(Event("error", JSONObject().put("text", "Synthesis failed")))
                    }

                    override fun onError(utteranceId: String?, errorCode: Int) {
                        file.delete()
                        if (!retried && (errorCode == TextToSpeech.ERROR_SERVICE || errorCode == TextToSpeech.ERROR)) {
                            Log.w(TAG, "Synthesis error $errorCode; re-initializing TTS and retrying")
                            reinitTts(
                                onReady = { synthesize(text, voiceName, session, retried = true) },
                                onFailed = {
                                    BridgeStats.recordTtsError()
                                    session.send(
                                        Event("error", JSONObject().put("text", "Synthesis failed: $errorCode").put("code", errorCode.toString())),
                                    )
                                },
                            )
                        } else {
                            BridgeStats.recordTtsError()
                            session.send(
                                Event("error", JSONObject().put("text", "Synthesis failed: $errorCode").put("code", errorCode.toString())),
                            )
                        }
                    }
                },
            )
            val queued = engine.synthesizeToFile(cleanText, null, file, utteranceId)
            if (queued != TextToSpeech.SUCCESS) {
                file.delete()
                if (!retried) {
                    Log.w(TAG, "synthesizeToFile returned $queued; re-initializing TTS and retrying")
                    reinitTts(
                        onReady = { synthesize(text, voiceName, session, retried = true) },
                        onFailed = {
                            BridgeStats.recordTtsError()
                            session.send(Event("error", JSONObject().put("text", "Synthesis failed: $queued")))
                        },
                    )
                } else {
                    BridgeStats.recordTtsError()
                    session.send(Event("error", JSONObject().put("text", "Synthesis failed: $queued")))
                }
            }
        }
    }

    private fun streamWav(
        file: File,
        session: WyomingServer.Session,
        synthStartNs: Long,
        synthDoneNs: Long,
    ) {
        try {
            val streamStartNs = System.nanoTime()
            val fmt = WavStreamer.stream(file, session)
            val doneNs = System.nanoTime()
            BridgeStats.recordTtsSuccess(
                synthMs = (synthDoneNs - synthStartNs) / 1_000_000,
                streamMs = (doneNs - streamStartNs) / 1_000_000,
                totalMs = (doneNs - synthStartNs) / 1_000_000,
            )
            Log.d(TAG, "Streamed ${file.name}: ${fmt.rate} Hz, ${fmt.width * 8}-bit, ${fmt.channels} ch")
        } catch (e: Exception) {
            BridgeStats.recordTtsError()
            Log.e(TAG, "Failed to stream WAV", e)
            try {
                session.send(Event("error", JSONObject().put("text", "Failed to stream audio: ${e.message}")))
            } catch (_: Exception) {
            }
        } finally {
            file.delete()
        }
    }

    companion object {
        private const val TAG = "TtsHandler"
    }
}