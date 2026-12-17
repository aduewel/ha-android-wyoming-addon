package dev.local.wyomingbridge

import android.app.Activity
import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Color
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.Spinner
import android.widget.TextView
import dev.local.wyomingbridge.model.ModelManager

/**
 * Status screen: shows whether the STT/TTS bridge service is running, lists
 * the on-device recognition (STT) languages with an installer, and shows the
 * installed offline synthesis (TTS) voices. STT and TTS use separate engines
 * and separate language packs. The add-on starts the service via adb; the
 * buttons here are for manual control and debugging.
 */
class MainActivity : Activity() {

    private lateinit var serviceStatusText: TextView
    private lateinit var statusDot: View
    private lateinit var installedLanguagesText: TextView
    private lateinit var installStatusText: TextView
    private lateinit var ttsStatusText: TextView
    private lateinit var languageSpinner: Spinner
    private lateinit var installButton: Button

    private val modelManager by lazy { ModelManager(this) }

    private var tts: TextToSpeech? = null
    private var ttsReady = false

    private val handler = android.os.Handler(android.os.Looper.getMainLooper())

    /** Polls the service state so the status never goes stale. */
    private val statusPoll =
        object : Runnable {
            override fun run() {
                refreshServiceStatus()
                handler.postDelayed(this, 2000)
            }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        serviceStatusText = findViewById(R.id.serviceStatusText)
        statusDot = findViewById(R.id.statusDot)
        installedLanguagesText = findViewById(R.id.installedLanguagesText)
        installStatusText = findViewById(R.id.installStatusText)
        ttsStatusText = findViewById(R.id.ttsStatusText)
        languageSpinner = findViewById(R.id.languageSpinner)
        installButton = findViewById(R.id.installButton)

        findViewById<Button>(R.id.startButton).setOnClickListener {
            val intent =
                Intent(this, BridgeService::class.java)
                    .putExtra(BridgeService.EXTRA_STT_PORT, BridgeService.DEFAULT_STT_PORT)
                    .putExtra(BridgeService.EXTRA_TTS_PORT, BridgeService.DEFAULT_TTS_PORT)
            startForegroundService(intent)
            // The service starts asynchronously; refresh after it is up.
            serviceStatusText.postDelayed({ refreshServiceStatus() }, 600)
        }

        findViewById<Button>(R.id.stopButton).setOnClickListener {
            stopService(Intent(this, BridgeService::class.java))
            serviceStatusText.postDelayed({ refreshServiceStatus() }, 400)
        }

        installButton.setOnClickListener { installSelectedLanguage() }

        initTtsStatus()
    }

    override fun onResume() {
        super.onResume()
        refreshServiceStatus()
        refreshLanguages()
        handler.post(statusPoll)
    }

    override fun onPause() {
        handler.removeCallbacks(statusPoll)
        super.onPause()
    }

    override fun onDestroy() {
        tts?.shutdown()
        tts = null
        super.onDestroy()
    }

    private fun refreshServiceStatus() {
        if (BridgeService.isRunning) {
            serviceStatusText.text =
                getString(
                    R.string.service_running,
                    describeServer("STT", BridgeService.sttPort, BridgeService.sttServer),
                    describeServer("TTS", BridgeService.ttsPort, BridgeService.ttsServer),
                )
            val green = Color.parseColor("#2E7D32")
            statusDot.backgroundTintList = ColorStateList.valueOf(green)
            serviceStatusText.setTextColor(green)
        } else {
            serviceStatusText.setText(R.string.service_stopped)
            val gray = Color.parseColor("#9E9E9E")
            statusDot.backgroundTintList = ColorStateList.valueOf(gray)
            serviceStatusText.setTextColor(gray)
        }
    }

