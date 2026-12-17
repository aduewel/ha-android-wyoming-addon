package dev.local.wyomingbridge.wyoming

import org.json.JSONObject
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * Thread-safe in-memory performance counters for STT and TTS sessions.
 * Displayed on the app's status screen and testable on the JVM.
 */
object BridgeStats {
    private val sttCount = AtomicInteger(0)
    private val sttErrors = AtomicInteger(0)
    private val sttLastMs = AtomicLong(0)
    private val sttTotalMs = AtomicLong(0)

    private val ttsCount = AtomicInteger(0)
    private val ttsErrors = AtomicInteger(0)
    private val ttsLastSynthMs = AtomicLong(0)
    private val ttsLastStreamMs = AtomicLong(0)
    private val ttsLastTotalMs = AtomicLong(0)
    private val ttsSumTotalMs = AtomicLong(0)

    fun recordSttSuccess(latencyMs: Long) {
        val clamped = maxOf(0L, latencyMs)
        sttCount.incrementAndGet()
        sttLastMs.set(clamped)
        sttTotalMs.addAndGet(clamped)
    }

    fun recordSttError() {
        sttErrors.incrementAndGet()
    }

    fun recordTtsSuccess(synthMs: Long, streamMs: Long, totalMs: Long) {
        val s = maxOf(0L, synthMs)
        val st = maxOf(0L, streamMs)
        val tot = maxOf(0L, totalMs)
        ttsCount.incrementAndGet()
        ttsLastSynthMs.set(s)
        ttsLastStreamMs.set(st)
        ttsLastTotalMs.set(tot)
        ttsSumTotalMs.addAndGet(tot)
    }

    fun recordTtsError() {
        ttsErrors.incrementAndGet()
    }

    fun reset() {
        sttCount.set(0)
        sttErrors.set(0)
        sttLastMs.set(0)
        sttTotalMs.set(0)
        ttsCount.set(0)
        ttsErrors.set(0)
        ttsLastSynthMs.set(0)
        ttsLastStreamMs.set(0)
        ttsLastTotalMs.set(0)
        ttsSumTotalMs.set(0)
    }

    fun sttAvgMs(): Long {
        val c = sttCount.get()
        return if (c > 0) sttTotalMs.get() / c else 0L
    }

    fun ttsAvgMs(): Long {
        val c = ttsCount.get()
        return if (c > 0) ttsSumTotalMs.get() / c else 0L
    }

    fun toJson(): JSONObject =
        JSONObject()
            .put("stt_count", sttCount.get())
            .put("stt_errors", sttErrors.get())
            .put("stt_last_ms", sttLastMs.get())
            .put("stt_avg_ms", sttAvgMs())
            .put("tts_count", ttsCount.get())
            .put("tts_errors", ttsErrors.get())
            .put("tts_last_synth_ms", ttsLastSynthMs.get())
            .put("tts_last_stream_ms", ttsLastStreamMs.get())
            .put("tts_last_total_ms", ttsLastTotalMs.get())
            .put("tts_avg_ms", ttsAvgMs())

    fun formatSummary(heapUsedMb: Long, heapMaxMb: Long, pssMb: Long, cpuMs: Long): String {
        val sc = sttCount.get()
        val tc = ttsCount.get()
        val sttLine =
            if (sc > 0) {
                "STT: $sc reqs · last ${sttLastMs.get()} ms · avg ${sttAvgMs()} ms (err ${sttErrors.get()})"
            } else {
                "STT: 0 reqs (err ${sttErrors.get()})"
            }
        val ttsLine =
            if (tc > 0) {
                "TTS: $tc reqs · last ${ttsLastTotalMs.get()} ms " +
                    "(synth ${ttsLastSynthMs.get()} + stream ${ttsLastStreamMs.get()}) · " +
                    "avg ${ttsAvgMs()} ms (err ${ttsErrors.get()})"
            } else {
                "TTS: 0 reqs (err ${ttsErrors.get()})"
            }
        val resLine = "App: PSS ${pssMb} MB · Heap ${heapUsedMb}/${heapMaxMb} MB · CPU ${cpuMs / 1000.0} s"
        return "$sttLine\n$ttsLine\n$resLine"
    }
}
