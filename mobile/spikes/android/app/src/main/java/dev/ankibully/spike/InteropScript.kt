// Phase 6B spike: the scripted interoperability run (same steps as the Swift client).
package dev.ankibully.spike

import android.os.SystemClock
import org.json.JSONArray
import java.net.ConnectException

class InteropScript(private val uri: String, private val log: (String) -> Unit) {
    private var passed = 0
    private var failed = 0

    private fun check(name: String, ok: Boolean, detail: String = "") {
        if (ok) passed++ else failed++
        log("${if (ok) "PASS" else "FAIL"} $name${if (detail.isEmpty()) "" else ": $detail"}")
    }

    private fun ms(millis: Double) = "%.1f ms".format(millis)

    fun run(): Boolean {
        try {
            steps()
        } catch (e: Exception) {
            check("script completed", false, e.javaClass.simpleName + " " + (e.message ?: ""))
        }
        log("SUMMARY $passed/${passed + failed} checks passed")
        return failed == 0
    }

    private fun caps() = JSONArray(listOf("phone_use", "cleared"))

    private fun steps() {
        val ticket = Ticket.parse(uri)
        log("pairing with ${ticket.host}:${ticket.port}")

        // P1. Without the secret the handshake fails, and the offer isn't used up.
        try {
            Link(ticket.host, ticket.port, ticket.offer, randomBytes(32)).close()
            check("wrong pairing key rejected", false, "handshake succeeded")
        } catch (e: Exception) {
            check("wrong pairing key rejected", true, e.javaClass.simpleName)
        }

        // P2. Pair.
        val pairing = Link(ticket.host, ticket.port, ticket.offer, tlsPsk(ticket.secret))
        check("pairing handshake", true,
            "${pairing.version} ${pairing.cipher} in ${ms(pairing.handshakeMillis)}")
        val nonce = randomHex16()
        pairing.send(message("pair", "v" to 1, "nonce" to nonce))
        log("CODE ${confirmationCode(ticket.secret, ticket.offer, nonce)}")
        val paired = pairing.expect("paired", 70_000)
        pairing.close()
        val deviceId = paired.getString("device")
        val deviceKey = unb64url(paired.getString("key"))
        check("paired", deviceKey.size == 32, "device credential received (${deviceKey.size}-byte key)")

        // D1. Connect with the device key once the desktop is studying.
        val epoch = randomHex16()
        fun connect(): Link {
            val deadline = SystemClock.elapsedRealtime() + 30_000
            while (true) {
                try {
                    return Link(ticket.host, ticket.port, deviceId, tlsPsk(deviceKey))
                } catch (e: ConnectException) {
                    if (SystemClock.elapsedRealtime() > deadline) throw e
                    Thread.sleep(500) // listener closed between pairing and the session
                }
            }
        }
        var link = connect()
        check("device handshake", true, "${link.version} ${link.cipher} in ${ms(link.handshakeMillis)}")
        link.send(message("hello", "v" to 1, "epoch" to epoch, "caps" to caps()))
        val welcome = link.expect("welcome")
        check("welcome", welcome.getInt("acked") == 0, "acked ${welcome.getInt("acked")}")
        var study = link.expect("study")
        while (study.getString("state") != "studying") study = link.expect("study", 15_000)
        val session = study.getString("session")
        check("study session with a lease", study.getInt("lease") > 0, "lease ${study.getInt("lease")} s")

        var seq = 0
        fun sendAcked(type: String, vararg fields: Pair<String, Any>): Double {
            seq++
            val started = SystemClock.elapsedRealtimeNanos()
            link.send(message(type, "seq" to seq, *fields))
            while (true) {
                val reply = link.receive()
                if (reply.optString("t") == "ack" && reply.getInt("seq") == seq) {
                    return (SystemClock.elapsedRealtimeNanos() - started) / 1e6
                }
            }
        }

        sendAcked("status", "monitoring" to "active")
        val rtt = sendAcked("distraction", "age_ms" to 0, "session" to session)
        check("distraction acknowledged", true, "round trip ${ms(rtt)}")
        link.send(message("distraction", "seq" to seq, "age_ms" to 0, "session" to session))
        check("replayed event acknowledged (desktop must ignore it)", link.expect("ack").getInt("seq") == seq)
        sendAcked("cleared", "age_ms" to 0, "session" to session)
        sendAcked("distraction", "age_ms" to 0, "session" to "0".repeat(32))
        check("event from another session acknowledged (desktop must ignore it)", true)

        link.close()
        link = connect()
        link.send(message("hello", "v" to 1, "epoch" to epoch, "caps" to caps()))
        val again = link.expect("welcome")
        check("reconnect keeps acknowledgements", again.getInt("acked") == seq,
            "acked ${again.getInt("acked")} of $seq")

        val samples = (0 until 20).map {
            Thread.sleep(100) // the desktop closes links sending over 20 frames a second
            sendAcked("status", "monitoring" to "active")
        }.sorted()
        check("20 round trips", true, "median ${ms(samples[10])}, max ${ms(samples.last())}")

        val marked = SystemClock.elapsedRealtime()
        seq++
        link.send(message("status", "seq" to seq, "monitoring" to "unavailable", "reason" to "paused_by_user"))
        var bye: String? = null
        try {
            while (bye == null) {
                val m = link.receive(15_000)
                if (m.optString("t") == "bye") bye = m.getString("reason")
            }
            runCatching { link.receive(5_000) }
        } catch (_: LinkClosed) {
        }
        check("revocation closes the live connection", bye == "unpaired",
            "bye $bye ${SystemClock.elapsedRealtime() - marked} ms after the marker")
        link.close()

        try {
            Link(ticket.host, ticket.port, deviceId, tlsPsk(deviceKey)).close()
            check("revoked key rejected", false, "handshake succeeded")
        } catch (e: Exception) {
            check("revoked key rejected", true, e.javaClass.simpleName)
        }
        try {
            Link(ticket.host, ticket.port, ticket.offer, tlsPsk(ticket.secret)).close()
            check("used pairing code rejected", false, "handshake succeeded")
        } catch (e: Exception) {
            check("used pairing code rejected", true, e.javaClass.simpleName)
        }
    }
}
