package dev.local.wyomingbridge.wyoming

import android.util.Log
import java.io.BufferedInputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.Executors

/**
 * Minimal Wyoming protocol TCP server bound to the loopback interface.
 * Each accepted connection is served on its own thread; framed events are
 * dispatched to [handler].
 */
class WyomingServer(
    private val port: Int,
    private val name: String,
    private val handler: SessionHandler,
) {
    interface Session {
        fun send(event: Event)
    }

    interface SessionHandler {
        fun onConnect(session: Session) {}

        fun onEvent(event: Event, session: Session)

        fun onDisconnect(session: Session) {}
    }

    private var serverSocket: ServerSocket? = null

    @Volatile private var running = false

    /** True once the server socket is bound and accepting. */
    @Volatile
    var listening = false
        private set

    private val clientConnections = java.util.concurrent.atomic.AtomicInteger(0)

    /** Number of clients currently connected to this server. */
    val clientCount: Int get() = clientConnections.get()

    fun start() {
        if (running) return
        running = true
        Thread(
            {
                try {
                    val socket =
                        ServerSocket(port, 8, InetAddress.getByName("127.0.0.1"))
                    serverSocket = socket
                    listening = true
                    Log.i(TAG, "Wyoming $name server listening on 127.0.0.1:$port")
                    while (running) {
                        val client = socket.accept()
                        Thread({ handleClient(client) }, "wyoming-$name-client").start()
                    }
                } catch (e: Exception) {
                    if (running) Log.e(TAG, "Wyoming $name server error", e)
                }
            },
            "wyoming-$name-server",
        ).start()
    }

    fun stop() {
        running = false
        listening = false
        try {
            serverSocket?.close()
        } catch (_: Exception) {
        }
    }

    private fun handleClient(client: Socket) {
        clientConnections.incrementAndGet()
        val input = BufferedInputStream(client.getInputStream())
        val output = client.getOutputStream()
        // Socket writes happen off the calling thread: recognition callbacks
        // arrive on the main thread, where NetworkOnMainThread would crash us.
        val writeExecutor = Executors.newSingleThreadExecutor()
        val session =
            object : Session {
                override fun send(event: Event) {
                    writeExecutor.execute {
                        try {
                            synchronized(output) { event.write(output) }
                        } catch (e: Exception) {
                            Log.d(TAG, "Wyoming $name send failed: ${e.message}")
                        }
                    }
                }
            }
        handler.onConnect(session)
        try {
            while (running) {
                val event = Event.read(input) ?: break
                handler.onEvent(event, session)
            }
        } catch (e: Exception) {
            Log.d(TAG, "Wyoming $name client disconnected: ${e.message}")
        } finally {
            clientConnections.decrementAndGet()
            handler.onDisconnect(session)
            writeExecutor.shutdown()
            try {
                client.close()
            } catch (_: Exception) {
            }
        }
    }

    companion object {
        private const val TAG = "WyomingServer"
    }
}