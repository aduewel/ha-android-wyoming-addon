package dev.local.wyomingbridge.wyoming

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceNamingTest {
    @Test
    fun legacyAliasesAreDetected() {
        assertTrue(VoiceNaming.isLegacyAlias("de-DE-language"))
        assertFalse(VoiceNaming.isLegacyAlias("de-de-x-deb-local"))
    }

    @Test
    fun shortIdStripsLocaleAndSuffix() {
        assertEquals("deb", VoiceNaming.shortId("de-de-x-deb-local"))
        assertEquals("iom", VoiceNaming.shortId("en-us-x-iom-network"))
        assertEquals("custom", VoiceNaming.shortId("custom"))
    }

    @Test
    fun genderLabelMatchesKnownPrefixesAndHashTags() {
        assertEquals("Female", VoiceNaming.genderLabel("de-de-x-deb-local"))
        assertEquals("Male", VoiceNaming.genderLabel("de-de-x-deg-local"))
        assertEquals("Male", VoiceNaming.genderLabel("en-us-x-iom-local"))
        assertEquals("Female", VoiceNaming.genderLabel("en-gb-x-gba-local"))
        assertEquals("Female 2", VoiceNaming.genderLabel("en-us-x-sfg#female_2-local"))
        assertEquals("Male 1", VoiceNaming.genderLabel("en-us-x-sfg#male_1-local"))
        assertNull(VoiceNaming.genderLabel("xx-yy-x-zzz-local"))
    }

    @Test
    fun formatDescriptionIncludesGenderWhenKnownAndFallsBackCleanly() {
        assertEquals(
            "Deutsch (Deutschland) · Female (deb)",
            VoiceNaming.formatDescription("Deutsch (Deutschland)", "de-de-x-deb-local"),
        )
        assertEquals(
            "Deutsch (Deutschland) (zzz)",
            VoiceNaming.formatDescription("Deutsch (Deutschland)", "de-de-x-zzz-local"),
        )
    }
}