    /** Per-server status line: name, port, listening state and client count. */
    private fun describeServer(
        name: String,
        port: Int,
        server: dev.local.wyomingbridge.wyoming.WyomingServer?,
    ): String {
        val base = "$name :$port"
        if (server == null || !server.listening) return "$base down"
        val clients = server.clientCount
        return if (clients > 0) "$base ($clients client" + if (clients > 1) "s)" else ")" else base
    }

    private fun refreshLanguages() {
        modelManager.checkSupport { support ->
            val installed = support.installedOnDeviceLanguages.orEmpty()
            val supported = support.supportedOnDeviceLanguages.orEmpty()
            val installable = supported.filterNot { installed.contains(it) }.sorted()

            runOnUiThread {
                installedLanguagesText.text =
                    if (installed.isEmpty()) {
                        getString(R.string.no_languages_installed)
                    } else {
                        getString(R.string.installed_languages, installed.joinToString(", "))
                    }

                val adapter =
                    ArrayAdapter(this, android.R.layout.simple_spinner_item, installable)
                adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
                languageSpinner.adapter = adapter
                languageSpinner.onItemSelectedListener =
                    object : AdapterView.OnItemSelectedListener {
                        override fun onItemSelected(
                            parent: AdapterView<*>?,
                            view: View?,
                            position: Int,
                            id: Long,
                        ) = Unit

                        override fun onNothingSelected(parent: AdapterView<*>?) = Unit
                    }
            }
        }
    }

    private fun installSelectedLanguage() {
        val language = languageSpinner.selectedItem as? String
        if (language.isNullOrEmpty()) return

        installButton.isEnabled = false
        installStatusText.visibility = View.VISIBLE
        installStatusText.text = getString(R.string.installing, language)

        modelManager.downloadModels(
            listOf(language),
            object : ModelManager.OnModelDownloadListener {
                override fun onScheduled() {
                    runOnUiThread {
                        installStatusText.setText(R.string.install_scheduled)
                    }
                }

                override fun onProgress(progress: Int) {
                    runOnUiThread {
                        installStatusText.text =
                            if (progress in 0..100) {
                                getString(R.string.installing_progress, language, progress)
                            } else {
                                getString(R.string.installing, language)
                            }
                    }
                }

                override fun onComplete() {
                    runOnUiThread {
                        installStatusText.text = getString(R.string.install_complete, language)
                        installButton.isEnabled = true
                        refreshLanguages()
                    }
                }

                override fun onError(errorCode: Int) {
                    runOnUiThread {
                        installStatusText.text = getString(R.string.install_error, errorCode)
                        installButton.isEnabled = true
                    }
                }
            },
        )
    }

    /** Query the TTS engine for installed offline voices (separate from STT). */
    private fun initTtsStatus() {
        ttsStatusText.setText(R.string.tts_not_ready)
        tts =
            TextToSpeech(this) { status ->
                ttsReady = status == TextToSpeech.SUCCESS
                runOnUiThread { refreshTtsStatus() }
            }
    }

    private fun refreshTtsStatus() {
        val engine = tts
        if (engine == null || !ttsReady) {
            ttsStatusText.setText(R.string.tts_not_ready)
            return
        }
        val notInstalled = TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED
        val installed =
            engine.voices.filter {
                !it.isNetworkConnectionRequired && !it.features.contains(notInstalled)
            }
        val langs = installed.map { it.locale.toLanguageTag() }.distinct().sorted()

        // Diagnostic: verify the notInstalled feature distinguishes real
        // offline data from engine-only support.
        val total = engine.voices.size
        val notInstalledCount = engine.voices.count { it.features.contains(notInstalled) }
        android.util.Log.i(
            "TtsDiag",
            "voices=$total installed=${installed.size} notInstalled=$notInstalledCount " +
                "installedLangs=${langs.joinToString()}",
        )

        ttsStatusText.text =
            if (langs.isEmpty()) {
                getString(R.string.tts_no_voices)
            } else {
                getString(R.string.tts_voices, langs.joinToString(", "))
            }
    }
}