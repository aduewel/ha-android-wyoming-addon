package dev.local.wyomingbridge.wyoming

import org.json.JSONObject
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Parses a RIFF/WAVE file and streams its PCM payload over a Wyoming
 * [WyomingServer.Session] as `audio-start`, `audio-chunk`, and `audio-stop`.
 */
object WavStreamer {
    private const val CHUNK_SIZE = 4096

    data class Format(val rate: Int, val width: Int, val channels: Int)

    fun stream(file: File, session: WyomingServer.Session): Format {
        RandomAccessFile(file, "r").use { raf ->
            val riff = ByteArray(12)
            raf.readFully(riff)
            if (String(riff, 0, 4) != "RIFF" || String(riff, 8, 4) != "WAVE") {
                throw IllegalArgumentException("Unexpected WAV header")
            }

            var rate = 0
            var channels = 0
            var bits = 0
            var dataOffset = -1L
            var dataLength = 0

            chunks@ while (true) {
                val chunkHeader = ByteArray(8)
                if (raf.read(chunkHeader) != 8) break
                val chunkId = String(chunkHeader, 0, 4)
                val chunkSize =
                    ByteBuffer.wrap(chunkHeader, 4, 4).order(ByteOrder.LITTLE_ENDIAN).int
                val chunkStart = raf.filePointer - 8
                when (chunkId) {
                    "fmt " -> {
                        val fmt = ByteArray(chunkSize)
                        raf.readFully(fmt)
                        channels = ByteBuffer.wrap(fmt, 2, 2).order(ByteOrder.LITTLE_ENDIAN).short.toInt()
                        rate = ByteBuffer.wrap(fmt, 4, 4).order(ByteOrder.LITTLE_ENDIAN).int
                        bits = ByteBuffer.wrap(fmt, 14, 2).order(ByteOrder.LITTLE_ENDIAN).short.toInt()
                    }
                    "data" -> {
                        dataOffset = raf.filePointer
                        dataLength = chunkSize
                        // The audio payload follows immediately. Stop parsing
                        // chunks here: otherwise raw audio bytes can be misread
                        // as a chunk header whose size makes seek() throw.
                        break@chunks
                    }
                }
                if (chunkId != "data") {
                    raf.seek(chunkStart + 8 + chunkSize + (chunkSize % 2))
                }
            }

            if (dataOffset < 0 || rate == 0) {
                throw IllegalArgumentException("WAV has no data chunk")
            }
            if (dataLength <= 0) {
                dataLength = (raf.length() - dataOffset).toInt()
            }

            val width = bits / 8
            val chunkFormat =
                JSONObject()
                    .put("rate", rate)
                    .put("width", width)
                    .put("channels", channels)

            session.send(Event("audio-start", JSONObject(chunkFormat.toString())))
            raf.seek(dataOffset)
            val buffer = ByteArray(CHUNK_SIZE)
            var remaining = dataLength.toLong()
            while (remaining > 0) {
                val wanted = minOf(buffer.size.toLong(), remaining).toInt()
                val read = raf.read(buffer, 0, wanted)
                if (read <= 0) break
                // Copy into a fresh array because Session.send() writes asynchronously.
                session.send(
                    Event(
                        "audio-chunk",
                        JSONObject(chunkFormat.toString()),
                        buffer.copyOf(read),
                    ),
                )
                remaining -= read
            }
            session.send(Event("audio-stop"))
            return Format(rate, width, channels)
        }
    }
}
