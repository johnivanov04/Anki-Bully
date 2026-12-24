// Phase 6B.1 spike (development only): what the Screen Time app and its monitor extension share.
//
// * The paired device credential lives in the Keychain, in an access group only this app
//   and its extension hold (never in shared preferences). Readable after the first unlock,
//   so a callback while the phone is locked can still use it; never synced or backed up
//   to another device.
// * Non-secret state (session token, sequence counter, epoch, probe flags) lives in the
//   App Group's preferences, shared with the extension.
// * `reportToDesktop` is the whole extension-side protocol: TLS-PSK handshake, hello,
//   read the desktop's study state, report one cumulative-usage threshold, wait for the
//   acknowledgement, hang up. If the desktop's session is over, monitoring stops here.

import DeviceActivity
import FamilyControls
import Foundation
import ManagedSettings
import Security

let appGroup = "group.dev.ankibully.spike"

extension DeviceActivityName {
    static let study = Self("study")
    static let probe = Self("probe")
}

enum Spike {
    static var defaults: UserDefaults { UserDefaults(suiteName: appGroup)! }
    static let thresholds = [10, 30, 60, 120, 180]
    static let shieldStore = ManagedSettingsStore(named: .init("study"))

    static var logURL: URL {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroup)!
            .appendingPathComponent("screentime.log")
    }

    /// Timings, counts and fixed words only: never keys, codes or app names.
    static func log(_ source: String, _ text: String) {
        let line = "\(Date().timeIntervalSince1970) \(source) \(text)\n"
        if let handle = try? FileHandle(forWritingTo: logURL) {
            handle.seekToEndOfFile()
            handle.write(line.data(using: .utf8)!)
            try? handle.close()
        } else {
            try? line.data(using: .utf8)!.write(to: logURL)
        }
    }

    static var epoch: String {
        if let epoch = defaults.string(forKey: "epoch") { return epoch }
        let epoch = randomHex16()
        defaults.set(epoch, forKey: "epoch")
        return epoch
    }

    /// Numbers are saved before use, so a crash can't send the same number twice.
    static func nextSeq() -> Int {
        let seq = defaults.integer(forKey: "seq") + 1
        defaults.set(seq, forKey: "seq")
        return seq
    }

    static var session: String? {
        get { defaults.string(forKey: "session") }
        set { defaults.set(newValue, forKey: "session") }
    }

    /// When the current study schedule is due to end (seconds since 1970, 0 when none).
    /// Written before `startMonitoring`, so the `intervalDidEnd` that iOS sends for the
    /// schedule being replaced can tell it isn't the end of the new one.
    static var sessionEnds: TimeInterval {
        get { defaults.double(forKey: "sessionEnds") }
        set { defaults.set(newValue, forKey: "sessionEnds") }
    }

    static func usageEvents(_ seconds: [Int], _ selection: FamilyActivitySelection)
        -> [DeviceActivityEvent.Name: DeviceActivityEvent]
    {
        var events: [DeviceActivityEvent.Name: DeviceActivityEvent] = [:]
        for n in seconds {
            events[.init("used\(n)s")] = DeviceActivityEvent(
                applications: selection.applicationTokens, categories: selection.categoryTokens,
                webDomains: selection.webDomainTokens, threshold: DateComponents(second: n))
        }
        return events
    }

    static var selection: FamilyActivitySelection {
        guard let data = defaults.data(forKey: "selection"),
            let saved = try? JSONDecoder().decode(FamilyActivitySelection.self, from: data)
        else { return FamilyActivitySelection() }
        return saved
    }

    static func schedule(minutes: Int) -> DeviceActivitySchedule {
        let now = Date()
        let calendar = Calendar.current
        return DeviceActivitySchedule(
            intervalStart: calendar.dateComponents([.hour, .minute, .second], from: now),
            intervalEnd: calendar.dateComponents(
                [.hour, .minute, .second], from: now.addingTimeInterval(TimeInterval(minutes * 60))),
            repeats: false)
    }

    /// Resident memory of this process (the extension's limit is what matters).
    static func footprintMB() -> String {
        var info = task_vm_info_data_t()
        var count = mach_msg_type_number_t(
            MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<integer_t>.size)
        let result = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count)
            }
        }
        guard result == KERN_SUCCESS else { return "?" }
        return String(format: "%.1f MB", Double(info.phys_footprint) / 1_048_576)
    }
}

