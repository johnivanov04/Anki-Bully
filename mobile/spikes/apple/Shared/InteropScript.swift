// Phase 6B spike: the scripted interoperability run (same steps as the Kotlin client).
//
// The desktop side is mobile/spikes/interop_harness.py, which reacts to what
// it sees: after pairing it starts a study session; when this script reports
// "unavailable / paused_by_user" it revokes the phone.

import Foundation

final class InteropScript {
    let uri: String
    let variant: TlsVariant
    let log: (String) -> Void
    private var results: [(String, Bool, String)] = []

    init(uri: String, variant: TlsVariant, log: @escaping (String) -> Void) {
        self.uri = uri
        self.variant = variant
        self.log = log
    }

    private func check(_ name: String, _ ok: Bool, _ detail: String = "") {
        results.append((name, ok, detail))
        log("\(ok ? "PASS" : "FAIL") \(name)\(detail.isEmpty ? "" : ": " + detail)")
    }

    private func ms(_ seconds: Double) -> String { String(format: "%.1f ms", seconds * 1000) }

    /// Runs every step; returns true when all checks passed.
    func run() -> Bool {
        do {
            try steps()
        } catch {
            check("script completed", false, "\(error)")
        }
        let failed = results.filter { !$0.1 }.count
        log("SUMMARY \(results.count - failed)/\(results.count) checks passed")
        return failed == 0
    }

