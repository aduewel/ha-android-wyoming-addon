package dev.local.wyomingbridge.wyoming

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SupertonicTtsEngineTest {
    @Test
    fun parsesValidSupertonicVoiceIds() {
        assertTrue(SupertonicTtsEngine.isSupertonicVoice("supertonic-de-DE-s0"))
        assertFalse(SupertonicTtsEngine.isSupertonicVoice("de-de-x-deb-local"))

        assertEquals("de" to 0, SupertonicTtsEngine.parseVoiceId("supertonic-de-DE-s0"))
        assertEquals("en" to 9, SupertonicTtsEngine.parseVoiceId("supertonic-en-US-s9"))
        assertEquals("en" to 9, SupertonicTtsEngine.parseVoiceId("supertonic-en-US-s99"))
        assertNull(SupertonicTtsEngine.parseVoiceId("de-de-x-deb-local"))
        assertNull(SupertonicTtsEngine.parseVoiceId("supertonic-invalid"))
    }

    @Test
    fun stripsExpressionTagsForGoogleTtsFallback() {
        assertEquals(
            "Hallo, das freut mich sehr! Oh, Moment.",
            SupertonicTtsEngine.stripExpressionTags(
                "<breath> Hallo, <laugh> das freut mich <sigh> sehr! </laugh> <surprise> <scream> <throatclear> <sad> <angry> <cough> <yawn> <breath/> Oh, Moment.",
            ),
        )
        assertEquals(
            "<laugh> Warum können Geister so schlecht lügen?",
            SupertonicTtsEngine.stripClosingExpressionTags(
                "<laugh> Warum können Geister so schlecht lügen? </laugh>",
            ),
        )
        assertEquals(
            "Normal text.",
            SupertonicTtsEngine.stripExpressionTags("Normal text."),
        )
    }

    @Test
    fun buildsTwentyAdvertisedVoicesAcrossDeAndEn() {
        val entries = SupertonicTtsEngine.buildVoiceEntries()
        assertEquals(20, entries.size)
        assertEquals("supertonic-de-DE-s0", entries.first().getString("name"))
        assertEquals("Supertonic 3 · Female 1 (de-DE)", entries.first().getString("description"))
        assertEquals("Supertonic 3 · Male 1 (de-DE)", entries[5].getString("description"))
        assertEquals("supertonic-en-US-s9", entries.last().getString("name"))
        assertEquals("Supertonic 3 · Male 5 (en-US)", entries.last().getString("description"))
        assertTrue(entries.first().getBoolean("installed"))
    }

    @Test
    fun validatesRealTimeRtfThresholdAndBenchmarkJson() {
        assertTrue(SupertonicTtsEngine.isRealTimeRtf(0.35f))
        assertTrue(SupertonicTtsEngine.isRealTimeRtf(0.79f))
        assertFalse(SupertonicTtsEngine.isRealTimeRtf(0.8f))
        assertFalse(SupertonicTtsEngine.isRealTimeRtf(0.95f))
        assertFalse(SupertonicTtsEngine.isRealTimeRtf(1.0f))
        assertFalse(SupertonicTtsEngine.isRealTimeRtf(1.42f))
        assertFalse(SupertonicTtsEngine.isRealTimeRtf(0f))
        assertFalse(SupertonicTtsEngine.isRealTimeRtf(null))
        assertFalse(SupertonicTtsEngine.isRealTimeRtf(Float.NaN))

        val state = SupertonicTtsEngine.BenchmarkState(status = "ready", rtf = 0.44f, updatedAt = 1234L)
        val raw = SupertonicTtsEngine.serializeBenchmarkState(state)
        val parsed = SupertonicTtsEngine.parseBenchmarkJson(raw)
        assertEquals("ready", parsed?.status)
        assertEquals(0.44f, parsed?.rtf ?: 0f, 0.001f)
        assertEquals(1234L, parsed?.updatedAt)
        assertEquals(" · Supertonic 3 ready (RTF 0.44)", SupertonicTtsEngine.formatStatusBadge(state))
        assertEquals(
            " · Supertonic 3 too slow (RTF 1.32)",
            SupertonicTtsEngine.formatStatusBadge(SupertonicTtsEngine.BenchmarkState("too_slow", rtf = 1.32f)),
        )
        assertNull(SupertonicTtsEngine.parseBenchmarkJson("not-json"))
    }
}
