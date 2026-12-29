// Anki Bully companion: the paired desktop, and where its key is kept.
//
// The device credential (a random identifier and a 256-bit key the desktop created at
// pairing) and the desktop's address live only in the Keychain, in an access group that
// only this app and its monitor extension hold. Readable after the first unlock (so a
// threshold callback while the phone is locked can still report), never synchronized to
// iCloud and never restored to another device. Never in preferences, the App Group,
// logs or crash reports.

import Foundation
import Security

public struct DeviceCredential: Codable, Equatable {
    public let device: String
    let key: Data
    public let host: String
    public let port: UInt16

    public init(device: String, key: Data, host: String, port: UInt16) throws {
        guard Field.deviceID.accepts(device), key.count == Pairing.deviceKeyBytes,
            Ticket.plausibleHost(host), port > 0
        else { throw CredentialError.invalid }
        self.device = device
        self.key = key
        self.host = host
        self.port = port
    }

    /// The TLS pre-shared key for this device (the key itself never goes on the wire).
    var psk: Data { Pairing.tlsPSK(key) }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        try self.init(
            device: c.decode(String.self, forKey: .device), key: c.decode(Data.self, forKey: .key),
            host: c.decode(String.self, forKey: .host), port: c.decode(UInt16.self, forKey: .port))
    }
}

extension DeviceCredential: CustomStringConvertible, CustomDebugStringConvertible {
    // Never print the key, the identifier or the desktop's address.
    public var description: String { "DeviceCredential(<redacted>)" }
    public var debugDescription: String { description }
}

public enum CredentialError: Error, Equatable {
    case invalid
    case keychain(OSStatus)
}

public protocol CredentialStoring: AnyObject {
    func load() throws -> DeviceCredential?
    func save(_ credential: DeviceCredential) throws
    func delete() throws
}

/// The real store: one generic-password item in the shared Keychain access group.
public final class KeychainCredentialStore: CredentialStoring {
    let service: String
    let group: String?

    /// `group` is "<team id>.<bundle prefix>.companion.shared" (from Info.plist), or nil in
    /// tests, which then use the app's default access group.
    public init(service: String = "ankibully.companion.desktop", group: String?) {
        self.service = service
        self.group = group
    }

    /// The access group named in the bundle's Info.plist (`KeychainGroup`).
    public static func fromBundle() -> KeychainCredentialStore {
        KeychainCredentialStore(group: Bundle.main.object(forInfoDictionaryKey: "KeychainGroup") as? String)
    }

    private var base: [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: "paired-desktop",
            kSecAttrSynchronizable as String: false,
        ]
        if let group { query[kSecAttrAccessGroup as String] = group }
        return query
    }

    public func load() throws -> DeviceCredential? {
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = item as? Data else { throw CredentialError.keychain(status) }
        // A record that doesn't decode as exactly what we wrote is treated as no pairing.
        return try? JSONDecoder().decode(DeviceCredential.self, from: data)
    }

    public func save(_ credential: DeviceCredential) throws {
        try delete()
        var query = base
        query[kSecValueData as String] = try JSONEncoder().encode(credential)
        query[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(query as CFDictionary, nil)
        guard status == errSecSuccess else { throw CredentialError.keychain(status) }
    }

    public func delete() throws {
        let status = SecItemDelete(base as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw CredentialError.keychain(status)
        }
    }

    /// For tests: the item's protection class as stored.
    func storedAccessibility() -> String? {
        var query = base
        query[kSecReturnAttributes as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
            let attributes = item as? [String: Any]
        else { return nil }
        return attributes[kSecAttrAccessible as String] as? String
    }
}

/// In memory, for tests and previews.
public final class MemoryCredentialStore: CredentialStoring {
    public var credential: DeviceCredential?
    public var failSave = false
    public init(_ credential: DeviceCredential? = nil) { self.credential = credential }
    public func load() throws -> DeviceCredential? { credential }
    public func save(_ credential: DeviceCredential) throws {
        if failSave { throw CredentialError.keychain(errSecIO) }
        self.credential = credential
    }
    public func delete() throws { credential = nil }
}
