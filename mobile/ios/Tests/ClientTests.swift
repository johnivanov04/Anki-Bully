// Pairing, reconnection and the key store, against the loopback desktop (an in-process
// stand-in that answers like the desktop's listener). The real TLS path is covered by
// Tools/desktop_interop.py against the production desktop code.

import XCTest
@testable import AnkiBully

private let token = String(repeating: "ab", count: 16)
private let ticket = Ticket(host: "192.0.2.10", port: 47800, secret: Data(1...20))

final class PairingClientTests: XCTestCase {
    func testPairingShowsTheCodeAndReturnsTheCredential() throws {
        let desktop = LoopbackDesktop()
        let client = DesktopClient(connector: desktop, state: MemoryStateStore())
        let attempt = try client.beginPairing(ticket)
        XCTAssertEqual(attempt.code.count, 7)  // "NNN NNN"
        let sent = desktop.messages("pair")
        XCTAssertEqual(sent.count, 1)
        // The code is the desktop's derivation for this nonce, so both screens agree.
        let nonce = try XCTUnwrap(sent.first?.string("nonce"))
        XCTAssertEqual(attempt.code, Pairing.confirmationCode(secret: ticket.secret, offerID: ticket.offerID, nonce: nonce))
        XCTAssertEqual(desktop.connections.first?.identity, ticket.offerID)

        let credential = try attempt.waitForConfirmation(timeout: 1)
        XCTAssertEqual(credential.device, desktop.device)
        XCTAssertEqual(credential.host, "192.0.2.10")
        XCTAssertEqual(credential.port, 47800)
    }

    func testDontMatchEndsThePairing() throws {
        let desktop = LoopbackDesktop()
        desktop.confirmPairing = false
        let attempt = try DesktopClient(connector: desktop, state: MemoryStateStore()).beginPairing(ticket)
        XCTAssertThrowsError(try attempt.waitForConfirmation(timeout: 1)) {
            XCTAssertEqual($0 as? DesktopError, .link(.closed))
        }
    }

    func testAnExpiredOrWrongCodeIsRefusedByTheDesktop() {
        // An unknown offer fails the TLS handshake on the desktop (no such PSK identity).
        let desktop = LoopbackDesktop()
        desktop.mode = .fail(.notAccepted)
        XCTAssertThrowsError(try DesktopClient(connector: desktop, state: MemoryStateStore()).beginPairing(ticket)) {
            XCTAssertEqual($0 as? DesktopError, .link(.notAccepted))
        }
    }

    func testUnreachableAndLocalNetworkDeniedAreTold() {
        for failure in [LinkError.unreachable, .refused, .localNetworkUnavailable, .timeout] {
            let desktop = LoopbackDesktop()
            desktop.mode = .fail(failure)
            XCTAssertThrowsError(try DesktopClient(connector: desktop, state: MemoryStateStore()).beginPairing(ticket)) {
                XCTAssertEqual($0 as? DesktopError, .link(failure))
            }
        }
    }
}

final class SessionClientTests: XCTestCase {
    private func credential() throws -> DeviceCredential {
        try DeviceCredential(device: "d." + String(repeating: "A", count: 22), key: Data(repeating: 7, count: 32),
                             host: "192.0.2.10", port: 47800)
    }

    func testReconnectingSaysHelloWithTheDeviceKey() throws {
        let desktop = LoopbackDesktop()
        let state = MemoryStateStore()
        let client = DesktopClient(connector: desktop, state: state)
        XCTAssertEqual(try client.studyState(credential()), .studying(session: token))
        XCTAssertEqual(try client.studyState(credential()), .studying(session: token))
        let hellos = desktop.messages("hello")
        XCTAssertEqual(hellos.count, 2)
        XCTAssertEqual(hellos[0].string("epoch"), hellos[1].string("epoch"))  // same epoch across connections
        XCTAssertEqual(hellos[0].fields["caps"] as? [String], ["usage_threshold"])
        XCTAssertEqual(desktop.connections.map(\.identity), [desktop.device, desktop.device])
    }

