package dev.local.wyomingbridge.wyoming

import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.io.OutputStream

/**
 * One Wyoming protocol frame: a JSON header line followed by an optional
 * JSON data section and an optional binary payload.
 *
 * ```text
 * {"type": "...", "version": "...", "data_length": N, "payload_length": M}\n
 * <N bytes of JSON data>
 * <M bytes of payload>
 * ```
 */
class Event(
    val type: String,
    val data: JSONObject = JSONObject(),
    val payload: ByteArray? = null,
) {
    fun write(out: OutputStream) {
        val dataBytes = data.toString().toByteArray(Charsets.UTF_8)
        val payloadBytes = payload ?: ByteArray(0)
        val header =
            JSONObject()
                .put("type", type)
                .put("version", PROTOCOL_VERSION)
                .put("data_length", dataBytes.size)
                .put("payload_length", payloadBytes.size)
                .toString() + "\n"
        out.write(header.toByteArray(Charsets.UTF_8))
        out.write(dataBytes)
        out.write(payloadBytes)
        out.flush()
    }

    companion object {
        const val PROTOCOL_VERSION = "1.0.0"

        /** Reads one frame; returns null on clean end of stream. */
        fun read(input: InputStream): Event? {
            val headerLine = readLine(input) ?: return null
            val header = JSONObject(headerLine)
            val dataLength = header.optInt("data_length", 0)
            val payloadLength = header.optInt("payload_length", 0)
            val data =
                if (dataLength > 0) {
                    JSONObject(String(readFully(input, dataLength), Charsets.UTF_8))
                } else {
                    JSONObject()
                }
            val payload = if (payloadLength > 0) readFully(input, payloadLength) else null
            return Event(header.getString("type"), data, payload)
        }

        private fun readLine(input: InputStream): String? {
            val buffer = ByteArrayOutputStream()
            var b = input.read()
            if (b == -1) return null
            while (b != '\n'.code) {
                buffer.write(b)
                b = input.read()
            }
            return buffer.toString("UTF-8").trim()
        }

        private fun readFully(input: InputStream, count: Int): ByteArray {
            val bytes = ByteArray(count)
            var filled = 0
            while (filled < count) {
                val read = input.read(bytes, filled, count - filled)
                if (read == -1) break
                filled += read
            }
            return bytes
        }
    }
}