// MARK: - Keychain

struct StoredCredential: Codable {
    let device: String
    let key: Data
    let host: String
    let port: UInt16
}

enum Keychain {
    static let service = "dev.ankibully.spike.companion"
    /// "<team>.dev.ankibully.spike.shared", from Info.plist ($(AppIdentifierPrefix) expanded).
    static var group: String { Bundle.main.object(forInfoDictionaryKey: "KeychainGroup") as! String }

    private static var base: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
         kSecAttrAccount as String: "device", kSecAttrAccessGroup as String: group]
    }

    @discardableResult
    static func save(_ credential: StoredCredential) -> OSStatus {
        delete()
        var query = base
        query[kSecValueData as String] = try! JSONEncoder().encode(credential)
        query[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(query as CFDictionary, nil)
    }

    static func load() -> (StoredCredential?, OSStatus) {
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess, let data = item as? Data,
            let credential = try? JSONDecoder().decode(StoredCredential.self, from: data)
        else { return (nil, status) }
        return (credential, status)
    }

    @discardableResult
    static func delete() -> OSStatus { SecItemDelete(base as CFDictionary) }
}

// MARK: - Talking to the desktop

/// TLS-PSK with the device key, hello, welcome, the study state. The caller sends more.
func openDeviceLink(_ c: StoredCredential) throws -> (Link, [String: Any]) {
    let link = Link(host: c.host, port: c.port, identity: c.device, psk: tlsPSK(c.key),
                    variant: .ecdhePskChacha)
    try link.open(timeout: 5)
    try link.send(["t": "hello", "v": 1, "epoch": Spike.epoch, "caps": ["usage_threshold"]])
    _ = try link.expect("welcome", timeout: 5)
    let study = try link.expect("study", timeout: 5)
    return (link, study)
}

func sendAcked(_ link: Link, _ message: [String: Any]) throws -> Int {
    var m = message
    let seq = Spike.nextSeq()
    m["seq"] = seq
    try link.send(m)
    while true {
        let reply = try link.receive(timeout: 5)
        if reply["t"] as? String == "ack", reply["seq"] as? Int == seq { return seq }
        if reply["t"] as? String == "bye" { throw LinkError.closed }
    }
}

/// End everything this app started: monitoring and shields (the desktop's session is over).
func stopEverything(_ source: String, _ why: String) {
    DeviceActivityCenter().stopMonitoring()
    Spike.shieldStore.clearAllSettings()
    Spike.session = nil
    Spike.sessionEnds = 0
    Spike.log(source, "stopped monitoring and cleared shields: \(why)")
}

/// One message to the desktop, bound to the session the schedule was started for.
/// Returns what happened, for the log.
func reportToDesktop(_ source: String, started: Date, _ body: [String: Any]) {
    guard let session = Spike.session else {
        Spike.log(source, "no desktop session (local block or stopped): not reported")
        return
    }
    let (stored, status) = Keychain.load()
    guard let credential = stored else {
        Spike.log(source, "no credential in the Keychain (OSStatus \(status)): not reported")
        return
    }
    do {
        let (link, study) = try openDeviceLink(credential)
        defer { link.close() }
        let handshake = String(format: "%.0f ms", link.handshakeSeconds * 1000)
        let state = study["state"] as? String ?? "?"
        if state == "studying", study["session"] as? String == session {
            var message = body
            message["session"] = session
            message["age_ms"] = Int(Date().timeIntervalSince(started) * 1000)
            let seq = try sendAcked(link, message)
            Spike.log(source, "reported \(body["t"] ?? "?") seq \(seq): \(link.version) " +
                      "\(link.cipher), handshake \(handshake), acknowledged " +
                      String(format: "%.0f ms", Date().timeIntervalSince(started) * 1000) +
                      " after the callback")
        } else if state == "break", study["session"] as? String == session {
            Spike.log(source, "desktop on a break: not reported (handshake \(handshake))")
        } else {
            stopEverything(source, "the desktop's session is over (state \(state))")
        }
    } catch {
        Spike.log(source, "desktop unreachable: \(error) after " +
                  String(format: "%.0f ms", Date().timeIntervalSince(started) * 1000) +
                  "; monitoring continues until the schedule ends")
    }
}
