// Anki Bully companion: the wire format, protocol version 1.
//
// A Swift mirror of the desktop's `anki_bully/core/companion_protocol.py` (the authority).
// Frames are a 2-byte big-endian length followed by one UTF-8 JSON object of at most
// 1024 bytes. Every message type has an exact key set; values are bounded integers,
// fixed words or fixed-format random tokens, so the format can't carry app names,
// bundle identifiers, URLs or any other text. Outgoing messages are validated before
// they are sent, so this app can't emit anything the desktop would reject.

import Foundation

public enum Wire {
    public static let version = 1
    public static let maxFrame = 1024
    public static let maxSeq = 9_007_199_254_740_991  // 2^53 - 1, exact in JSON everywhere
    public static let maxAgeMs = 24 * 3600 * 1000
    public static let maxUsedSeconds = 4 * 3600
    public static let maxLeaseSeconds = 600

    /// What this phone can report: cumulative-usage thresholds only (iOS has no
    /// "stopped using it" event, so never `phone_use` or `cleared`).
    public static let iPhoneCaps = ["usage_threshold"]

    public static let studyStates: Set<String> = ["idle", "studying", "break"]
    public static let unavailableReasons: Set<String> = [
        "permission_revoked", "not_authorized", "unsupported", "paused_by_user", "system",
    ]
    public static let byeReasons: Set<String> = [
        "unpaired", "disabled", "replaced", "unsupported_version", "protocol_error", "session_end",
    ]
    public static let monitoringStates: Set<String> = ["active", "dormant", "unavailable"]
}

public enum WireError: Error, Equatable, CustomStringConvertible {
    case frameTooLarge
    case malformed
    case unknownType
    case keys(String)
    case value(String)

    public var description: String {
        switch self {
        case .frameTooLarge: return "frame too large"
        case .malformed: return "malformed frame"
        case .unknownType: return "unknown message type"
        case .keys(let t): return "\(t): unexpected or missing keys"
        case .value(let t): return "invalid \(t)"
        }
    }
}

// MARK: - Field checks

enum Field {
    case int(ClosedRange<Int>)
    case word(Set<String>)
    case hex16  // 16 random bytes as 32 lowercase hex digits
    case token  // 32 random bytes, base64url without padding (43 characters)
    case deviceID  // "d." + 16 random bytes in base64url (22 characters)
    case caps

    func accepts(_ value: Any) -> Bool {
        switch self {
        case .int(let range):
            guard let n = Field.integer(value) else { return false }
            return range.contains(n)
        case .word(let allowed):
            guard let s = value as? String else { return false }
            return allowed.contains(s)
        case .hex16:
            guard let s = value as? String else { return false }
            return s.utf8.count == 32 && s.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
        case .token:
            guard let s = value as? String else { return false }
            return s.utf8.count == 43 && s.utf8.allSatisfy(Field.isBase64URL)
        case .deviceID:
            guard let s = value as? String, s.hasPrefix("d.") else { return false }
            let rest = s.utf8.dropFirst(2)
            return rest.count == 22 && rest.allSatisfy(Field.isBase64URL)
        case .caps:
            guard let list = value as? [Any], list.count <= 4 else { return false }
            let words = list.compactMap { $0 as? String }
            let known: Set<String> = ["phone_use", "cleared", "usage_threshold"]
            return words.count == list.count && Set(words).count == words.count
                && words.allSatisfy(known.contains)
        }
    }

    static func isBase64URL(_ c: UInt8) -> Bool {
        (65...90).contains(c) || (97...122).contains(c) || (48...57).contains(c) || c == 45 || c == 95
    }

    /// An integer, and only an integer: JSON booleans and fractions are refused, as the
    /// desktop does (`type(value) is int`).
    static func integer(_ value: Any) -> Int? {
        guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else {
            return nil
        }
        switch String(cString: number.objCType) {
        case "c", "s", "i", "l", "q":
            return number.intValue
        case "C", "S", "I", "L", "Q":
            return number.uint64Value <= UInt64(Int.max) ? Int(number.uint64Value) : nil
        default:
            return nil  // floating point ("10.0"): the desktop refuses it too
        }
    }
}

enum Schema {
    static let seq = Field.int(1...Wire.maxSeq)
    static let age = Field.int(0...Wire.maxAgeMs)

