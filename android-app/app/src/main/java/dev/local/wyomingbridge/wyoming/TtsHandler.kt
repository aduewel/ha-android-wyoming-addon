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
        return engine.voices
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
    }

    private fun synthesize(
        text: String,
        voiceName: String,
        session: WyomingServer.Session,
        retried: Boolean = false,
    ) {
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
            engine.setOnUtteranceProgressListener(
                object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {}

                    override fun onDone(utteranceId: String?) {
                        ioExecutor.execute { streamWav(file, session) }
                    }

                    @Deprecated("Deprecated in Java")
                    override fun onError(utteranceId: String?) {
                        file.delete()
                        session.send(Event("error", JSONObject().put("text", "Synthesis failed")))
                    }

                    override fun onError(utteranceId: String?, errorCode: Int) {
                        file.delete()
                        if (!retried && (errorCode == TextToSpeech.ERROR_SERVICE || errorCode == TextToSpeech.ERROR)) {
                            Log.w(TAG, "Synthesis error $errorCode; re-initializing TTS and retrying")
                            reinitTts(
                                onReady = { synthesize(text, voiceName, session, retried = true) },
                                onFailed = {
                                    session.send(
                                        Event("error", JSONObject().put("text", "Synthesis failed: $errorCode").put("code", errorCode.toString())),
                                    )
                                },
                            )
                        } else {
                            session.send(
                                Event("error", JSONObject().put("text", "Synthesis failed: $errorCode").put("code", errorCode.toString())),
                            )
                        }
                    }
                },
            )
            val queued = engine.synthesizeToFile(text, null, file, utteranceId)
            if (queued != TextToSpeech.SUCCESS) {
                file.delete()
                if (!retried) {
                    Log.w(TAG, "synthesizeToFile returned $queued; re-initializing TTS and retrying")
                    reinitTts(
                        onReady = { synthesize(text, voiceName, session, retried = true) },
                        onFailed = { session.send(Event("error", JSONObject().put("text", "Synthesis failed: $queued"))) },
                    )
                } else {
                    session.send(Event("error", JSONObject().put("text", "Synthesis failed: $queued")))
                }
            }
        }
    }

    private fun streamWav(file: File, session: WyomingServer.Session) {
        try {
            RandomAccessFile(file, "r").use { raf ->
                Log.d(TAG, "WAV file ${file.name}: length=${raf.length()}")
                val riff = ByteArray(12)
                raf.readFully(riff)
                if (String(riff, 0, 4) != "RIFF" || String(riff, 8, 4) != "WAVE") {
                    session.send(Event("error", JSONObject().put("text", "Unexpected WAV header")))
                    return
                }

                var rate = 0
                var channels = 0
                var bits = 0
                var dataOffset = -1L
                var dataLength = 0

                chunks@ while (true) {
                    val chunkHeader = ByteArray(8)
                    if (raf.read(chunkHeader) != 8) break
                    val chunkId = String(chunkHeader, 0, 4)
                    val chunkSize =
                        ByteBuffer.wrap(chunkHeader, 4, 4).order(ByteOrder.LITTLE_ENDIAN).int
                    val chunkStart = raf.filePointer - 8
                    Log.d(TAG, "WAV chunk '$chunkId' size=$chunkSize at $chunkStart")
                    when (chunkId) {
                        "fmt " -> {
                            val fmt = ByteArray(chunkSize)
                            raf.readFully(fmt)
                            channels = ByteBuffer.wrap(fmt, 2, 2).order(ByteOrder.LITTLE_ENDIAN).short.toInt()
                            rate = ByteBuffer.wrap(fmt, 4, 4).order(ByteOrder.LITTLE_ENDIAN).int
                            bits = ByteBuffer.wrap(fmt, 14, 2).order(ByteOrder.LITTLE_ENDIAN).short.toInt()
                        }
                        "data" -> {
                            dataOffset = raf.filePointer
                            dataLength = chunkSize
                            // The audio payload follows immediately. Stop parsing
                            // chunks here: otherwise the raw audio bytes are
                            // misread as a chunk header whose (often negative)
                            // size makes the seek() below throw "offset < 0".
                            break@chunks
                        }
                    }
                    // Word-aligned; position relative to the chunk start.
                    if (chunkId != "data") {
                        raf.seek(chunkStart + 8 + chunkSize + (chunkSize % 2))
                    }
                }

                if (dataOffset < 0 || rate == 0) {
                    session.send(Event("error", JSONObject().put("text", "WAV has no data chunk")))
                    return
                }
                if (dataLength <= 0) {
                    // A zero-sized data chunk means "audio runs to end of file".
                    dataLength = (raf.length() - dataOffset).toInt()
                }

                val width = bits / 8
                val chunkFormat =
                    JSONObject()
                        .put("rate", rate)
                        .put("width", width)
                        .put("channels", channels)

                session.send(Event("audio-start", JSONObject(chunkFormat.toString())))
                raf.seek(dataOffset)
                val buffer = ByteArray(CHUNK_SIZE)
                var remaining = dataLength.toLong()
                while (remaining > 0) {
                    val wanted = minOf(buffer.size.toLong(), remaining).toInt()
                    val read = raf.read(buffer, 0, wanted)
                    if (read <= 0) break
                    session.send(
                        Event(
                            "audio-chunk",
                            JSONObject(chunkFormat.toString()),
                            buffer.copyOf(read),
                        ),
                    )
                    remaining -= read
                }
                session.send(Event("audio-stop"))
            }
        } catch (e: Exception) {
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
        private const val CHUNK_SIZE = 4096
    }
}