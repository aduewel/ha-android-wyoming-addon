package dev.local.wyomingbridge.wyoming

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class BridgeStatsTest {
    @Before
    fun setUp() {
        BridgeStats.reset()
    }

    @Test
    fun emptyStatsReturnZeroAveragesAndZeroSummary() {
        assertEquals(0L, BridgeStats.sttAvgMs())
        assertEquals(0L, BridgeStats.ttsAvgMs())

        val json = BridgeStats.toJson()
        assertEquals(0, json.getInt("stt_count"))
        assertEquals(0, json.getInt("stt_errors"))
        assertEquals(0, json.getInt("tts_count"))
        assertEquals(0, json.getInt("tts_errors"))

        val summary = BridgeStats.formatSummary(heapUsedMb = 12, heapMaxMb = 256, pssMb = 45, cpuMs = 1500)
        assertTrue(summary.contains("STT: 0 reqs (err 0)"))
        assertTrue(summary.contains("TTS: 0 reqs (err 0)"))
        assertTrue(summary.contains("App: PSS 45 MB · Heap 12/256 MB · CPU 1.5 s"))
    }

    @Test
    fun recordsSttAndTtsAndComputesAverages() {
        BridgeStats.recordSttSuccess(100)
        BridgeStats.recordSttSuccess(200)
        BridgeStats.recordSttSuccess(-10) // clamped to 0
        BridgeStats.recordSttError()

        BridgeStats.recordTtsSuccess(synthMs = 300, streamMs = 50, totalMs = 350)
        BridgeStats.recordTtsSuccess(synthMs = 400, streamMs = 50, totalMs = 450)
        BridgeStats.recordTtsError()

        assertEquals(100L, BridgeStats.sttAvgMs())
        assertEquals(400L, BridgeStats.ttsAvgMs())

        val json = BridgeStats.toJson()
        assertEquals(3, json.getInt("stt_count"))
        assertEquals(1, json.getInt("stt_errors"))
        assertEquals(0L, json.getLong("stt_last_ms"))
        assertEquals(100L, json.getLong("stt_avg_ms"))
        assertEquals(2, json.getInt("tts_count"))
        assertEquals(1, json.getInt("tts_errors"))
        assertEquals(400L, json.getLong("tts_last_synth_ms"))
        assertEquals(50L, json.getLong("tts_last_stream_ms"))
        assertEquals(450L, json.getLong("tts_last_total_ms"))
        assertEquals(400L, json.getLong("tts_avg_ms"))

        val summary = BridgeStats.formatSummary(heapUsedMb = 20, heapMaxMb = 256, pssMb = 50, cpuMs = 2000)
        assertTrue(summary.contains("STT: 3 reqs · last 0 ms · avg 100 ms (err 1)"))
        assertTrue(summary.contains("TTS: 2 reqs · last 450 ms (synth 400 + stream 50) · avg 400 ms (err 1)"))
    }

    @Test
    fun resetClearsAllCounters() {
        BridgeStats.recordSttSuccess(123)
        BridgeStats.recordSttError()
        BridgeStats.recordTtsSuccess(10, 20, 30)
        BridgeStats.recordTtsError()

        BridgeStats.reset()

        val json = BridgeStats.toJson()
        assertEquals(0, json.getInt("stt_count"))
        assertEquals(0, json.getInt("stt_errors"))
        assertEquals(0, json.getInt("tts_count"))
        assertEquals(0, json.getInt("tts_errors"))
        assertEquals(0L, BridgeStats.sttAvgMs())
        assertEquals(0L, BridgeStats.ttsAvgMs())
    }
}