    func testStudyStates() throws {
        let desktop = LoopbackDesktop()
        let client = DesktopClient(connector: desktop, state: MemoryStateStore())
        desktop.study = .idle
        XCTAssertEqual(try client.studyState(credential()), .idle)
        desktop.study = .onBreak(session: token)
        XCTAssertEqual(try client.studyState(credential()), .onBreak(session: token))
    }

    func testNumbersAreSavedBeforeUseAndNeverRepeat() throws {
        let desktop = LoopbackDesktop()
        let state = MemoryStateStore()
        let client = DesktopClient(connector: desktop, state: state)
        try client.sendStatus(credential(), active: true)
        try client.sendStatus(credential(), active: false, reason: "paused_by_user")
        XCTAssertEqual(desktop.messages("status").compactMap { $0.int("seq") }, [1, 2])
        XCTAssertEqual(state.read().seq, 2)

        // A lost acknowledgement still uses up its number (the desktop may have seen it).
        desktop.dropAcks = true
        XCTAssertThrowsError(try client.sendStatus(credential(), active: true))
        XCTAssertEqual(state.read().seq, 3)
        desktop.dropAcks = false
        try client.sendStatus(credential(), active: true)
        XCTAssertEqual(desktop.messages("status").compactMap { $0.int("seq") }, [1, 2, 3, 4])
    }

    func testUnpairIsAcknowledged() throws {
        let desktop = LoopbackDesktop()
        try DesktopClient(connector: desktop, state: MemoryStateStore()).unpair(credential())
        XCTAssertEqual(desktop.messages("unpair").count, 1)
    }

    func testARevokedPhoneIsTold() throws {
        let desktop = LoopbackDesktop()
        desktop.mode = .fail(.notAccepted)
        XCTAssertThrowsError(try DesktopClient(connector: desktop, state: MemoryStateStore()).studyState(credential())) {
            XCTAssertEqual($0 as? DesktopError, .link(.notAccepted))
        }
    }
}

final class CredentialTests: XCTestCase {
    private func credential(host: String = "192.168.1.20") throws -> DeviceCredential {
        try DeviceCredential(device: "d." + String(repeating: "B", count: 22), key: Data(repeating: 9, count: 32),
                             host: host, port: 47800)
    }

    func testInvalidCredentialsCanNotBeMade() {
        XCTAssertThrowsError(try DeviceCredential(device: "d.x", key: Data(count: 32), host: "10.0.0.1", port: 1))
        XCTAssertThrowsError(try DeviceCredential(device: "d." + String(repeating: "B", count: 22),
                                                  key: Data(count: 31), host: "10.0.0.1", port: 1))
        XCTAssertThrowsError(try DeviceCredential(device: "d." + String(repeating: "B", count: 22),
                                                  key: Data(count: 32), host: "example.com", port: 1))
    }

    func testDescriptionsNeverShowTheKey() throws {
        let c = try credential()
        for text in [String(describing: c), String(reflecting: c), "\(c)"] {
            XCTAssertEqual(text, "DeviceCredential(<redacted>)")
        }
    }

    func testTheKeychainKeepsItOnThisDeviceOnly() throws {
        let store = KeychainCredentialStore(service: "ankibully.tests.\(UUID().uuidString)", group: nil)
        defer { try? store.delete() }
        XCTAssertNil(try store.load())
        try store.save(try credential())
        XCTAssertEqual(try store.load(), try credential())
        XCTAssertEqual(store.storedAccessibility(), kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        try store.save(try credential(host: "10.0.0.9"))  // replaces, never duplicates
        XCTAssertEqual(try store.load()?.host, "10.0.0.9")
        try store.delete()
        XCTAssertNil(try store.load())
        XCTAssertNoThrow(try store.delete())  // deleting twice is fine
    }
}
