package dev.local.wyomingbridge

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Log
import dev.local.wyomingbridge.model.ModelManager
import dev.local.wyomingbridge.wyoming.SttHandler
import dev.local.wyomingbridge.wyoming.TtsHandler
import dev.local.wyomingbridge.wyoming.WyomingServer

/**
 * Foreground service hosting the two Wyoming TCP servers:
 *  - STT (speech-to-text) on [EXTRA_STT_PORT]
 *  - TTS (text-to-speech) on [EXTRA_TTS_PORT]
 *
 * Started by the Home Assistant add-on via
 * `adb shell am start-foreground-service -n dev.local.wyomingbridge/.BridgeService`.
 */
class BridgeService : Service() {

    private val mainHandler = Handler(Looper.getMainLooper())

    private var sttServer: WyomingServer? = null
    private var ttsServer: WyomingServer? = null
    private var sttHandler: SttHandler? = null
    private var ttsHandler: TtsHandler? = null

    @Volatile private var running = false

    private val micTestReceiver =
        object : android.content.BroadcastReceiver() {
            override fun onReceive(context: android.content.Context, intent: Intent) {
                val offline = intent.getBooleanExtra("offline", true)
                val loopback = intent.getBooleanExtra("loopback", false)
                val probe = intent.getBooleanExtra("probe", false)
                val support = intent.getBooleanExtra("support", false)
                val download = intent.getStringExtra("download")
                when {
                    probe -> sttHandler?.micProbe()
                    support -> sttHandler?.dumpSupport()
                    !download.isNullOrEmpty() -> downloadModels(download)
                    else -> sttHandler?.micTest(offline, loopback)
                }
            }
        }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        sttPort = intent?.getIntExtra(EXTRA_STT_PORT, DEFAULT_STT_PORT) ?: DEFAULT_STT_PORT
        ttsPort = intent?.getIntExtra(EXTRA_TTS_PORT, DEFAULT_TTS_PORT) ?: DEFAULT_TTS_PORT
        val language = intent?.getStringExtra(EXTRA_LANGUAGE) ?: DEFAULT_LANGUAGE

        startForeground(
            NOTIFICATION_ID,
            buildNotification(sttPort, ttsPort),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE,
        )

        if (!running) {
            running = true
            isRunning = true
            val stt = SttHandler(this, mainHandler, language)
            val tts = TtsHandler(this, mainHandler)
            sttHandler = stt
            ttsHandler = tts
            sttServer = WyomingServer(sttPort, "stt", stt).also { it.start() }
            ttsServer = WyomingServer(ttsPort, "tts", tts).also { it.start() }
            Companion.sttServer = sttServer
            Companion.ttsServer = ttsServer
            Log.i(TAG, "Bridge started: stt=$sttPort tts=$ttsPort language=$language")
        }
        return START_STICKY
    }

    override fun onCreate() {
        super.onCreate()
        val filter = android.content.IntentFilter(ACTION_MIC_TEST)
        registerReceiver(micTestReceiver, filter, android.content.Context.RECEIVER_EXPORTED)
    }

    override fun onDestroy() {
        running = false
        isRunning = false
        try {
            unregisterReceiver(micTestReceiver)
        } catch (_: Exception) {
        }
        sttServer?.stop()
        ttsServer?.stop()
        sttHandler?.destroy()
        ttsHandler?.destroy()
        sttServer = null
        ttsServer = null
        sttHandler = null
        ttsHandler = null
        Companion.sttServer = null
        Companion.ttsServer = null
        Log.i(TAG, "Bridge stopped")
        super.onDestroy()
    }

    /**
     * Downloads on-device language packs, e.g. via
     * `adb shell am broadcast -a dev.local.wyomingbridge.MIC_TEST --es download de-DE`.
     */
    private fun downloadModels(languages: String) {
        val langs = languages.split(",").map { it.trim() }.filter { it.isNotEmpty() }
        Log.i(TAG, "Downloading language packs: $langs")
        ModelManager(this).downloadModels(
            langs,
            object : ModelManager.OnModelDownloadListener {
                override fun onScheduled() {
                    Log.i(TAG, "Model download scheduled")
                }

                override fun onProgress(progress: Int) {
                    Log.i(TAG, "Model download progress: $progress")
                }

                override fun onComplete() {
                    Log.i(TAG, "Model download complete")
                }

                override fun onError(errorCode: Int) {
                    Log.w(TAG, "Model download error: $errorCode")
                }
            },
        )
    }

    private fun buildNotification(sttPort: Int, ttsPort: Int): Notification {
        val manager = getSystemService(NotificationManager::class.java)
        val channel =
            NotificationChannel(
                CHANNEL_ID,
                getString(R.string.channel_name),
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = getString(R.string.channel_description)
            }
        manager.createNotificationChannel(channel)

        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(getString(R.string.notification_title))
            .setContentText(getString(R.string.notification_text, sttPort, ttsPort))
            .setOngoing(true)
            .build()
    }

    companion object {
        const val EXTRA_STT_PORT = "stt_port"
        const val EXTRA_TTS_PORT = "tts_port"
        const val EXTRA_LANGUAGE = "language"

        const val DEFAULT_STT_PORT = 10300
        const val DEFAULT_TTS_PORT = 10200
        const val DEFAULT_LANGUAGE = "de-DE"

        const val ACTION_MIC_TEST = "dev.local.wyomingbridge.MIC_TEST"

        /** Live status of the running bridge, for the status UI. */
        @Volatile
        var isRunning = false
            private set

        @Volatile
        var sttPort = DEFAULT_STT_PORT
            private set

        @Volatile
        var ttsPort = DEFAULT_TTS_PORT
            private set

        /** Live server instances, for the per-server status UI. */
        @Volatile
        var sttServer: WyomingServer? = null
            private set

        @Volatile
        var ttsServer: WyomingServer? = null
            private set

        private const val CHANNEL_ID = "bridge"
        private const val NOTIFICATION_ID = 1
        private const val TAG = "BridgeService"
    }
}