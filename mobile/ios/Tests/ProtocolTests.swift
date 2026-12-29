// Protocol v1 compatibility: the wire format and pairing derivations must match the
// desktop (anki_bully/core/companion_protocol.py, companion_pairing.py). The reference
// values below were computed with the production Python code (secret = bytes 1…20).

import XCTest
@testable import AnkiBully

private let secret = Data(1...20)
private let token = String(repeating: "ab", count: 16)

private func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }

private func body(_ frame: Data) -> Data { frame.dropFirst(2) }

final class PairingVectorTests: XCTestCase {
    func testDerivationsMatchTheDesktop() {
        XCTAssertEqual(Base64URL.encode(secret), "AQIDBAUGBwgJCgsMDQ4PEBESExQ")
        XCTAssertEqual(hex(Pairing.tlsPSK(secret)), "7ea06c885616ea23b62e1878c6783715dfa41be02996189d672f46bf4453693c")
        XCTAssertEqual(Pairing.offerID(secret), "p.BiJFyG2QS8odlpnZTkDxKg")
        XCTAssertEqual(
            Pairing.confirmationCode(secret: secret, offerID: Pairing.offerID(secret),
                                     nonce: "00112233445566778899aabbccddeeff"),
            "923 773")
    }

    func testTheDeviceKeyIsNeverTheTLSKey() throws {
        let credential = try DeviceCredential(device: "d." + String(repeating: "A", count: 22),
                                              key: Data(100...131), host: "192.168.1.20", port: 47800)
        XCTAssertEqual(hex(credential.psk), "53baccd2683af2cd6fdc96d572033042691fa64727b956f35e2ab27c49096da1")
    }

    func testQRLinksParse() throws {
        let v4 = try Ticket.parse(link: "ankibully://pair?v=1&k=AQIDBAUGBwgJCgsMDQ4PEBESExQ&h=192.168.1.20&p=47800")
        XCTAssertEqual(v4, Ticket(host: "192.168.1.20", port: 47800, secret: secret))
        let v6 = try Ticket.parse(link: "ankibully://pair?v=1&k=AQIDBAUGBwgJCgsMDQ4PEBESExQ&h=fe80%3A%3A1%25en0&p=47800")
        XCTAssertEqual(v6.host, "fe80::1%en0")
    }

    func testBadLinksAreRefused() {
        let good = "ankibully://pair?v=1&k=AQIDBAUGBwgJCgsMDQ4PEBESExQ&h=192.168.1.20&p=47800"
        let cases: [(String, PairingCodeError)] = [
            ("https://example.com/pair?v=1", .notAPairingLink),
            ("ankibully://other?v=1", .notAPairingLink),
            (good.replacingOccurrences(of: "v=1", with: "v=2"), .invalidLink),
            (good + "&x=1", .invalidLink),  // exactly four keys
            (good.replacingOccurrences(of: "AQIDBAUGBwgJCgsMDQ4PEBESExQ", with: "AQID"), .invalidLink),
            (good.replacingOccurrences(of: "192.168.1.20", with: "evil.example.com"), .invalidLink),  // literal IPs only
            (good.replacingOccurrences(of: "p=47800", with: "p=0"), .invalidLink),
            (good.replacingOccurrences(of: "p=47800", with: "p=70000"), .invalidLink),
        ]
        for (link, expected) in cases {
            XCTAssertThrowsError(try Ticket.parse(link: link), link) { XCTAssertEqual($0 as? PairingCodeError, expected, link) }
        }
    }

    func testTheTypedCodeMatchesTheDesktop() throws {
        XCTAssertEqual(try Ticket.secret(fromCode: "AEBA-GBAF-AYDQ-QCIK-BMGA-2DQP-CAIR-EEYU"), secret)
        XCTAssertEqual(try Ticket.secret(fromCode: "aeba gbaf aydq qcik bmga 2dqp cair eeyu"), secret)  // forgiving
        XCTAssertThrowsError(try Ticket.secret(fromCode: "AEBA-GBAF"))
        XCTAssertThrowsError(try Ticket.secret(fromCode: "AEBA-GBAF-AYDQ-QCIK-BMGA-2DQP-CAIR-EEY1"))  // 1 isn't base32
        let ticket = try Ticket.parse(code: "AEBA-GBAF-AYDQ-QCIK-BMGA-2DQP-CAIR-EEYU", address: "192.168.1.20:47800")
        XCTAssertEqual(ticket, Ticket(host: "192.168.1.20", port: 47800, secret: secret))
    }

    func testAddresses() throws {
        XCTAssertTrue(try Ticket.parse(address: "[fe80::1%en0]:47800") == ("fe80::1%en0", 47800))
        XCTAssertTrue(try Ticket.parse(address: " 10.0.0.5:1234 ") == ("10.0.0.5", 1234))
        for bad in ["10.0.0.5", "host.local:47800", "10.0.0.5:0", "fe80::1:47800", "[fe80::1]", ""] {
            XCTAssertThrowsError(try Ticket.parse(address: bad), bad)
        }
    }

    func testRandomValuesHaveTheRightShape() {
        let a = Pairing.randomHex16(), b = Pairing.randomHex16()
        XCTAssertNotEqual(a, b)
        XCTAssertTrue(Field.hex16.accepts(a))
        XCTAssertEqual(Pairing.randomBytes(20).count, 20)
    }
}

