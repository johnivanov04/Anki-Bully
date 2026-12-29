// Anki Bully companion: talking to Anki Bully on the desktop.
//
// The iPhone is an *intermittent* phone (capability `usage_threshold`): it connects
// only to do something (pair, check whether Anki is reviewing, start or stop, report a
// threshold) and hangs up. iOS runs no code between Screen Time callbacks, so there is
// no heartbeat and no queue: what can't be delivered now is dropped, never resent later.
//
// Every connection: TLS-PSK handshake, `hello` (epoch, caps), then the desktop's
// `welcome` and `study` (the level-triggered study state and the session token).

import Foundation

public enum StudyState: Equatable {
    case idle
    case studying(session: String)
    case onBreak(session: String)
}

public enum DesktopError: Error, Equatable {
    case link(LinkError)
    /// The desktop said goodbye (fixed reason word from the protocol).
    case bye(String)
    case unexpected
}

public final class DesktopClient {
    let connector: Connecting
    let state: StateStoring
    let timeout: TimeInterval

    public init(connector: Connecting = NetworkConnector(), state: StateStoring, timeout: TimeInterval = 5) {
        self.connector = connector
        self.state = state
        self.timeout = timeout
    }

    // MARK: Pairing

    /// Connects with the offer's key and sends this phone's nonce. The returned attempt
    /// shows the confirmation code; the desktop's user then compares it.
    public func beginPairing(_ ticket: Ticket) throws -> PairingAttempt {
        let transport: Transport
        do {
            transport = try connector.connect(
                host: ticket.host, port: ticket.port, identity: ticket.offerID,
                psk: Pairing.tlsPSK(ticket.secret), timeout: timeout)
        } catch let error as LinkError {
            throw DesktopError.link(error)
        }
        let nonce = Pairing.randomHex16()
        do {
            try transport.send(Frames.encode("pair", ["v": Wire.version, "nonce": nonce]))
        } catch {
            transport.close()
            throw DesktopError.link(.closed)
        }
        let code = Pairing.confirmationCode(secret: ticket.secret, offerID: ticket.offerID, nonce: nonce)
        return PairingAttempt(transport: transport, ticket: ticket, code: code)
    }

    // MARK: Device connections

    /// Connects with the paired key, says hello and reads the study state.
    public func open(_ credential: DeviceCredential) throws -> DesktopSession {
        let transport: Transport
        do {
            transport = try connector.connect(
                host: credential.host, port: credential.port, identity: credential.device,
                psk: credential.psk, timeout: timeout)
        } catch let error as LinkError {
            throw DesktopError.link(error)
        }
        let session = DesktopSession(transport: transport, state: state, timeout: timeout)
        do {
            let epoch = state.update { $0.currentEpoch() }
            try transport.send(Frames.encode("hello", ["v": Wire.version, "epoch": epoch, "caps": Wire.iPhoneCaps]))
            _ = try session.expect("welcome")
            session.study = try Self.studyState(session.expect("study"))
        } catch {
            transport.close()
            throw Self.desktopError(error)
        }
        return session
    }

    /// Whether Anki is reviewing right now (connects, reads the state, hangs up).
    public func studyState(_ credential: DeviceCredential) throws -> StudyState {
        let session = try open(credential)
        defer { session.close() }
        return session.study
    }

    /// Tells the desktop whether this phone's monitoring runs (acknowledged).
    public func sendStatus(_ credential: DeviceCredential, active: Bool, reason: String? = nil) throws {
        let session = try open(credential)
        defer { session.close() }
        var fields: [String: Any] = ["monitoring": active ? "active" : "unavailable"]
        if !active { fields["reason"] = reason ?? "paused_by_user" }
        _ = try session.sendAcked("status", fields)
    }

    /// Asks the desktop to forget this phone (it deletes its key and says goodbye).
    public func unpair(_ credential: DeviceCredential) throws {
        let session = try open(credential)
        defer { session.close() }
        do {
            _ = try session.sendAcked("unpair", [:])
        } catch DesktopError.bye("unpaired") {
            return  // the desktop may say goodbye before or instead of the acknowledgement
        }
    }

    static func studyState(_ message: Message) throws -> StudyState {
        switch (message.string("state"), message.string("session")) {
        case ("studying", let session?): return .studying(session: session)
        case ("break", let session?): return .onBreak(session: session)
        case ("idle", nil): return .idle
        default: throw DesktopError.unexpected
        }
    }

    static func desktopError(_ error: Error) -> DesktopError {
        if let error = error as? DesktopError { return error }
        if let error = error as? LinkError { return .link(error) }
        return .link(.protocolError)
    }
}

/// One open device connection.
public final class DesktopSession {
    let transport: Transport
    let state: StateStoring
    let timeout: TimeInterval
    public internal(set) var study: StudyState = .idle

    init(transport: Transport, state: StateStoring, timeout: TimeInterval) {
        self.transport = transport
        self.state = state
        self.timeout = timeout
    }

    public var tlsDescription: String { transport.tlsDescription }

    /// Sends one numbered message and waits for its acknowledgement.
    @discardableResult
    public func sendAcked(_ type: String, _ fields: [String: Any]) throws -> Int {
        // The number is saved before use, so a crash can't reuse it.
        let seq = state.update { s -> Int in
            _ = s.currentEpoch()
            s.seq += 1
            return s.seq
        }
        var message = fields
        message["seq"] = seq
        do {
            try transport.send(Frames.encode(type, message))
            while true {
                let reply = try next()
                if reply.type == "ack", reply.int("seq") == seq { return seq }
                if reply.type == "study" { study = try DesktopClient.studyState(reply) }
            }
        } catch {
            throw DesktopClient.desktopError(error)
        }
    }

    func expect(_ type: String) throws -> Message {
        while true {
            let message = try next()
            if message.type == type { return message }
        }
    }

    private func next() throws -> Message {
        let message = try transport.receive(timeout: timeout)
        if message.type == "bye" { throw DesktopError.bye(message.string("reason") ?? "") }
        return message
    }

    public func close() { transport.close() }
}

/// A pairing in progress: show `code`, then wait for the desktop's user to confirm.
public final class PairingAttempt {
    let transport: Transport
    let ticket: Ticket
    public let code: String

    init(transport: Transport, ticket: Ticket, code: String) {
        self.transport = transport
        self.ticket = ticket
        self.code = code
    }

    /// The new device credential once the desktop's user confirms the code. The desktop
    /// waits up to 60 s for that answer; "Don't match", expiry or closing the window ends
    /// the connection, which surfaces as `DesktopError.link(.closed)`.
    public func waitForConfirmation(timeout: TimeInterval = 75) throws -> DeviceCredential {
        defer { transport.close() }
        let deadline = Date().addingTimeInterval(timeout)
        do {
            while true {
                let message = try transport.receive(timeout: max(0.1, deadline.timeIntervalSinceNow))
                guard message.type == "paired" else { continue }
                guard let device = message.string("device"), let text = message.string("key"),
                    let key = Base64URL.decode(text)
                else { throw DesktopError.unexpected }
                return try DeviceCredential(device: device, key: key, host: ticket.host, port: ticket.port)
            }
        } catch let error as CredentialError {
            _ = error
            throw DesktopError.unexpected
        } catch {
            throw DesktopClient.desktopError(error)
        }
    }

    public func cancel() { transport.close() }
}
