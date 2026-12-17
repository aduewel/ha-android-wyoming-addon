package dev.local.wyomingbridge.wyoming

import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream

class EventTest {
    @Test
    fun roundTripWithDataAndPayload() {
        val payload = byteArrayOf(1, 2, 3, 4, -1, -128, 127)
        val data = JSONObject().put("rate", 24000).put("width", 2).put("channels", 1)
        val out = ByteArrayOutputStream()
        Event("audio-chunk", data, payload).write(out)

        val decoded = Event.read(ByteArrayInputStream(out.toByteArray()))!!
        assertEquals("audio-chunk", decoded.type)
        assertEquals(24000, decoded.data.getInt("rate"))
        assertEquals(2, decoded.data.getInt("width"))
        assertEquals(1, decoded.data.getInt("channels"))
        assertArrayEquals(payload, decoded.payload)
    }

    @Test
    fun roundTripWithoutPayloadOrData() {
        val out = ByteArrayOutputStream()
        Event("describe").write(out)

        val input = ByteArrayInputStream(out.toByteArray())
        val decoded = Event.read(input)!!
        assertEquals("describe", decoded.type)
        assertEquals(0, decoded.data.length())
        assertNull(decoded.payload)
        assertNull(Event.read(input))
    }

    @Test
    fun readMultipleFramedEventsSequentially() {
        val out = ByteArrayOutputStream()
        Event("audio-start", JSONObject().put("rate", 16000)).write(out)
        Event("audio-chunk", JSONObject().put("rate", 16000), byteArrayOf(10, 20)).write(out)
        Event("audio-stop").write(out)

        val input = ByteArrayInputStream(out.toByteArray())
        assertEquals("audio-start", Event.read(input)!!.type)
        val chunk = Event.read(input)!!
        assertEquals("audio-chunk", chunk.type)
        assertArrayEquals(byteArrayOf(10, 20), chunk.payload)
        assertEquals("audio-stop", Event.read(input)!!.type)
        assertNull(Event.read(input))
    }
}
