package dev.local.wyomingbridge.wyoming

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class InfoBuilderTest {
    @Test
    fun sttOnlyOmitsTtsAndSatellite() {
        val info = InfoBuilder.build(listOf("de-DE", "en-US"), emptyList())
        assertTrue(info.has("asr"))
        assertFalse(info.has("tts"))
        assertFalse(info.has("satellite"))

        val asr = info.getJSONArray("asr").getJSONObject(0)
        assertFalse(asr.getBoolean("supports_transcript_streaming"))
        val langs = asr.getJSONArray("models").getJSONObject(0).getJSONArray("languages")
        assertEquals(2, langs.length())
        assertEquals("de-DE", langs.getString(0))
    }

    @Test
    fun ttsOnlyInjectsAttributionAndOmitsAsr() {
        val voice =
            JSONObject()
                .put("name", "de-de-x-deb-local")
                .put("languages", JSONArray(listOf("de-DE")))
        val info = InfoBuilder.build(emptyList(), listOf(voice))
        assertFalse(info.has("asr"))
        assertTrue(info.has("tts"))
        assertFalse(info.has("satellite"))

        val ttsVoice = info.getJSONArray("tts").getJSONObject(0).getJSONArray("voices").getJSONObject(0)
        assertEquals("de-de-x-deb-local", ttsVoice.getString("name"))
        assertTrue(ttsVoice.has("attribution"))
        assertEquals("André Düwel", ttsVoice.getJSONObject("attribution").getString("name"))
    }
}
