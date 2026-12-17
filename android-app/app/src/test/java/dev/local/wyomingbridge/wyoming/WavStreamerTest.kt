package dev.local.wyomingbridge.wyoming

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder

class WavStreamerTest {
    private fun buildWav(
        rate: Int,
        channels: Int,
        bits: Int,
        pcm: ByteArray,
        declaredDataSize: Int = pcm.size,
        includeJunkChunk: Boolean = false,
    ): File {
        val out = ByteArrayOutputStream()
        fun leInt(v: Int) = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(v).array()
        fun leShort(v: Short) = ByteBuffer.allocate(2).order(ByteOrder.LITTLE_ENDIAN).putShort(v).array()

        val fmtPayload = ByteArrayOutputStream().apply {
            write(leShort(1)) // PCM
            write(leShort(channels.toShort()))
            write(leInt(rate))
            write(leInt(rate * channels * (bits / 8)))
            write(leShort((channels * (bits / 8)).toShort()))
            write(leShort(bits.toShort()))
        }.toByteArray()

        out.write("RIFF".toByteArray())
        out.write(leInt(0)) // placeholder
        out.write("WAVE".toByteArray())
        if (includeJunkChunk) {
            out.write("JUNK".toByteArray())
            out.write(leInt(3)) // odd size to test word-alignment
            out.write(byteArrayOf(1, 2, 3, 0))
        }
        out.write("fmt ".toByteArray())
        out.write(leInt(fmtPayload.size))
        out.write(fmtPayload)
        out.write("data".toByteArray())
        out.write(leInt(declaredDataSize))
        out.write(pcm)

        val file = File.createTempFile("wav-test", ".wav")
        file.deleteOnExit()
        file.writeBytes(out.toByteArray())
        return file
    }

    @Test
    fun streamsDistinctChunkBuffersForAsyncSenders() {
        // 10,000 bytes -> 3 chunks (4096, 4096, 1808). Every chunk must retain
        // its own bytes even when read after WavStreamer.stream() finishes.
        val pcm = ByteArray(10_000) { i -> ((i / 4096) + 1).toByte() }
        val file = buildWav(rate = 24000, channels = 1, bits = 16, pcm = pcm, includeJunkChunk = true)

        val sent = mutableListOf<Event>()
        val asyncSimSession = object : WyomingServer.Session {
            override fun send(event: Event) {
                sent.add(event)
            }
        }

        val fmt = WavStreamer.stream(file, asyncSimSession)
        assertEquals(WavStreamer.Format(24000, 2, 1), fmt)
        assertEquals("audio-start", sent.first().type)
        assertEquals("audio-stop", sent.last().type)

        val chunks = sent.filter { it.type == "audio-chunk" }
        assertEquals(3, chunks.size)
        val reassembled = ByteArrayOutputStream().apply {
            chunks.forEach { write(it.payload!!) }
        }.toByteArray()
        assertArrayEquals(pcm, reassembled)
    }

    @Test
    fun handlesZeroSizedDataChunkToEof() {
        val pcm = ByteArray(5000) { it.toByte() }
        val file = buildWav(rate = 24000, channels = 1, bits = 16, pcm = pcm, declaredDataSize = 0)

        val sent = mutableListOf<Event>()
        WavStreamer.stream(file, object : WyomingServer.Session {
            override fun send(event: Event) { sent.add(event) }
        })

        val reassembled = ByteArrayOutputStream().apply {
            sent.filter { it.type == "audio-chunk" }.forEach { write(it.payload!!) }
        }.toByteArray()
        assertArrayEquals(pcm, reassembled)
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsNonWaveFile() {
        val file = File.createTempFile("bad-wav", ".wav").apply {
            deleteOnExit()
            writeBytes("NOTAWAVEHEADER".toByteArray())
        }
        WavStreamer.stream(file, object : WyomingServer.Session {
            override fun send(event: Event) {}
        })
    }
}
