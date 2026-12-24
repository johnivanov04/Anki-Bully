// Phase 6B spike (development only): the Anki Bully companion link in Swift.
//
// Network.framework TLS with an external pre-shared key, exactly as the
// Python prototype in mobile/prototype/companion_link expects: HKDF-SHA-256
// key derivation (CryptoKit), 2-byte length-prefixed JSON frames, and the
// same pairing confirmation code. Used by the macOS CLI and the iOS app.
//
// No certificate verification is disabled: PSK cipher suites carry no
// certificate, and both sides prove knowledge of the key in the handshake.

import CryptoKit
import Foundation
import Network
import Security

enum LinkError: Error, CustomStringConvertible {
    case badCode(String)
    case refused(String)  // nothing listening (TCP): not an authentication failure
    case tls(String)  // the handshake failed: wrong key, no common cipher, ...
    case timeout(String)
    case closed
    case malformed(String)

    var description: String {
        switch self {
        case .badCode(let s): return "badCode(\(s))"
        case .refused(let s): return "refused(\(s))"
        case .tls(let s): return "tls(\(s))"
        case .timeout(let s): return "timeout(\(s))"
        case .closed: return "closed"
        case .malformed(let s): return "malformed(\(s))"
        }
    }
}

// MARK: - Key derivation (mirrors companion_link/pairing.py)

let infoPrefix = "anki-bully companion v1 "

func hkdf(_ secret: Data, _ info: String, _ length: Int = 32) -> Data {
    // An empty salt is HashLen zero bytes (RFC 5869), as in the Python version.
    let key = HKDF<SHA256>.deriveKey(
        inputKeyMaterial: SymmetricKey(data: secret), salt: Data(),
        info: Data((infoPrefix + info).utf8), outputByteCount: length)
    return key.withUnsafeBytes { Data($0) }
}

func tlsPSK(_ secret: Data) -> Data { hkdf(secret, "tls psk") }

func offerID(_ secret: Data) -> String { "p." + b64url(hkdf(secret, "offer id").prefix(16)) }

func confirmationCode(_ secret: Data, _ offer: String, _ nonce: String) -> String {
    let digest = hkdf(secret, "confirm " + offer + " " + nonce)
    let number = digest.prefix(8).reduce(UInt64(0)) { ($0 << 8) | UInt64($1) } % 1_000_000
    return String(format: "%03d %03d", Int(number / 1000), Int(number % 1000))
}

func b64url<D: DataProtocol>(_ data: D) -> String {
    Data(data).base64EncodedString()
        .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: "=", with: "")
}

func unb64url(_ text: String) -> Data? {
    var s = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
    s += String(repeating: "=", count: (4 - s.count % 4) % 4)
    return Data(base64Encoded: s)
}

func randomHex16() -> String {
    var bytes = [UInt8](repeating: 0, count: 16)
    precondition(SecRandomCopyBytes(kSecRandomDefault, 16, &bytes) == errSecSuccess)
    return bytes.map { String(format: "%02x", $0) }.joined()
}

func randomBytes(_ count: Int) -> Data {
    var bytes = [UInt8](repeating: 0, count: count)
    precondition(SecRandomCopyBytes(kSecRandomDefault, count, &bytes) == errSecSuccess)
    return Data(bytes)
}

struct Ticket {
    let host: String
    let port: UInt16
    let secret: Data
    var offer: String { offerID(secret) }

    static func parse(_ uri: String) throws -> Ticket {
        guard let url = URLComponents(string: uri), url.scheme == "ankibully", url.host == "pair",
            let items = url.queryItems
        else { throw LinkError.badCode("not a pairing code") }
        var query: [String: String] = [:]
        for item in items { query[item.name] = item.value ?? "" }
        guard Set(query.keys) == ["v", "k", "h", "p"], query["v"] == "1",
            let secret = unb64url(query["k"]!), secret.count == 20,
            let port = UInt16(query["p"]!), port > 0, let host = query["h"], !host.isEmpty
        else { throw LinkError.badCode("invalid pairing code") }
        return Ticket(host: host, port: port, secret: secret)
    }
}

