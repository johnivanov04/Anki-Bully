// Anki Bully companion: pairing offers and key derivation.
//
// Mirrors the desktop's `anki_bully/core/companion_pairing.py`: HKDF-SHA-256 (RFC 5869,
// CryptoKit) with the same labels, the same 6-digit confirmation code, the same QR link
// (`ankibully://pair?v=1&k=…&h=…&p=…`) and the same typed code (the 160-bit secret as
// 8 groups of 4 base32 characters). Only standard constructions; nothing home-made.

import CryptoKit
import Foundation
import Security

public enum Pairing {
    static let infoPrefix = "anki-bully companion v1 "
    public static let secretBytes = 20
    public static let deviceKeyBytes = 32

    public static func hkdf(_ secret: Data, _ info: String, length: Int = 32) -> Data {
        // An empty salt means HashLen zero bytes (RFC 5869), as on the desktop.
        let key = HKDF<SHA256>.deriveKey(
            inputKeyMaterial: SymmetricKey(data: secret), salt: Data(),
            info: Data((infoPrefix + info).utf8), outputByteCount: length)
        return key.withUnsafeBytes { Data($0) }
    }

    /// The TLS pre-shared key for an offer or device secret (never the secret itself).
    public static func tlsPSK(_ secret: Data) -> Data { hkdf(secret, "tls psk") }

    /// The offer's PSK identity, derived from the secret so a typed code is self-contained.
    public static func offerID(_ secret: Data) -> String {
        "p." + Base64URL.encode(hkdf(secret, "offer id").prefix(16))
    }

    /// Six digits both screens show during pairing, e.g. "482 019".
    public static func confirmationCode(secret: Data, offerID: String, nonce: String) -> String {
        let digest = hkdf(secret, "confirm " + offerID + " " + nonce)
        let number = digest.prefix(8).reduce(UInt64(0)) { ($0 << 8) | UInt64($1) } % 1_000_000
        return String(format: "%03d %03d", Int(number / 1000), Int(number % 1000))
    }

    public static func randomHex16() -> String {
        randomBytes(16).map { String(format: "%02x", $0) }.joined()
    }

    public static func randomBytes(_ count: Int) -> Data {
        var bytes = [UInt8](repeating: 0, count: count)
        guard SecRandomCopyBytes(kSecRandomDefault, count, &bytes) == errSecSuccess else {
            fatalError("the system random number generator failed")
        }
        return Data(bytes)
    }
}

public enum Base64URL {
    public static func encode<D: DataProtocol>(_ data: D) -> String {
        Data(data).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    /// Strict: only the URL-safe alphabet, no padding.
    public static func decode(_ text: String) -> Data? {
        guard text.utf8.allSatisfy(Field.isBase64URL) else { return nil }
        var s = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        s += String(repeating: "=", count: (4 - s.count % 4) % 4)
        return Data(base64Encoded: s)
    }
}

public enum PairingCodeError: Error, Equatable {
    case notAPairingLink
    case invalidLink
    case invalidCode
    case invalidAddress
}

/// A pairing offer as the phone receives it: where the desktop listens, and the secret.
public struct Ticket: Equatable {
    public let host: String
    public let port: UInt16
    let secret: Data

    public var offerID: String { Pairing.offerID(secret) }

    public init(host: String, port: UInt16, secret: Data) {
        self.host = host
        self.port = port
        self.secret = secret
    }

    /// From the QR code: `ankibully://pair?v=1&k=<secret>&h=<host>&p=<port>`.
    public static func parse(link: String) throws -> Ticket {
        guard let url = URLComponents(string: link), url.scheme == "ankibully", url.host == "pair" else {
            throw PairingCodeError.notAPairingLink
        }
        guard let items = url.queryItems, items.count == 4 else { throw PairingCodeError.invalidLink }
        var query: [String: String] = [:]
        for item in items {
            guard query[item.name] == nil, let value = item.value else { throw PairingCodeError.invalidLink }
            query[item.name] = value
        }
        guard Set(query.keys) == ["v", "k", "h", "p"], query["v"] == "1",
            let secret = Base64URL.decode(query["k"]!), secret.count == Pairing.secretBytes,
            let port = UInt16(query["p"]!), port > 0,
            let host = query["h"], Ticket.plausibleHost(host)
        else { throw PairingCodeError.invalidLink }
        return Ticket(host: host, port: port, secret: secret)
    }

    /// From the typed code and address the desktop shows when there's no camera.
    public static func parse(code: String, address: String) throws -> Ticket {
        let secret = try secret(fromCode: code)
        let (host, port) = try parse(address: address)
        return Ticket(host: host, port: port, secret: secret)
    }

    /// Accepts the code with or without dashes and spaces, in any case.
    public static func secret(fromCode code: String) throws -> Data {
        let text = code.uppercased().filter { $0 != "-" && $0 != " " }
        let alphabet = Array("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
        guard text.count == 32 else { throw PairingCodeError.invalidCode }
        var bits = 0
        var value = 0
        var out = Data()
        for ch in text {
            guard let index = alphabet.firstIndex(of: ch) else { throw PairingCodeError.invalidCode }
            value = (value << 5) | index
            bits += 5
            if bits >= 8 {
                bits -= 8
                out.append(UInt8((value >> bits) & 0xFF))
            }
        }
        guard out.count == Pairing.secretBytes else { throw PairingCodeError.invalidCode }
        return out
    }

    /// "192.168.1.20:47800" or "[fe80::1%en0]:47800", as the desktop writes it.
    public static func parse(address: String) throws -> (String, UInt16) {
        let text = address.trimmingCharacters(in: .whitespaces)
        let host: Substring
        let portText: Substring
        if text.hasPrefix("[") {
            guard let close = text.firstIndex(of: "]"),
                text.index(after: close) < text.endIndex, text[text.index(after: close)] == ":"
            else { throw PairingCodeError.invalidAddress }
            host = text[text.index(after: text.startIndex)..<close]
            portText = text[text.index(close, offsetBy: 2)...]
        } else {
            guard let colon = text.lastIndex(of: ":"), !text[..<colon].contains(":") else {
                throw PairingCodeError.invalidAddress
            }
            host = text[..<colon]
            portText = text[text.index(after: colon)...]
        }
        guard let port = UInt16(portText), port > 0, plausibleHost(String(host)) else {
            throw PairingCodeError.invalidAddress
        }
        return (String(host), port)
    }

    /// A literal IP address (the desktop always offers one), never a name to resolve.
    static func plausibleHost(_ host: String) -> Bool {
        guard !host.isEmpty, host.count <= 64 else { return false }
        let allowed = Set("0123456789abcdefABCDEF.:%")
        let scopeOK = host.split(separator: "%").count <= 2
        let zone = host.split(separator: "%").dropFirst().first.map(String.init) ?? ""
        let address = host.split(separator: "%").first.map(String.init) ?? ""
        return scopeOK && address.allSatisfy(allowed.contains)
            && zone.allSatisfy { $0.isLetter || $0.isNumber } && (address.contains(".") || address.contains(":"))
    }
}
