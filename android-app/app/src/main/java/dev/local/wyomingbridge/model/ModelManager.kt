package dev.local.wyomingbridge.model

import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.speech.ModelDownloadListener
import android.speech.RecognitionSupport
import android.speech.RecognitionSupportCallback
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import java.util.concurrent.Executors

/**
 * Queries on-device speech recognition support and triggers downloads of
 * missing language packs (STT). TTS data is installed through the system
 * TTS engine settings.
 */
class ModelManager(private val context: Context) {

    private val executor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    /**
     * Checks which languages are installed, pending and supported on-device.
     */
    fun checkSupport(callback: (RecognitionSupport) -> Unit) {
        mainHandler.post {
            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            val recognizer = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
            recognizer.checkRecognitionSupport(
                intent,
                executor,
                object : RecognitionSupportCallback {
                    override fun onError(errorCode: Int) {
                        Log.w(TAG, "checkRecognitionSupport failed: $errorCode")
                        mainHandler.post { recognizer.destroy() }
                    }

                    override fun onSupportResult(support: RecognitionSupport) {
                        callback(support)
                        mainHandler.post { recognizer.destroy() }
                    }
                },
            )
        }
    }

    /** Downloads the given language packs in the background. */
    fun downloadModels(languages: List<String>, listener: OnModelDownloadListener) {
        val intent =
            Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                // triggerModelDownload() evaluates EXTRA_LANGUAGE (singular).
                // EXTRA_LANGUAGE_PREFERENCE alone is ignored by the on-device
                // engine, which then falls back to the system default language
                // (showing a "Download English (US) update" dialog). Set both.
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, languages.firstOrNull().orEmpty())
                putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                putStringArrayListExtra(
                    RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE,
                    ArrayList(languages),
                )
            }
        val recognizer = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            recognizer.triggerModelDownload(
                intent,
                executor,
                object : ModelDownloadListener {
                    override fun onScheduled() {
                        listener.onScheduled()
                    }

                    override fun onProgress(progress: Int) {
                        listener.onProgress(progress)
                    }

                    override fun onSuccess() {
                        listener.onComplete()
                        recognizer.destroy()
                    }

                    override fun onError(errorCode: Int) {
                        Log.w(TAG, "Model download failed: $errorCode")
                        listener.onError(errorCode)
                        recognizer.destroy()
                    }
                },
            )
        } else {
            recognizer.triggerModelDownload(intent)
            listener.onScheduled()
            recognizer.destroy()
        }
    }

    interface OnModelDownloadListener {
        fun onScheduled()

        fun onProgress(progress: Int)

        fun onComplete()

        fun onError(errorCode: Int)
    }

    companion object {
        private const val TAG = "ModelManager"
    }
}