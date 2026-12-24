// Phase 6B spike (development only): the companion link in Kotlin.
//
// TLS 1.2 TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256 through Bouncy Castle's
// documented TLS API (org.bouncycastle.tls: TlsClientProtocol + PSKTlsClient, with
// its own pure-Java crypto), matching the Python prototype
// (mobile/prototype/companion_link): HKDF-SHA-256 key derivation, 2-byte
// length-prefixed JSON frames, the same confirmation code. Nothing of the
// platform's TLS stack is used or changed; PSK suites carry no certificate.
// (Phase 6B used the platform Conscrypt's undocumented "duck-typed" PSK key
// manager; 6B.1 replaced it because that route isn't public API.)
package dev.ankibully.spike

import android.os.SystemClock
import org.json.JSONObject
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.net.URI
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import org.bouncycastle.tls.BasicTlsPSKIdentity
import org.bouncycastle.tls.CipherSuite
import org.bouncycastle.tls.PSKTlsClient
import org.bouncycastle.tls.ProtocolVersion
import org.bouncycastle.tls.TlsClientProtocol
import org.bouncycastle.tls.crypto.impl.bc.BcTlsCrypto

private const val INFO_PREFIX = "anki-bully companion v1 "
const val TLS12_SUITE = "TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256"

private fun hmac(key: ByteArray, data: ByteArray): ByteArray =
    Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(key, "HmacSHA256"))
        doFinal(data)
    }

/** HKDF (RFC 5869) with HMAC-SHA-256 and an empty salt, as in pairing.py. */
fun hkdf(secret: ByteArray, info: String, length: Int = 32): ByteArray {
    val prk = hmac(ByteArray(32), secret)
    val out = java.io.ByteArrayOutputStream()
    var block = ByteArray(0)
    var counter = 1
    while (out.size() < length) {
        block = hmac(prk, block + (INFO_PREFIX + info).toByteArray() + byteArrayOf(counter.toByte()))
        out.write(block)
        counter++
    }
    return out.toByteArray().copyOf(length)
}

fun tlsPsk(secret: ByteArray) = hkdf(secret, "tls psk")
fun b64url(data: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(data)
fun unb64url(text: String): ByteArray = Base64.getUrlDecoder().decode(text)
fun offerId(secret: ByteArray) = "p." + b64url(hkdf(secret, "offer id").copyOf(16))

fun confirmationCode(secret: ByteArray, offer: String, nonce: String): String {
    val digest = hkdf(secret, "confirm $offer $nonce")
    var number = 0UL
    for (i in 0 until 8) number = (number shl 8) or (digest[i].toULong() and 0xFFUL)
    val n = (number % 1_000_000UL).toInt()
    return "%03d %03d".format(n / 1000, n % 1000)
}

private val random = SecureRandom()
fun randomBytes(count: Int) = ByteArray(count).also { random.nextBytes(it) }
fun randomHex16(): String = randomBytes(16).joinToString("") { "%02x".format(it) }

data class Ticket(val host: String, val port: Int, val secret: ByteArray) {
    val offer get() = offerId(secret)

    companion object {
        fun parse(uri: String): Ticket {
            val parsed = URI(uri)
            require(parsed.scheme == "ankibully" && parsed.host == "pair") { "not a pairing code" }
            val query = parsed.rawQuery.split("&").associate {
                val (k, v) = it.split("=", limit = 2)
                k to java.net.URLDecoder.decode(v, "UTF-8")
            }
            require(query.keys == setOf("v", "k", "h", "p") && query["v"] == "1") { "unsupported" }
            val secret = unb64url(query.getValue("k"))
            val port = query.getValue("p").toInt()
            require(secret.size == 20 && port in 1..65535) { "invalid pairing code" }
            return Ticket(query.getValue("h"), port, secret)
        }
    }
}

/**
 * Offers exactly one version and suite: TLS 1.2 ECDHE-PSK with ChaCha20-Poly1305.
 * Bouncy Castle checks the server's choice against this list and aborts otherwise.
 */
private class CompanionPskClient(identity: String, key: ByteArray) :
    PSKTlsClient(BcTlsCrypto(SecureRandom()), BasicTlsPSKIdentity(identity, key)) {
    override fun getSupportedCipherSuites(): IntArray =
        intArrayOf(CipherSuite.TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256)

    override fun getSupportedVersions(): Array<ProtocolVersion> = ProtocolVersion.TLSv12.only()

    val negotiatedVersion: String get() = context.serverVersion.toString()
    val negotiatedSuite: Int get() = context.securityParametersConnection.cipherSuite
}

class LinkClosed : Exception("closed")

/**
 * One TLS connection. Reads on one thread, writes on another: Bouncy Castle's
 * TlsProtocol synchronizes reads and writes separately, so that's allowed.
 */
class Link(host: String, port: Int, identity: String, psk: ByteArray) {
    val socket: Socket
    val version: String
    val cipher: String
    val handshakeMillis: Double
    private val input: DataInputStream
    private val output: DataOutputStream
    private lateinit var protocol: TlsClientProtocol

    init {
        val s = Socket()
        val client = CompanionPskClient(identity, psk)
        val started = SystemClock.elapsedRealtimeNanos()
        try {
            s.connect(InetSocketAddress(host, port), 5000)
            s.soTimeout = 8000
            protocol = TlsClientProtocol(s.inputStream, s.outputStream)
            protocol.connect(client) // blocks until the handshake completes or fails
        } catch (e: Exception) {
            s.close()
            throw e
        }
        handshakeMillis = (SystemClock.elapsedRealtimeNanos() - started) / 1e6
        socket = s
        version = client.negotiatedVersion
        cipher = if (client.negotiatedSuite == CipherSuite.TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256)
            TLS12_SUITE else "0x%04X".format(client.negotiatedSuite)
        input = DataInputStream(protocol.inputStream.buffered())
        output = DataOutputStream(protocol.outputStream)
    }

    fun send(message: JSONObject) {
        val body = message.toString().toByteArray()
        require(body.size <= 1024)
        synchronized(output) {
            output.writeShort(body.size)
            output.write(body)
            output.flush()
        }
    }

    /** The next frame. Throws LinkClosed at end of stream, SocketTimeoutException on silence. */
    fun receive(timeoutMillis: Int = 10_000): JSONObject {
        socket.soTimeout = timeoutMillis
        val length = try {
            input.readUnsignedShort()
        } catch (e: java.io.EOFException) {
            throw LinkClosed()
        }
        val body = ByteArray(length)
        input.readFully(body)
        return JSONObject(String(body))
    }

    fun expect(type: String, timeoutMillis: Int = 10_000): JSONObject {
        val deadline = SystemClock.elapsedRealtime() + timeoutMillis
        while (true) {
            val left = (deadline - SystemClock.elapsedRealtime()).coerceAtLeast(100).toInt()
            val message = receive(left)
            if (message.optString("t") == type) return message
        }
    }

    fun close() {
        runCatching { protocol.close() } // sends close_notify, then closes the socket
        runCatching { socket.close() }
    }
}

fun message(type: String, vararg fields: Pair<String, Any>) =
    JSONObject().apply {
        put("t", type)
        for ((k, v) in fields) put(k, v)
    }
