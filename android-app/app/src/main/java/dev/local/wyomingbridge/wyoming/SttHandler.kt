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
import dev.local.wyomingbridge.model.ModelManager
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
    private var pipeIn: ParcelFileDescriptor? = null
    @Volatile private var session: WyomingServer.Session? = null
    @Volatile private var listeningSession: WyomingServer.Session? = null

    @Volatile private var listening = false
    @Volatile private var audioStopAtNs = 0L

    @Volatile private var stopGeneration = 0
    private var fallbackStopTask: Runnable? = null

    // The on-device recognizer streams partials but often never delivers the
    // final onResults for EXTRA_AUDIO_SOURCE streams. Cache the last non-empty
    // partial so we can finalise with it after a grace period.
    @Volatile private var lastPartialText: String? = null

    @Volatile private var finalResultSent = false

    // On-device STT language filter. The engine's `describe` must report only
    // the languages whose offline packs are actually installed, not every
    // language the recognizer claims to support. `checkRecognitionSupport`
    // answers asynchronously, so the result is cached and refreshed lazily.
    private val modelManager = ModelManager(context)

    @Volatile private var installedLanguages: List<String>? = null

    @Volatile private var lastSupportCheckMs = 0L

    init {
        refreshInstalledLanguages()
    }

    /**
     * Refresh the cached on-device language list from the recognizer, at most
     * once per [LANG_CACHE_TTL_MS]. Called at startup and whenever a client
     * asks for `describe`, so a language pack installed at runtime shows up
     * without a service restart.
     */
    private fun refreshInstalledLanguages() {
        val now = System.currentTimeMillis()
        if (now - lastSupportCheckMs < LANG_CACHE_TTL_MS) return
        lastSupportCheckMs = now
        modelManager.checkSupport { support ->
            // Cache the result even when empty: "no offline packs installed"
            // is a real state, not a missing query.
            installedLanguages = support.installedOnDeviceLanguages.orEmpty()
            Log.i(TAG, "On-device STT languages: ${installedLanguages}")
        }
    }

    override fun onConnect(session: WyomingServer.Session) {
        this.session = session
    }

    override fun onEvent(event: Event, session: WyomingServer.Session) {
        this.session = session
        when (event.type) {
            "describe" -> {
                refreshInstalledLanguages()
                val languages = installedLanguages ?: knownLanguages()
                session.send(Event("info", InfoBuilder.build(languages, emptyList())))
            }

            "transcribe" -> {
                event.data.optString("language").takeIf { it.isNotEmpty() }?.let { language = it }
                ensureRecognizer()
            }

            "audio-start" -> {
                listeningSession = session
                audioStopAtNs = 0L
                startListening()
            }

            "audio-chunk" -> {
                if (session !== listeningSession) return
                val payload = event.payload ?: return
                try {
                    pipeOut?.write(payload)
                } catch (e: Exception) {
                    Log.w(TAG, "Failed to write audio chunk to pipe", e)
                }
            }

            "audio-stop" -> {
                if (session === listeningSession) stopListening()
            }
        }
    }

    override fun onDisconnect(session: WyomingServer.Session) {
        // WyomingServer shares one SttHandler across all connections. A probe
        // (`describe`) or stale disconnect must not stop an active STT session.
        if (session === listeningSession) {
            stopListening()
            listeningSession = null
        }
        if (this.session === session) {
            this.session = null
        }
    }

    fun destroy() {
        mainHandler.post {
            recognizer?.destroy()
            recognizer = null
        }
    }

    /**
     * Debug helper: run a microphone-based recognition session (no
     * EXTRA_AUDIO_SOURCE) to tell injection problems apart from
     * decoder/language problems. Results are logged, not sent to a client.
     */
    fun micTest(offline: Boolean = true, loopback: Boolean = false) {
        Log.i(
            TAG,
            "MicTest: starting microphone session (language=$language offline=$offline loopback=$loopback)",
        )
        mainHandler.post {
            val micRecognizer = SpeechRecognizer.createSpeechRecognizer(context)
            micRecognizer.setRecognitionListener(
                object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {
                        Log.i(TAG, "MicTest: onReadyForSpeech")
                    }

                    override fun onBeginningOfSpeech() {
                        Log.i(TAG, "MicTest: onBeginningOfSpeech")
                    }

                    override fun onRmsChanged(rmsdB: Float) {
                        Log.d(TAG, "MicTest: onRmsChanged $rmsdB")
                    }

                    override fun onBufferReceived(buffer: ByteArray?) {}

                    override fun onEndOfSpeech() {
                        Log.i(TAG, "MicTest: onEndOfSpeech")
                    }

                    override fun onError(error: Int) {
                        Log.w(TAG, "MicTest: onError $error")
                        micRecognizer.destroy()
                    }

                    override fun onResults(results: Bundle?) {
                        val text =
                            results
                                ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                                ?.firstOrNull()
                        Log.i(TAG, "MicTest: onResults: $text")
                        micRecognizer.destroy()
                    }

                    override fun onPartialResults(partialResults: Bundle?) {
                        val text =
                            partialResults
                                ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                                ?.firstOrNull()
                        Log.i(TAG, "MicTest: onPartialResults: $text")
                    }

                    override fun onEvent(eventType: Int, params: Bundle?) {}
                },
            )
            val intent =
                Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
                    putExtra(
                        RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                        RecognizerIntent.LANGUAGE_MODEL_FREE_FORM,
                    )
                    putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, offline)
                    putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                    putExtra(
                        RecognizerIntent.EXTRA_ENABLE_FORMATTING,
                        RecognizerIntent.FORMATTING_OPTIMIZE_LATENCY,
                    )
                    putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
                }
            micRecognizer.startListening(intent)
            if (loopback) {
                // Play a known phrase over the speaker so the microphone
                // picks up real acoustic speech - isolates the decoder from
                // whatever the human operator may or may not say.
                mainHandler.postDelayed(
                    {
                        lateinit var tts: android.speech.tts.TextToSpeech
                        tts =
                            android.speech.tts.TextToSpeech(
                                context,
                                object : android.speech.tts.TextToSpeech.OnInitListener {
                                    override fun onInit(status: Int) {
                                        if (status == android.speech.tts.TextToSpeech.SUCCESS) {
                                            tts.language =
                                                java.util.Locale.forLanguageTag(language)
                                            tts.speak(
                                                "Hello, this is a microphone loopback test.",
                                                android.speech.tts.TextToSpeech.QUEUE_FLUSH,
                                                null,
                                                "loopback",
                                            )
                                            Log.i(TAG, "MicTest: loopback TTS spoken")
                                        } else {
                                            Log.w(TAG, "MicTest: loopback TTS init failed: $status")
                                        }
                                    }
                                },
                            )
                    },
                    1500,
                )
            }
        }
    }

    /**
     * Debug helper: dump the on-device recognition support so we can see
     * which languages are actually installed vs. only supported/pending.
     */
    fun dumpSupport() {
        modelManager.checkSupport { support ->
            Log.i(
                TAG,
                "Support: installed=${support.installedOnDeviceLanguages} " +
                    "pending=${support.pendingOnDeviceLanguages} " +
                    "supported=${support.supportedOnDeviceLanguages} " +
                    "installedOther=${support.onlineLanguages}",
            )
        }
    }

    /**
     * Debug helper: record [durationMs] from the microphone with
     * AudioRecord and report peak/RMS, to verify the mic hardware actually
     * captures sound independent of the recognizer.
     */
    fun micProbe(durationMs: Int = 3000) {
        if (context.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) !=
            android.content.pm.PackageManager.PERMISSION_GRANTED
        ) {
            Log.w(TAG, "MicProbe: RECORD_AUDIO permission not granted")
            return
        }
        Log.i(TAG, "MicProbe: recording ${durationMs}ms from microphone")
        Thread {
            try {
                val rate = 16000
                val minBuf =
                    android.media.AudioRecord.getMinBufferSize(
                        rate,
                        android.media.AudioFormat.CHANNEL_IN_MONO,
                        android.media.AudioFormat.ENCODING_PCM_16BIT,
                    )
                val rec =
                    android.media.AudioRecord(
                        android.media.MediaRecorder.AudioSource.MIC,
                        rate,
                        android.media.AudioFormat.CHANNEL_IN_MONO,
                        android.media.AudioFormat.ENCODING_PCM_16BIT,
                        maxOf(minBuf, rate / 5 * 2),
                    )
                if (rec.state != android.media.AudioRecord.STATE_INITIALIZED) {
                    Log.w(TAG, "MicProbe: AudioRecord not initialized")
                    return@Thread
                }
                rec.startRecording()
                val buf = ShortArray(rate / 5)
                var peak = 0
                var sumSq = 0L
                var count = 0
                val deadline = System.currentTimeMillis() + durationMs
                while (System.currentTimeMillis() < deadline) {
                    val n = rec.read(buf, 0, buf.size)
                    for (i in 0 until n) {
                        val v = buf[i].toInt()
                        if (kotlin.math.abs(v) > peak) peak = kotlin.math.abs(v)
                        sumSq += v.toLong() * v.toLong()
                        count++
                    }
                }
                rec.stop()
                rec.release()
                val rms = if (count > 0) kotlin.math.sqrt(sumSq.toDouble() / count) else 0.0
                Log.i(TAG, "MicProbe: peak=$peak rms=${"%.0f".format(rms)} samples=$count")
            } catch (e: Exception) {
                Log.w(TAG, "MicProbe failed", e)
            }
        }.start()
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
            // Invalidate any pending stop from a previous session.
            cancelFallbackStop()
            lastPartialText = null
            finalResultSent = false

            val pipes = ParcelFileDescriptor.createPipe()
            pipeOut = java.io.FileOutputStream(pipes[1].fileDescriptor)
            pipeIn = pipes[0]

            val intent =
                Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
                    putExtra(
                        RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                        RecognizerIntent.LANGUAGE_MODEL_FREE_FORM,
                    )
                    putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                    putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                    putExtra(
                        RecognizerIntent.EXTRA_ENABLE_FORMATTING,
                        RecognizerIntent.FORMATTING_OPTIMIZE_LATENCY,
                    )
                    putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, pipes[0])
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, SAMPLE_RATE)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, CHANNELS)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                    // Wait a consistent 1.5 s of silence before finalizing so
                    // Soda decodes the whole utterance in one onResults pass
                    // instead of cutting short.
                    putExtra(
                        RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS,
                        1500L,
                    )
                    putExtra(
                        RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS,
                        1500L,
                    )
                }
            recognizer.setRecognitionListener(listener)
            recognizer.startListening(intent)
            listening = true
            Log.i(TAG, "Recognition session started (language=$language)")
        }
    }

    private fun stopListening() {
        try {
            pipeOut?.flush()
        } catch (_: Exception) {
        }
        try {
            pipeOut?.close()
        } catch (_: Exception) {
        }
        pipeOut = null
        // Close our copy of the read end as well. Android dups the fd over
        // Binder, but keeping the original open can stop Soda from seeing a
        // clean EOF, so the pusher never finalises.
        try {
            pipeIn?.close()
        } catch (_: Exception) {
        }
        pipeIn = null
        listening = false
        audioStopAtNs = System.nanoTime()

        // The on-device recognizer streams onPartialResults but frequently
        // never delivers the final onResults for EXTRA_AUDIO_SOURCE streams.
        // Give it a short grace period; if no final result arrives, finalise
        // with the last partial instead of waiting for the long fallback.
        // Late partials arriving after the stop reschedule the deadline.
        scheduleFinalize(FINALIZE_GRACE_MS)
    }

    private fun finalizeWithLastPartial() {
        if (finalResultSent) return
        val last = lastPartialText
        val target = listeningSession ?: session
        if (!last.isNullOrEmpty()) {
            finalResultSent = true
            listeningSession = null
            val ms = if (audioStopAtNs > 0L) (System.nanoTime() - audioStopAtNs) / 1_000_000 else 0L
            BridgeStats.recordSttSuccess(ms)
            Log.i(TAG, "Finalising with last partial result: $last")
            target?.send(Event("transcript", JSONObject().put("text", last)))
        }
        mainHandler.post {
            try {
                recognizer?.cancel()
            } catch (_: Exception) {
            }
        }
    }

    private fun cancelFallbackStop() {
        stopGeneration++
        fallbackStopTask?.let { mainHandler.removeCallbacks(it) }
        fallbackStopTask = null
    }

    private fun scheduleFinalize(delayMs: Long) {
        cancelFallbackStop()
        val generation = stopGeneration
        val task =
            Runnable {
                if (generation != stopGeneration) return@Runnable
                finalizeWithLastPartial()
            }
        fallbackStopTask = task
        mainHandler.postDelayed(task, delayMs)
    }

    private val listener =
        object : RecognitionListener {
            private fun ts() = System.currentTimeMillis() % 100000

            override fun onReadyForSpeech(params: Bundle?) {
                Log.i(TAG, "[${ts()}] onReadyForSpeech")
            }

            override fun onBeginningOfSpeech() {
                Log.i(TAG, "[${ts()}] onBeginningOfSpeech")
            }

            override fun onRmsChanged(rmsdB: Float) {
                Log.d(TAG, "[${ts()}] onRmsChanged: $rmsdB")
            }

            override fun onBufferReceived(buffer: ByteArray?) {
                Log.d(TAG, "[${ts()}] onBufferReceived: ${buffer?.size}")
            }

            override fun onEndOfSpeech() {
                Log.i(TAG, "[${ts()}] onEndOfSpeech")
            }

            override fun onError(error: Int) {
                listening = false
                cancelFallbackStop()
                if (error == SpeechRecognizer.ERROR_SERVER_DISCONNECTED || error == SpeechRecognizer.ERROR_CLIENT) {
                    try {
                        recognizer?.destroy()
                    } catch (_: Exception) {
                    }
                    recognizer = null
                }
                if (finalResultSent) return
                Log.w(TAG, "[${ts()}] Recognition error: $error")
                val target = listeningSession ?: session
                // If we already have a usable partial transcript, deliver it
                // as the final result instead of an error: the on-device
                // recognizer often errors after streaming complete partials.
                val last = lastPartialText
                if (!finalResultSent && !last.isNullOrEmpty()) {
                    finalResultSent = true
                    listeningSession = null
                    val ms = if (audioStopAtNs > 0L) (System.nanoTime() - audioStopAtNs) / 1_000_000 else 0L
                    BridgeStats.recordSttSuccess(ms)
                    Log.i(TAG, "[${ts()}] Using last partial as final after error $error: $last")
                    target?.send(Event("transcript", JSONObject().put("text", last)))
                    return
                }
                listeningSession = null
                BridgeStats.recordSttError()
                val text =
                    if (error == SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE) {
                        "Language '$language' is not installed on-device - install the offline language pack first"
                    } else {
                        "Recognition error $error"
                    }
                target?.send(Event("error", JSONObject().put("text", text).put("code", error.toString())))
            }

            override fun onResults(results: Bundle?) {
                listening = false
                cancelFallbackStop()
                if (finalResultSent) return
                finalResultSent = true
                val target = listeningSession ?: session
                listeningSession = null
                val text =
                    results
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                        ?.trim()
                        .orEmpty()
                        // Soda frequently delivers an empty final result for
                        // EXTRA_AUDIO_SOURCE streams even though partials were
                        // streamed — fall back to the last partial.
                        .ifEmpty { lastPartialText.orEmpty() }
                val ms = if (audioStopAtNs > 0L) (System.nanoTime() - audioStopAtNs) / 1_000_000 else 0L
                BridgeStats.recordSttSuccess(ms)
                Log.i(TAG, "[${ts()}] onResults: $text")
                target?.send(Event("transcript", JSONObject().put("text", text)))
            }

            override fun onPartialResults(partialResults: Bundle?) {
                val text =
                    partialResults
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                        ?.trim()
                Log.i(TAG, "[${ts()}] onPartialResults: $text")
                if (!text.isNullOrEmpty()) {
                    lastPartialText = text
                    // Do not send a Wyoming "transcript" event on partials:
                    // Wyoming treats the first "transcript" event as final and
                    // immediately ends the STT session.
                    // A partial arriving after audio-stop means Soda is still
                    // decoding the tail: push the finalize deadline out so we
                    // do not cut the transcript short.
                    if (!listening) scheduleFinalize(FINALIZE_GRACE_MS)
                }
            }

            override fun onEvent(eventType: Int, params: Bundle?) {}
        }

    companion object {
        private const val TAG = "SttHandler"
        private const val SAMPLE_RATE = 16000
        private const val CHANNELS = 1
        // Grace period after audio-stop (or after a late partial result that
        // arrives post-stop) before finalising with the last partial, in case
        // the recognizer never delivers onResults.
        private const val FINALIZE_GRACE_MS = 1500L

        // How long the cached on-device STT language list stays valid before
        // it is refreshed from the recognizer (covers packs installed at runtime).
        private const val LANG_CACHE_TTL_MS = 30_000L

        /** Languages commonly available on-device; used for the info payload. */
        private fun knownLanguages(): List<String> =
            listOf(
                "en-US", "en-GB", "de-DE", "fr-FR", "it-IT", "es-ES",
                "nl-NL", "pl-PL", "pt-PT", "pt-BR", "ru-RU", "tr-TR",
            )
    }
}