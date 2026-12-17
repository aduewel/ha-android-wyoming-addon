package dev.local.wyomingbridge

import android.app.Activity
import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Color
import android.os.Bundle
import android.os.Debug
import android.os.Process
import android.speech.tts.TextToSpeech
import android.speech.tts.Voice
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import dev.local.wyomingbridge.model.ModelManager
import dev.local.wyomingbridge.wyoming.BridgeStats
import dev.local.wyomingbridge.wyoming.SupertonicTtsEngine
import dev.local.wyomingbridge.wyoming.VoiceNaming
import java.util.Locale

/**
 * Status screen: shows whether the STT/TTS bridge service is running, lists
 * the on-device recognition (STT) languages with an installer, and shows the
 * installed offline synthesis (TTS) voices. STT and TTS use separate engines
 * and separate language packs. The add-on starts the service via adb; the
 * buttons here are for manual control and debugging.
 */
class MainActivity : Activity() {

    private lateinit var serviceStatusText: TextView
    private lateinit var statsText: TextView
    private lateinit var statusDot: View
    private lateinit var sttLanguageChips: LinearLayout
    private lateinit var installStatusText: TextView
    private lateinit var ttsSummaryText: TextView
    private lateinit var ttsVoiceList: LinearLayout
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
        statsText = findViewById(R.id.statsText)
        statusDot = findViewById(R.id.statusDot)
        sttLanguageChips = findViewById(R.id.sttLanguageChips)
        installStatusText = findViewById(R.id.installStatusText)
        ttsSummaryText = findViewById(R.id.ttsSummaryText)
        ttsVoiceList = findViewById(R.id.ttsVoiceList)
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

