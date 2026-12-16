package dev.local.wyomingbridge

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Button
import android.widget.TextView
import dev.local.wyomingbridge.model.ModelManager

/**
 * Minimal status screen: shows on-device recognition support and lets the
 * user start the bridge service manually (the add-on starts it via adb).
 */
class MainActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        val statusText = findViewById<TextView>(R.id.statusText)
        val startButton = findViewById<Button>(R.id.startButton)

        startButton.setOnClickListener {
            val intent =
                Intent(this, BridgeService::class.java)
                    .putExtra(BridgeService.EXTRA_STT_PORT, BridgeService.DEFAULT_STT_PORT)
                    .putExtra(BridgeService.EXTRA_TTS_PORT, BridgeService.DEFAULT_TTS_PORT)
            startForegroundService(intent)
            statusText.setText(R.string.status_running)
        }

        ModelManager(this)
            .checkSupport { support ->
                val installed = support.installedOnDeviceLanguages
                val text =
                    if (installed.isNullOrEmpty()) {
                        getString(R.string.status_starting)
                    } else {
                        "On-device STT: ${installed.joinToString()}"
                    }
                runOnUiThread { statusText.text = text }
            }
    }
}