// MARK: - TLS options

/// Which TLS configuration to offer (the spike probes several).
enum TlsVariant: String, CaseIterable {
    case defaults  // whatever Network.framework offers by default with a PSK
    case ecdhePskChacha = "ecdhe-psk-chacha"  // TLS 1.2, TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256
    case tls13 = "tls13"  // TLS 1.3 only
    case plainPsk = "plain-psk"  // TLS 1.2 TLS_PSK_WITH_AES_128_GCM_SHA256: no forward secrecy
}

func tlsParameters(identity: String, psk: Data, variant: TlsVariant) -> NWParameters {
    let tls = NWProtocolTLS.Options()
    let sec = tls.securityProtocolOptions
    let pskData = psk.withUnsafeBytes { DispatchData(bytes: $0) }
    let idData = Data(identity.utf8).withUnsafeBytes { DispatchData(bytes: $0) }
    sec_protocol_options_add_pre_shared_key(sec, pskData as __DispatchData, idData as __DispatchData)
    switch variant {
    case .defaults:
        break
    case .ecdhePskChacha:
        sec_protocol_options_set_min_tls_protocol_version(sec, .TLSv12)
        sec_protocol_options_set_max_tls_protocol_version(sec, .TLSv12)
        appendSuite(sec, 0xCCAC)
    case .tls13:
        sec_protocol_options_set_min_tls_protocol_version(sec, .TLSv13)
        sec_protocol_options_set_max_tls_protocol_version(sec, .TLSv13)
    case .plainPsk:
        sec_protocol_options_set_min_tls_protocol_version(sec, .TLSv12)
        sec_protocol_options_set_max_tls_protocol_version(sec, .TLSv12)
        appendSuite(sec, 0x00A8)
    }
    let tcp = NWProtocolTCP.Options()
    tcp.connectionTimeout = 5
    return NWParameters(tls: tls, tcp: tcp)
}

private func appendSuite(_ sec: sec_protocol_options_t, _ value: UInt16) {
    // tls_ciphersuite_t has no named PSK cases, but accepts the raw value (measured on
    // macOS 26.2 / iOS 26.2 SDK): that value is what goes on the wire.
    guard let suite = tls_ciphersuite_t(rawValue: value) else {
        preconditionFailure("cipher suite 0x\(String(value, radix: 16)) not accepted")
    }
    sec_protocol_options_append_tls_ciphersuite(sec, suite)
}

func versionName(_ v: tls_protocol_version_t) -> String {
    switch v {
    case .TLSv12: return "TLSv1.2"
    case .TLSv13: return "TLSv1.3"
    default: return "0x" + String(v.rawValue, radix: 16)
    }
}

func cipherName(_ value: UInt16) -> String {
    switch value {
    case 0x1301: return "TLS_AES_128_GCM_SHA256"
    case 0x1302: return "TLS_AES_256_GCM_SHA384"
    case 0x1303: return "TLS_CHACHA20_POLY1305_SHA256"
    case 0xCCAC: return "TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256"
    case 0x00A8: return "TLS_PSK_WITH_AES_128_GCM_SHA256"
    default: return "0x" + String(value, radix: 16)
    }
}

// MARK: - Connection

/// One TLS connection with blocking helpers (call from a background thread).
final class Link {
    let connection: NWConnection
    private let queue = DispatchQueue(label: "anki-bully.link")
    private var buffer = Data()
    private var closed = false
    private(set) var version = "?"
    private(set) var cipher = "?"
    private(set) var handshakeSeconds = 0.0

    init(host: String, port: UInt16, identity: String, psk: Data, variant: TlsVariant = .defaults) {
        connection = NWConnection(
            host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!,
            using: tlsParameters(identity: identity, psk: psk, variant: variant))
    }