        // TTS voice packs are managed by the TTS engine, not by this app:
        // hand over to the engine's own install UI (Google TTS shows an
        // "Add a language" screen).
        findViewById<Button>(R.id.ttsManageButton).setOnClickListener {
            try {
                startActivity(Intent(TextToSpeech.Engine.ACTION_INSTALL_TTS_DATA))
            } catch (e: android.content.ActivityNotFoundException) {
                try {
                    startActivity(Intent("android.settings.TTS_SETTINGS"))
                } catch (e2: android.content.ActivityNotFoundException) {
                    android.widget.Toast
                        .makeText(this, R.string.tts_no_manage_ui, android.widget.Toast.LENGTH_LONG)
                        .show()
                }
            }
        }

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
        val rt = Runtime.getRuntime()
        val heapUsedMb = (rt.totalMemory() - rt.freeMemory()) / (1024L * 1024L)
        val heapMaxMb = rt.maxMemory() / (1024L * 1024L)
        val pssMb = Debug.getPss() / 1024L
        val cpuMs = Process.getElapsedCpuTime()
        statsText.text = BridgeStats.formatSummary(heapUsedMb, heapMaxMb, pssMb, cpuMs)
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
                renderSttLanguages(installed)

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
        ttsSummaryText.setText(R.string.tts_not_ready)
        tts =
            TextToSpeech(this) { status ->
                ttsReady = status == TextToSpeech.SUCCESS
                runOnUiThread { refreshTtsStatus() }
            }
    }

    private fun refreshTtsStatus() {
        val engine = tts
        if (engine == null || !ttsReady) {
            ttsSummaryText.setText(R.string.tts_not_ready)
            return
        }
        val notInstalled = TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED
        val installed =
            engine.voices.filter {
                !it.isNetworkConnectionRequired &&
                    !it.features.contains(notInstalled) &&
                    !VoiceNaming.isLegacyAlias(it)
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

        val supStatus =
            if (SupertonicTtsEngine.isAvailable(this)) {
                " · Supertonic 3 ready (10 voices)"
            } else {
                ""
            }
        if (langs.isEmpty()) {
            ttsSummaryText.text = getString(R.string.tts_no_voices) + supStatus
            ttsVoiceList.removeAllViews()
        } else {
            ttsSummaryText.text =
                getString(R.string.tts_summary, installed.size, langs.size) + supStatus
            renderTtsVoices(installed)
        }
    }

    /** Renders the installed on-device STT languages as colored chips. */
    private fun renderSttLanguages(installed: List<String>) {
        sttLanguageChips.removeAllViews()
        val label = secondaryLabel(getString(R.string.stt_installed_label))
        sttLanguageChips.addView(label)
        if (installed.isEmpty()) {
            sttLanguageChips.addView(secondaryLabel(getString(R.string.no_languages_installed)))
            return
        }
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        installed.forEach { lang ->
            val chip = makeChip(lang, R.color.accent_stt)
            val lp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            )
            lp.marginEnd = dp(8)
            chip.layoutParams = lp
            row.addView(chip)
        }
        sttLanguageChips.addView(row)
    }

    /** Renders every offline TTS voice, grouped per language, with a preview button. */
    private fun renderTtsVoices(voices: List<Voice>) {
        ttsVoiceList.removeAllViews()
        val grouped = voices.groupBy { it.locale.toLanguageTag() }.toSortedMap()
        for ((lang, list) in grouped) {
            val chip = makeChip("$lang · ${list.size}", R.color.accent_tts)
            val chipLp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            )
            chipLp.topMargin = dp(8)
            chip.layoutParams = chipLp
            ttsVoiceList.addView(chip)
            for (voice in list.sortedByDescending { it.quality }) {
                val row = LinearLayout(this).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = android.view.Gravity.CENTER_VERTICAL
                    setPadding(dp(4), dp(2), 0, dp(2))
                }
                val label = secondaryLabel(VoiceNaming.description(voice)).apply {
                    layoutParams = LinearLayout.LayoutParams(
                        0,
                        LinearLayout.LayoutParams.WRAP_CONTENT,
                        1f,
                    )
                }
                val playBtn = Button(this).apply {
                    text = "▶"
                    textSize = 11f
                    minWidth = 0
                    minimumWidth = 0
                    minHeight = 0
                    minimumHeight = 0
                    setPadding(dp(10), dp(4), dp(10), dp(4))
                    setOnClickListener { previewVoice(voice) }
                }
                row.addView(label)
                row.addView(playBtn)
                ttsVoiceList.addView(row)
            }
        }
    }

    private fun previewVoice(voice: Voice) {
        val engine = tts
        if (engine == null || !ttsReady) return
        engine.voice = voice
        engine.speak(samplePhraseFor(voice.locale), TextToSpeech.QUEUE_FLUSH, null, "preview")
    }

    private fun samplePhraseFor(locale: Locale): String =
        when (locale.language.lowercase()) {
            "de" -> "Hallo, dies ist eine Vorschau dieser deutschen Stimme."
            "en" -> "Hello, this is a preview of this English voice."
            "fr" -> "Bonjour, ceci est un aperçu de cette voix française."
            "es" -> "Hola, esta es una vista previa de esta voz."
            "it" -> "Ciao, questa è un'anteprima di questa voce."
            "nl" -> "Hallo, dit is een voorbeeld van deze stem."
            "pl" -> "Cześć, to jest podgląd tego głosu."
            "pt" -> "Olá, esta é uma prévia desta voz."
            "ru" -> "Привет, это пример этого голоса."
            "tr" -> "Merhaba, bu sesin bir önizlemesidir."
            else -> "Hello, this is a voice preview."
        }

    private fun secondaryLabel(text: String): TextView =
        TextView(this).apply {
            this.text = text
            setTextColor(resources.getColor(R.color.text_secondary, theme))
            textSize = 13f
        }

    private fun makeChip(text: String, colorRes: Int): TextView =
        TextView(this).apply {
            this.text = text
            setTextColor(resources.getColor(R.color.chip_text, theme))
            setBackgroundResource(R.drawable.chip_bg)
            backgroundTintList = ColorStateList.valueOf(resources.getColor(colorRes, theme))
            setPadding(dp(12), dp(4), dp(12), dp(4))
            textSize = 13f
        }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()
}