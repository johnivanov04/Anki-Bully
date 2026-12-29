// Anki Bully companion: one TLS connection to the desktop.
//
// Network.framework TLS 1.2 with an external pre-shared key, restricted to the single
// suite the desktop accepts, TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256 (0xCCAC):
// a fresh X25519 exchange on every connection (forward secrecy), and both sides prove
// knowledge of the key in the handshake. No certificate check is disabled: PSK suites
// carry no certificate. Measured against the desktop on an iPhone in Phase 6B/6B.1.
//
// Blocking helpers with deadlines: call them off the main thread (the extension's
// callbacks are synchronous; the app uses a detached task).

import Foundation
import Network
import Security

public enum LinkError: Error, Equatable {
    /// Nothing accepts connections at the address: Anki isn't in a review session (its
    /// listener is open only while pairing or reviewing), isn't running, or moved.
    case refused
    /// The address can't be reached in time (another network, Wi-Fi off, sleeping Mac).
    case unreachable
    /// iOS reports the local network as down: Wi-Fi is off, or this app isn't allowed to
    /// use the local network (Settings → Privacy & Security → Local Network).
    case localNetworkUnavailable
    /// The handshake failed: the desktop doesn't know this key (unpaired there), or the
    /// pairing code was used or expired.
    case notAccepted
    case timeout
    case closed
    case protocolError
}

public protocol Transport: AnyObject {
    func send(_ frame: Data) throws
    /// The next validated desktop message.
    func receive(timeout: TimeInterval) throws -> Message
    func close()
    var tlsDescription: String { get }
}

public protocol Connecting {
    func connect(host: String, port: UInt16, identity: String, psk: Data, timeout: TimeInterval) throws -> Transport
}

public struct NetworkConnector: Connecting {
    public init() {}
    public func connect(host: String, port: UInt16, identity: String, psk: Data, timeout: TimeInterval)
        throws -> Transport
    {
        let link = TLSLink(host: host, port: port, identity: identity, psk: psk)
        try link.open(timeout: timeout)
        return link
    }
}

func tlsParameters(identity: String, psk: Data, connectTimeout: Int) -> NWParameters {
    let tls = NWProtocolTLS.Options()
    let sec = tls.securityProtocolOptions
    let pskData = psk.withUnsafeBytes { DispatchData(bytes: $0) }
    let idData = Data(identity.utf8).withUnsafeBytes { DispatchData(bytes: $0) }
    sec_protocol_options_add_pre_shared_key(sec, pskData as __DispatchData, idData as __DispatchData)
    sec_protocol_options_set_min_tls_protocol_version(sec, .TLSv12)
    sec_protocol_options_set_max_tls_protocol_version(sec, .TLSv12)
    // tls_ciphersuite_t has no named PSK cases but accepts the raw value, which is what
    // goes on the wire (measured with the iOS 26 SDK).
    guard let suite = tls_ciphersuite_t(rawValue: 0xCCAC) else {
        preconditionFailure("TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256 isn't available")
    }
    sec_protocol_options_append_tls_ciphersuite(sec, suite)
    let tcp = NWProtocolTCP.Options()
    tcp.connectionTimeout = connectTimeout
    let parameters = NWParameters(tls: tls, tcp: tcp)
    parameters.prohibitedInterfaceTypes = [.cellular]  // the desktop is on the local network
    return parameters
}

final class TLSLink: Transport {
    private let connection: NWConnection
    private let queue = DispatchQueue(label: "ankibully.link")
    private var reader = FrameReader()
    private var pending: [Data] = []
    private var closedByPeer = false
    private(set) var tlsDescription = "?"

    init(host: String, port: UInt16, identity: String, psk: Data) {
        connection = NWConnection(
            host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!,
            using: tlsParameters(identity: identity, psk: psk, connectTimeout: 5))
    }

    func open(timeout: TimeInterval) throws {
        let done = DispatchSemaphore(value: 0)
        let lock = NSLock()
        var outcome: Result<Void, LinkError>?
        connection.stateUpdateHandler = { [weak self] state in
            lock.lock()
            defer { lock.unlock() }
            guard outcome == nil else { return }
            switch state {
            case .ready:
                self?.readMetadata()
                outcome = .success(())
                done.signal()
            case .waiting(let error), .failed(let error):
                outcome = .failure(TLSLink.classify(error))
                done.signal()
            case .cancelled:
                outcome = .failure(.closed)
                done.signal()
            default:
                break
            }
        }
        connection.start(queue: queue)
        if done.wait(timeout: .now() + timeout) == .timedOut {
            connection.cancel()
            throw LinkError.timeout
        }
        lock.lock()
        let result = outcome!
        lock.unlock()
        if case .failure(let error) = result {
            connection.cancel()
            throw error
        }
    }

    static func classify(_ error: NWError) -> LinkError {
        switch error {
        case .posix(let code):
            switch code {
            case .ECONNREFUSED, .ECONNRESET: return .refused
            case .ENETDOWN: return .localNetworkUnavailable
            case .ETIMEDOUT, .EHOSTUNREACH, .ENETUNREACH, .EHOSTDOWN: return .unreachable
            default: return .unreachable
            }
        case .tls:
            return .notAccepted
        default:  // .dns, and cases newer SDKs add
            return .unreachable
        }
    }

    private func readMetadata() {
        guard let meta = connection.metadata(definition: NWProtocolTLS.definition) as? NWProtocolTLS.Metadata
        else { return }
        let sec = meta.securityProtocolMetadata
        let version = sec_protocol_metadata_get_negotiated_tls_protocol_version(sec)
        let suite = sec_protocol_metadata_get_negotiated_tls_ciphersuite(sec).rawValue
        tlsDescription = (version == .TLSv12 ? "TLS 1.2" : "TLS ?") + " 0x" + String(suite, radix: 16)
    }

    func send(_ frame: Data) throws {
        let done = DispatchSemaphore(value: 0)
        var failed = false
        connection.send(content: frame, completion: .contentProcessed { error in
            failed = error != nil
            done.signal()
        })
        if done.wait(timeout: .now() + 5) == .timedOut { throw LinkError.timeout }
        if failed { throw LinkError.closed }
    }

    func receive(timeout: TimeInterval) throws -> Message {
        let deadline = Date().addingTimeInterval(timeout)
        while true {
            if !pending.isEmpty {
                do {
                    return try Frames.decodeDesktop(pending.removeFirst())
                } catch {
                    throw LinkError.protocolError
                }
            }
            if closedByPeer { throw LinkError.closed }
            let remaining = deadline.timeIntervalSinceNow
            if remaining <= 0 { throw LinkError.timeout }
            let done = DispatchSemaphore(value: 0)
            var chunk: Data?
            var ended = false
            connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { data, _, complete, error in
                chunk = data
                ended = complete || error != nil
                done.signal()
            }
            if done.wait(timeout: .now() + remaining) == .timedOut { throw LinkError.timeout }
            if let chunk {
                do {
                    pending += try reader.feed(chunk)
                } catch {
                    throw LinkError.protocolError
                }
            }
            if ended { closedByPeer = true }
        }
    }

    func close() { connection.cancel() }
}