    func open(timeout: TimeInterval = 8) throws {
        let done = DispatchSemaphore(value: 0)
        var outcome: Result<Void, LinkError>? = nil
        let started = Date()
        connection.stateUpdateHandler = { [weak self] state in
            guard let self = self, outcome == nil else { return }
            switch state {
            case .ready:
                self.handshakeSeconds = Date().timeIntervalSince(started)
                self.readMetadata()
                outcome = .success(())
                done.signal()
            case .waiting(let error), .failed(let error):
                outcome = .failure(Link.classify(error))
                done.signal()
            default:
                break
            }
        }
        connection.start(queue: queue)
        if done.wait(timeout: .now() + timeout) == .timedOut {
            connection.cancel()
            throw LinkError.timeout("handshake")
        }
        if case .failure(let error) = outcome! {
            connection.cancel()
            throw error
        }
    }

    private static func classify(_ error: NWError) -> LinkError {
        switch error {
        case .posix(let code) where code == .ECONNREFUSED || code == .EHOSTUNREACH:
            return .refused("\(code)")
        case .tls(let status):
            return .tls("OSStatus \(status)")
        default:
            return .tls("\(error)")
        }
    }

    private func readMetadata() {
        guard
            let meta = connection.metadata(definition: NWProtocolTLS.definition)
                as? NWProtocolTLS.Metadata
        else { return }
        let sec = meta.securityProtocolMetadata
        version = versionName(sec_protocol_metadata_get_negotiated_tls_protocol_version(sec))
        cipher = cipherName(sec_protocol_metadata_get_negotiated_tls_ciphersuite(sec).rawValue)
    }

    func send(_ message: [String: Any]) throws {
        let body = try JSONSerialization.data(withJSONObject: message, options: [.sortedKeys])
        try sendRaw(Data([UInt8(body.count >> 8), UInt8(body.count & 0xFF)]) + body)
    }

    func sendRaw(_ data: Data) throws {
        let done = DispatchSemaphore(value: 0)
        var failure: NWError? = nil
        connection.send(content: data, completion: .contentProcessed { error in
            failure = error
            done.signal()
        })
        if done.wait(timeout: .now() + 5) == .timedOut { throw LinkError.timeout("send") }
        if failure != nil { throw LinkError.closed }
    }

    /// The next frame, decoded. Throws .closed when the desktop hangs up.
    func receive(timeout: TimeInterval = 10) throws -> [String: Any] {
        let deadline = Date().addingTimeInterval(timeout)
        while true {
            if buffer.count >= 2 {
                let length = Int(buffer[buffer.startIndex]) << 8 | Int(buffer[buffer.startIndex + 1])
                if buffer.count >= 2 + length {
                    let body = buffer.subdata(in: (buffer.startIndex + 2)..<(buffer.startIndex + 2 + length))
                    buffer = Data(buffer.dropFirst(2 + length))
                    guard let object = try JSONSerialization.jsonObject(with: body) as? [String: Any]
                    else { throw LinkError.malformed("not an object") }
                    return object
                }
            }
            if closed { throw LinkError.closed }
            let remaining = deadline.timeIntervalSinceNow
            if remaining <= 0 { throw LinkError.timeout("receive") }
            let done = DispatchSemaphore(value: 0)
            connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) {
                data, _, isComplete, error in
                if let data = data { self.buffer += data }
                if isComplete || error != nil { self.closed = true }
                done.signal()
            }
            if done.wait(timeout: .now() + remaining) == .timedOut {
                throw LinkError.timeout("receive")
            }
        }
    }

    /// Receive until a message of the given type arrives (others are returned in `skipped`).
    func expect(_ type: String, timeout: TimeInterval = 10) throws -> [String: Any] {
        let deadline = Date().addingTimeInterval(timeout)
        while true {
            let message = try receive(timeout: max(0.1, deadline.timeIntervalSinceNow))
            if message["t"] as? String == type { return message }
        }
    }

    func close() { connection.cancel() }
}
