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
        assertEquals("Supertonic 3 · Voice 0 (de-DE)", entries.first().getString("description"))
        assertEquals("supertonic-en-US-s9", entries.last().getString("name"))
        assertTrue(entries.first().getBoolean("installed"))
    }
}