    private func steps() throws {
        let ticket = try Ticket.parse(uri)
        log("pairing with \(ticket.host):\(ticket.port), variant \(variant.rawValue)")

        // P1. Someone who doesn't know the secret can't even finish the handshake,
        //     and the failed attempt doesn't use up the offer.
        let impostor = Link(host: ticket.host, port: ticket.port, identity: ticket.offer,
                            psk: randomBytes(32), variant: variant)
        do {
            try impostor.open()
            check("wrong pairing key rejected", false, "handshake succeeded")
            impostor.close()
        } catch {
            check("wrong pairing key rejected", true, "\(error)")
        }

        // P2. Pair.
        let pairing = Link(host: ticket.host, port: ticket.port, identity: ticket.offer,
                           psk: tlsPSK(ticket.secret), variant: variant)
        try pairing.open()
        check("pairing handshake", true,
              "\(pairing.version) \(pairing.cipher) in \(ms(pairing.handshakeSeconds))")
        let nonce = randomHex16()
        try pairing.send(["t": "pair", "v": 1, "nonce": nonce])
        log("CODE \(confirmationCode(ticket.secret, ticket.offer, nonce))")
        let paired = try pairing.expect("paired", timeout: 70)
        pairing.close()
        guard let deviceID = paired["device"] as? String, let keyText = paired["key"] as? String,
              let deviceKey = unb64url(keyText), deviceKey.count == 32
        else { throw LinkError.malformed("paired") }
        check("paired", true, "device credential received (\(deviceKey.count)-byte key)")

        // D1. Connect with the device key once the desktop starts studying.
        let epoch = randomHex16()
        func connect() throws -> Link {
            let deadline = Date().addingTimeInterval(30)
            while true {
                let link = Link(host: ticket.host, port: ticket.port, identity: deviceID,
                                psk: tlsPSK(deviceKey), variant: variant)
                do {
                    try link.open()
                    return link
                } catch LinkError.refused(let why) where Date() < deadline {
                    _ = why  // listener closed between pairing and the session: retry
                    Thread.sleep(forTimeInterval: 0.5)
                }
            }
        }
        var link = try connect()
        check("device handshake", true,
              "\(link.version) \(link.cipher) in \(ms(link.handshakeSeconds))")
        try link.send(["t": "hello", "v": 1, "epoch": epoch, "caps": ["phone_use", "cleared"]])
        let welcome = try link.expect("welcome")
        check("welcome", welcome["acked"] as? Int == 0, "acked \(welcome["acked"] ?? "nil")")
        var study = try link.expect("study")
        while study["state"] as? String != "studying" { study = try link.expect("study", timeout: 15) }
        let session = study["session"] as? String ?? ""
        check("study session with a lease", (study["lease"] as? Int ?? 0) > 0,
              "lease \(study["lease"] ?? "nil") s")

        var seq = 0
        func sendAcked(_ message: [String: Any]) throws -> Double {
            seq += 1
            var m = message
            m["seq"] = seq
            let start = Date()
            try link.send(m)
            while true {
                let reply = try link.receive()
                if reply["t"] as? String == "ack", reply["seq"] as? Int == seq {
                    return Date().timeIntervalSince(start)
                }
            }
        }

        // D2-D6. Events, a replay and an event from another session.
        _ = try sendAcked(["t": "status", "monitoring": "active"])
        let distractionRTT = try sendAcked(["t": "distraction", "age_ms": 0, "session": session])
        check("distraction acknowledged", true, "round trip \(ms(distractionRTT))")
        let replay: [String: Any] = ["t": "distraction", "seq": seq, "age_ms": 0, "session": session]
        try link.send(replay)
        let replayAck = try link.expect("ack")
        check("replayed event acknowledged (desktop must ignore it)", replayAck["seq"] as? Int == seq)
        _ = try sendAcked(["t": "cleared", "age_ms": 0, "session": session])
        _ = try sendAcked(["t": "distraction", "age_ms": 0, "session": String(repeating: "0", count: 32)])
        check("event from another session acknowledged (desktop must ignore it)", true)

        // D7. Reconnect: the desktop remembers what it acknowledged.
        link.close()
        link = try connect()
        try link.send(["t": "hello", "v": 1, "epoch": epoch, "caps": ["phone_use", "cleared"]])
        let again = try link.expect("welcome")
        check("reconnect keeps acknowledgements", again["acked"] as? Int == seq,
              "acked \(again["acked"] ?? "nil") of \(seq)")

        // D8. Round-trip latency.
        var samples: [Double] = []
        for _ in 0..<20 {  // paced: the desktop closes links sending over 20 frames a second
            Thread.sleep(forTimeInterval: 0.1)
            samples.append(try sendAcked(["t": "status", "monitoring": "active"]))
        }
        samples.sort()
        check("20 round trips", true,
              "median \(ms(samples[10])), max \(ms(samples.last!))")

        // D9-D10. Done marker; the harness revokes this phone and the link must close.
        let marked = Date()
        seq += 1
        try link.send(["t": "status", "seq": seq, "monitoring": "unavailable",
                       "reason": "paused_by_user"])
        var bye: [String: Any]? = nil
        do {
            while bye == nil {
                let message = try link.receive(timeout: 15)
                if message["t"] as? String == "bye" { bye = message }
            }
            _ = try? link.receive(timeout: 5)  // then the connection closes
        } catch LinkError.closed {}
        check("revocation closes the live connection",
              bye?["reason"] as? String == "unpaired",
              "bye \(bye?["reason"] ?? "none") \(ms(Date().timeIntervalSince(marked))) after the marker")
        link.close()

        // D11. The revoked key no longer works.
        let revoked = Link(host: ticket.host, port: ticket.port, identity: deviceID,
                           psk: tlsPSK(deviceKey), variant: variant)
        do {
            try revoked.open()
            check("revoked key rejected", false, "handshake succeeded")
            revoked.close()
        } catch {
            check("revoked key rejected", true, "\(error)")
        }

        // D12. The pairing code was single use.
        let reused = Link(host: ticket.host, port: ticket.port, identity: ticket.offer,
                          psk: tlsPSK(ticket.secret), variant: variant)
        do {
            try reused.open()
            reused.close()
            check("used pairing code rejected", false, "handshake succeeded")
        } catch {
            check("used pairing code rejected", true, "\(error)")
        }
    }
}
