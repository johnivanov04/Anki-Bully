// Anki Bully companion: the minimum state the app and its monitor extension share.
//
// Kept in one small JSON file in the App Group container. Every change is a locked
// read-modify-write (`flock`), because the app and the extension are separate processes
// that can run at the same moment (a threshold callback while the user taps Stop).
//
// What is here, and why:
//   * `epoch`, `seq`: the protocol's per-phone message numbering. A number is saved
//     before it is used, so a crash can't send the same number twice.
//   * `monitor`: the running accountability schedule: the desktop review session it is
//     bound to (a random token from the desktop, meaningless elsewhere), when it started
//     and ends, and which thresholds were already reported.
//   * `block`: the running strict-focus block: when it started and ends.
//   * notes for the app's status screen (the last report's outcome, why monitoring ended).
// What is never here: the device key, the desktop's address, the pairing code, the
// selected apps (opaque tokens stay in the app's own storage), or any usage history.

import Foundation

public struct MonitorBinding: Codable, Equatable {
    public let id: UUID
    /// The desktop's review-session token this schedule reports to (and only to).
    public let desktopSession: String
    public let started: Date
    public let ends: Date
    public var reported: [Int]

    public init(id: UUID = UUID(), desktopSession: String, started: Date, ends: Date, reported: [Int] = []) {
        self.id = id
        self.desktopSession = desktopSession
        self.started = started
        self.ends = ends
        self.reported = reported
    }
}

public struct BlockState: Codable, Equatable {
    public let id: UUID
    public let started: Date
    public let ends: Date

    public init(id: UUID = UUID(), started: Date, ends: Date) {
        self.id = id
        self.started = started
        self.ends = ends
    }
}

/// Why accountability monitoring ended (shown to the user; never sent anywhere).
public enum MonitorEnd: String, Codable, Equatable {
    case scheduledEnd
    case stoppedByUser
    case newDesktopSession  // Anki started another review session: this one's count no longer applies
    case desktopSessionOver  // Anki said the review session ended
    case screenTimeOff  // Screen Time access was turned off
    case unpaired
}

public enum ReportOutcome: String, Codable, Equatable {
    case delivered
    case desktopOnBreak
    case desktopNotReviewing  // nothing listening: Anki isn't reviewing (or isn't reachable there)
    case desktopUnreachable
    case localNetworkUnavailable
    case notAccepted  // the desktop no longer knows this phone (unpaired there)
    case failed
}

public struct ReportNote: Codable, Equatable {
    public let at: Date
    public let threshold: Int
    public let outcome: ReportOutcome
}

public struct EndNote: Codable, Equatable {
    public let at: Date
    public let reason: MonitorEnd
}

public struct SharedState: Codable, Equatable {
    public var epoch: String?
    public var seq: Int = 0
    public var monitor: MonitorBinding?
    public var block: BlockState?
    public var lastReport: ReportNote?
    public var lastMonitorEnd: EndNote?

    public init() {}

    /// The protocol epoch, created on first use.
    public mutating func currentEpoch() -> String {
        if let epoch { return epoch }
        let fresh = Pairing.randomHex16()
        epoch = fresh
        return fresh
    }

    /// A new pairing numbers its messages afresh.
    public mutating func resetNumbering() {
        epoch = Pairing.randomHex16()
        seq = 0
    }
}

public protocol StateStoring: AnyObject {
    func read() -> SharedState
    /// Atomic read-modify-write; the change is saved when `body` returns.
    @discardableResult
    func update<T>(_ body: (inout SharedState) throws -> T) rethrows -> T
}

/// The real store: a JSON file plus a lock file in the App Group container.
public final class FileStateStore: StateStoring {
    let url: URL
    let lockURL: URL

    public init(directory: URL) {
        url = directory.appendingPathComponent("companion-state.json")
        lockURL = directory.appendingPathComponent("companion-state.lock")
    }

    /// The App Group's container (named in Info.plist as `AppGroup`), or nil if the
    /// entitlement is missing.
    public static func appGroup() -> FileStateStore? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "AppGroup") as? String,
            let directory = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)
        else { return nil }
        return FileStateStore(directory: directory)
    }

    public func read() -> SharedState {
        withLock { load() }
    }

    @discardableResult
    public func update<T>(_ body: (inout SharedState) throws -> T) rethrows -> T {
        try withLock {
            var state = load()
            let result = try body(&state)
            save(state)
            return result
        }
    }

    private func load() -> SharedState {
        guard let data = try? Data(contentsOf: url),
            let state = try? JSONDecoder().decode(SharedState.self, from: data)
        else { return SharedState() }  // missing or damaged: start clean (no secrets live here)
        return state
    }

    private func save(_ state: SharedState) {
        guard let data = try? JSONEncoder().encode(state) else { return }
        // Atomic replace; readable while the phone is locked after first unlock, like the key.
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    private func withLock<T>(_ body: () throws -> T) rethrows -> T {
        let fd = open(lockURL.path, O_RDWR | O_CREAT, 0o600)
        if fd >= 0 { flock(fd, LOCK_EX) }
        defer {
            if fd >= 0 {
                flock(fd, LOCK_UN)
                close(fd)
            }
        }
        return try body()
    }
}

/// In memory, for tests and previews.
public final class MemoryStateStore: StateStoring {
    private var state: SharedState
    private let lock = NSLock()
    public init(_ state: SharedState = SharedState()) { self.state = state }
    public func read() -> SharedState {
        lock.lock()
        defer { lock.unlock() }
        return state
    }
    @discardableResult
    public func update<T>(_ body: (inout SharedState) throws -> T) rethrows -> T {
        lock.lock()
        defer { lock.unlock() }
        return try body(&state)
    }
}