final class WireTests: XCTestCase {
    func testPhoneFramesAreValidatedBeforeSending() throws {
        let frame = try Frames.encode("usage", ["seq": 3, "age_ms": 120, "session": token, "used_s": 30])
        XCTAssertEqual(Int(frame[0]) << 8 | Int(frame[1]), frame.count - 2)
        let message = try Frames.decodePhone(body(frame))
        XCTAssertEqual(message.int("used_s"), 30)
        XCTAssertEqual(message.string("session"), token)
    }

    func testTheExactKeySetIsEnforced() {
        // Nothing beyond the schema can ride along: no app names, URLs or free text.
        let base: [String: Any] = ["seq": 1, "age_ms": 0, "session": token, "used_s": 10]
        for extra in ["app", "bundle", "url", "name", "text", "duration_s"] {
            var fields = base
            fields[extra] = "Snapchat"
            XCTAssertThrowsError(try Frames.encode("usage", fields), extra) {
                XCTAssertEqual($0 as? WireError, .keys("usage"))
            }
        }
        var missing = base
        missing.removeValue(forKey: "session")
        XCTAssertThrowsError(try Frames.encode("usage", missing))
    }

    func testValuesAreChecked() {
        let base: [String: Any] = ["seq": 1, "age_ms": 0, "session": token, "used_s": 10]
        let bad: [(String, Any)] = [
            ("used_s", 0), ("used_s", 14_401), ("used_s", true), ("used_s", 10.5), ("used_s", "10"),
            ("seq", 0), ("seq", false), ("age_ms", -1), ("age_ms", 86_400_001),
            ("session", "AB" + String(repeating: "ab", count: 15)), ("session", String(repeating: "a", count: 31)),
        ]
        for (key, value) in bad {
            var fields = base
            fields[key] = value
            XCTAssertThrowsError(try Frames.encode("usage", fields), "\(key)=\(value)")
        }
    }

    func testThisPhoneCanNotSendAndroidMessages() {
        XCTAssertThrowsError(try Frames.encode("phone", ["seq": 1, "state": "use"]))
        XCTAssertThrowsError(try Frames.encode("cleared", ["seq": 1]))
        XCTAssertThrowsError(try Frames.encode("hello", ["v": 1, "epoch": token, "caps": ["phone_use", "phone_use"]]))
        XCTAssertNoThrow(try Frames.encode("hello", ["v": 1, "epoch": token, "caps": Wire.iPhoneCaps]))
    }

    func testStatusReasonsGoWithUnavailableOnly() {
        XCTAssertNoThrow(try Frames.encode("status", ["seq": 1, "monitoring": "active"]))
        XCTAssertNoThrow(try Frames.encode("status", ["seq": 1, "monitoring": "unavailable", "reason": "paused_by_user"]))
        XCTAssertThrowsError(try Frames.encode("status", ["seq": 1, "monitoring": "unavailable"]))
        XCTAssertThrowsError(try Frames.encode("status", ["seq": 1, "monitoring": "active", "reason": "system"]))
        XCTAssertThrowsError(try Frames.encode("status", ["seq": 1, "monitoring": "unavailable", "reason": "because"]))
    }

    func testDesktopFramesAreValidated() throws {
        func decode(_ json: String) throws -> Message { try Frames.decodeDesktop(Data(json.utf8)) }
        XCTAssertEqual(try DesktopClient.studyState(decode(#"{"t":"study","state":"studying","session":"\#(token)","lease":45}"#)),
                       .studying(session: token))
        XCTAssertEqual(try DesktopClient.studyState(decode(#"{"t":"study","state":"idle","lease":0}"#)), .idle)
        for bad in [
            #"{"t":"study","state":"idle","session":"\#(token)","lease":0}"#,  // idle has no session
            #"{"t":"study","state":"studying","lease":45}"#,  // studying needs one
            #"{"t":"study","state":"studying","session":"\#(token)","lease":0}"#,
            #"{"t":"study","state":"studying","session":"\#(token)","lease":601}"#,
            #"{"t":"ack","seq":1,"extra":true}"#,
            #"{"t":"bye","reason":"whatever"}"#,
            #"{"t":"paired","device":"d.short","key":"x"}"#,
            #"{"t":"surprise"}"#, #"[1,2]"#, "not json",
        ] {
            XCTAssertThrowsError(try decode(bad), bad)
        }
        XCTAssertThrowsError(try Frames.decodeDesktop(Data(repeating: 32, count: 1025))) {
            XCTAssertEqual($0 as? WireError, .frameTooLarge)
        }
    }

    func testFramesReassembleFromAnySplit() throws {
        let a = try Frames.encode("hb"), b = try Frames.encode("unpair", ["seq": 9])
        let stream = a + b
        for cut in 0...stream.count {
            var reader = FrameReader()
            let frames = try reader.feed(stream.prefix(cut)) + reader.feed(stream.dropFirst(cut))
            XCTAssertEqual(frames, [body(a), body(b)], "cut \(cut)")
        }
        var reader = FrameReader()
        XCTAssertThrowsError(try reader.feed(Data([0x04, 0x01])))  // 1025 bytes announced
    }
}