    /// Messages this phone sends (a subset of the desktop's PHONE_MESSAGES: no Android types).
    static let phone: [String: [String: Field]] = [
        "hello": ["v": .int(1...255), "epoch": .hex16, "caps": .caps],
        "status": ["seq": seq, "monitoring": .word(Wire.monitoringStates), "reason": .word(Wire.unavailableReasons)],
        "usage": ["seq": seq, "age_ms": age, "session": .hex16, "used_s": .int(1...Wire.maxUsedSeconds)],
        "hb": [:],
        "unpair": ["seq": seq],
        "pair": ["v": .int(1...255), "nonce": .hex16],
    ]

    static let desktop: [String: [String: Field]] = [
        "welcome": ["v": .int(1...255), "acked": .int(0...Wire.maxSeq)],
        "study": ["state": .word(Wire.studyStates), "session": .hex16, "lease": .int(0...Wire.maxLeaseSeconds)],
        "ack": ["seq": seq],
        "bye": ["reason": .word(Wire.byeReasons)],
        "paired": ["device": .deviceID, "key": .token],
    ]

    static let optional: [String: Set<String>] = ["status": ["reason"], "study": ["session"]]
}

// MARK: - Messages

/// A validated message (from the desktop, or about to be sent by this phone).
public struct Message: Equatable {
    public let type: String
    let fields: [String: AnyHashable]

    public func string(_ key: String) -> String? { fields[key] as? String }
    public func int(_ key: String) -> Int? { fields[key].flatMap { Field.integer($0.base) } }

    public static func == (a: Message, b: Message) -> Bool { a.type == b.type && a.fields == b.fields }
}

func validate(_ raw: Any, _ schema: [String: [String: Field]]) throws -> Message {
    guard let object = raw as? [String: Any] else { throw WireError.malformed }
    guard let type = object["t"] as? String, let spec = schema[type] else { throw WireError.unknownType }
    var fields = object
    fields.removeValue(forKey: "t")
    let optional = Schema.optional[type] ?? []
    let keys = Set(fields.keys)
    let unknown = keys.subtracting(spec.keys)
    let missing = Set(spec.keys).subtracting(optional).subtracting(keys)
    guard unknown.isEmpty, missing.isEmpty else { throw WireError.keys(type) }
    for (key, value) in fields where !(spec[key]!.accepts(value)) {
        throw WireError.value("\(type).\(key)")
    }
    if type == "status", (fields["monitoring"] as? String == "unavailable") != (fields["reason"] != nil) {
        throw WireError.value("status: reason goes with unavailable only")
    }
    if type == "study" {
        let idle = fields["state"] as? String == "idle"
        if idle == (fields["session"] != nil) { throw WireError.value("study: session") }
        if idle != (Field.integer(fields["lease"]!) == 0) { throw WireError.value("study: lease") }
    }
    var hashable: [String: AnyHashable] = [:]
    for (key, value) in fields {
        if let list = value as? [String] { hashable[key] = list } else if let h = value as? AnyHashable { hashable[key] = h }
    }
    return Message(type: type, fields: hashable)
}

public enum Frames {
    /// One phone frame, validated against the protocol first.
    public static func encode(_ type: String, _ fields: [String: Any] = [:]) throws -> Data {
        var object = fields
        object["t"] = type
        _ = try validate(object, Schema.phone)
        let body = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        guard body.count <= Wire.maxFrame else { throw WireError.frameTooLarge }
        return Data([UInt8(body.count >> 8), UInt8(body.count & 0xFF)]) + body
    }

    /// A desktop frame's body, decoded and validated.
    public static func decodeDesktop(_ body: Data) throws -> Message {
        guard body.count <= Wire.maxFrame else { throw WireError.frameTooLarge }
        guard let raw = try? JSONSerialization.jsonObject(with: body, options: []) else {
            throw WireError.malformed
        }
        return try validate(raw, Schema.desktop)
    }

    /// For tests: decode a frame this phone produced.
    public static func decodePhone(_ body: Data) throws -> Message {
        guard let raw = try? JSONSerialization.jsonObject(with: body, options: []) else {
            throw WireError.malformed
        }
        return try validate(raw, Schema.phone)
    }
}

/// Reassembles frames from a byte stream (any split, any coalescing).
public struct FrameReader {
    private var buffer = Data()
    public init() {}

    public mutating func feed(_ data: Data) throws -> [Data] {
        buffer.append(data)
        var frames: [Data] = []
        while buffer.count >= 2 {
            let start = buffer.startIndex
            let length = Int(buffer[start]) << 8 | Int(buffer[start + 1])
            guard length <= Wire.maxFrame else { throw WireError.frameTooLarge }
            guard buffer.count >= 2 + length else { break }
            frames.append(buffer.subdata(in: (start + 2)..<(start + 2 + length)))
            buffer = Data(buffer.dropFirst(2 + length))
        }
        return frames
    }
}
