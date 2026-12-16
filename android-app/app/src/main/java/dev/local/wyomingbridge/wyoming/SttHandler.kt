package dev.local.wyomingbridge.wyoming

import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.os.Bundle
import android.os.Handler
import android.os.ParcelFileDescriptor
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import org.json.JSONObject

/**
 * Wyoming STT handler: receives audio over TCP and injects it into the
 * on-device [SpeechRecognizer] through a pipe (RecognizerIntent.EXTRA_AUDIO_SOURCE),
 * so the phone microphone is not used at all.
 *
 * All SpeechRecognizer calls are marshalled to the main thread.
 */
class SttHandler(
    private val context: Context,
    private val mainHandler: Handler,
    initialLanguage: String,
) : WyomingServer.SessionHandler {

    @Volatile
    var language: String = initialLanguage
        private set

    private var recognizer: SpeechRecognizer? = null
    private var pipeOut: java.io.OutputStream? = null
    private var session: WyomingServer.Session? = null

    @Volatile private var listening = false

    override fun onConnect(session: WyomingServer.Session) {
        this.session = session
    }

    override fun onEvent(event: Event, session: WyomingServer.Session) {
        this.session = session
        when (event.type) {
            "describe" -> session.send(Event("info", InfoBuilder.build(knownLanguages(), emptyList())))

            "transcribe" -> {
                event.data.optString("language").takeIf { it.isNotEmpty() }?.let { language = it }
                ensureRecognizer()
            }

            "audio-start" -> startListening()

            "audio-chunk" -> {
                val payload = event.payload ?: return
                try {
                    pipeOut?.write(payload)
                } catch (e: Exception) {
                    Log.w(TAG, "Failed to write audio chunk to pipe", e)
                }
            }

            "audio-stop" -> stopListening()
        }
    }

    override fun onDisconnect(session: WyomingServer.Session) {
        stopListening()
        this.session = null
    }

    fun destroy() {
        mainHandler.post {
            recognizer?.destroy()
            recognizer = null
        }
    }

    private fun ensureRecognizer() {
        mainHandler.post {
            if (recognizer == null) {
                recognizer = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
            }
        }
    }

    private fun startListening() {
        mainHandler.post {
            val recognizer = recognizer ?: run {
                Log.w(TAG, "audio-start before recognizer was created")
                return@post
            }
            if (listening) return@post

            val pipes = ParcelFileDescriptor.createPipe()
            pipeOut = java.io.FileOutputStream(pipes[1].fileDescriptor)

            val intent =
                Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
                    putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, pipes[0])
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, SAMPLE_RATE)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, CHANNELS)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                    // Keep the session alive across pauses; it ends only when
                    // the audio pipe is closed (Wyoming audio-stop).
                    putExtra(RecognizerIntent.EXTRA_SEGMENTED_SESSION, RecognizerIntent.EXTRA_AUDIO_SOURCE)
                }
            recognizer.setRecognitionListener(listener)
            recognizer.startListening(intent)
            listening = true
            Log.i(TAG, "Recognition session started (language=$language)")
        }
    }

    private fun stopListening() {
        try {
            pipeOut?.close()
        } catch (_: Exception) {
        }
        pipeOut = null
        listening = false
    }

    private val listener =
        object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {}

            override fun onBeginningOfSpeech() {}

            override fun onRmsChanged(rmsdB: Float) {}

            override fun onBufferReceived(buffer: ByteArray?) {}

            override fun onEndOfSpeech() {}

            override fun onError(error: Int) {
                listening = false
                Log.w(TAG, "Recognition error: $error")
                session?.send(Event("error", JSONObject().put("text", "Recognition error $error").put("code", error.toString())))
            }

            override fun onResults(results: Bundle?) {
                listening = false
                val text =
                    results
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                        .orEmpty()
                Log.i(TAG, "Transcript: $text")
                session?.send(Event("transcript", JSONObject().put("text", text)))
            }

            override fun onPartialResults(partialResults: Bundle?) {
                val text =
                    partialResults
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                if (!text.isNullOrEmpty()) {
                    session?.send(Event("transcript", JSONObject().put("text", text).put("final", false)))
                }
            }

            override fun onEvent(eventType: Int, params: Bundle?) {}
        }

    companion object {
        private const val TAG = "SttHandler"
        private const val SAMPLE_RATE = 16000
        private const val CHANNELS = 1

        /** Languages commonly available on-device; used for the info payload. */
        private fun knownLanguages(): List<String> =
            listOf(
                "en-US", "en-GB", "de-DE", "fr-FR", "it-IT", "es-ES",
                "nl-NL", "pl-PL", "pt-PT", "pt-BR", "ru-RU", "tr-TR",
            )
    }
}