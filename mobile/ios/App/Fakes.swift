// Anki Bully companion: fakes for the debug-only demo scenes and the unit tests.
// Compiled into debug builds only.

#if DEBUG
import FamilyControls
import Foundation

/// A desktop that answers like Anki Bully's listener does (hello → welcome + study,
/// numbered messages → ack, unpair → ack + bye), and records what it received.
final class LoopbackDesktop: Connecting {
    enum Mode: Equatable {
        case answer
        case fail(LinkError)
    }

    var mode: Mode = .answer
    var study: StudyState = .studying(session: String(repeating: "ab", count: 16))
    var confirmPairing = true
    var dropAcks = false
    var device = "d." + String(repeating: "A", count: 22)
    var key = Base64URL.encode(Data(repeating: 7, count: 32))
    private(set) var received: [Message] = []
    private(set) var connections: [(host: String, port: UInt16, identity: String)] = []
    private(set) var acked: Int = 0
    private let lock = NSLock()

    func connect(host: String, port: UInt16, identity: String, psk: Data, timeout: TimeInterval) throws -> Transport {
        lock.lock()
        connections.append((host, port, identity))
        lock.unlock()
        if case .fail(let error) = mode { throw error }
        return LoopbackTransport(desktop: self, pairing: identity.hasPrefix("p."))
    }

    fileprivate func record(_ message: Message) {
        lock.lock()
        received.append(message)
        if let seq = message.int("seq") { acked = max(acked, seq) }
        lock.unlock()
    }

    func messages(_ type: String) -> [Message] {
        lock.lock()
        defer { lock.unlock() }
        return received.filter { $0.type == type }
    }

    var studyMessage: [String: Any] {
        switch study {
        case .idle: return ["t": "study", "state": "idle", "lease": 0]
        case .studying(let s): return ["t": "study", "state": "studying", "session": s, "lease": 45]
        case .onBreak(let s): return ["t": "study", "state": "break", "session": s, "lease": 45]
        }
    }
}

final class LoopbackTransport: Transport {
    let desktop: LoopbackDesktop
    let pairing: Bool
    private var inbox: [Message] = []
    private var closed = false
    let tlsDescription = "loopback"

    init(desktop: LoopbackDesktop, pairing: Bool) {
        self.desktop = desktop
        self.pairing = pairing
    }

    func send(_ frame: Data) throws {
        guard !closed else { throw LinkError.closed }
        let message = try Frames.decodePhone(frame.dropFirst(2))
        desktop.record(message)
        switch message.type {
        case "pair":
            if desktop.confirmPairing {
                queue(["t": "paired", "device": desktop.device, "key": desktop.key])
            } else {
                closed = true
            }
        case "hello":
            queue(["t": "welcome", "v": 1, "acked": 0])
            queue(desktop.studyMessage)
        case "hb":
            break
        default:
            if !desktop.dropAcks, let seq = message.int("seq") { queue(["t": "ack", "seq": seq]) }
            if message.type == "unpair" { queue(["t": "bye", "reason": "unpaired"]) }
        }
    }

    private func queue(_ raw: [String: Any]) {
        inbox.append(try! validate(raw, Schema.desktop))
    }

    func receive(timeout: TimeInterval) throws -> Message {
        if !inbox.isEmpty { return inbox.removeFirst() }
        if closed { throw LinkError.closed }
        throw LinkError.timeout
    }

    func close() { closed = true }
}

final class FakeScheduler: ActivityScheduling {
    var scheduled: Set<Activity> = []
    var failNext = false
    private(set) var started: [(Activity, Int, [Int])] = []
    private(set) var stopped: [Set<Activity>] = []

    func startMonitor(from start: Date, minutes: Int, thresholds: [Int], selection: FamilyActivitySelection) throws {
        if failNext { failNext = false; throw NSError(domain: "DeviceActivity", code: 1) }
        scheduled.insert(.monitor)
        started.append((.monitor, minutes, thresholds))
    }

    func startBlock(from start: Date, minutes: Int) throws {
        if failNext { failNext = false; throw NSError(domain: "DeviceActivity", code: 1) }
        scheduled.insert(.block)
        started.append((.block, minutes, []))
    }

    func stop(_ activities: Set<Activity>) {
        scheduled.subtract(activities)
        stopped.append(activities)
    }
}

final class FakeShields: Shielding {
    private(set) var isUp = false
    private(set) var raised = 0
    private(set) var lifted = 0
    func raise(_ selection: FamilyActivitySelection) { isUp = true; raised += 1 }
    func lift() { isUp = false; lifted += 1 }
    func forceUp() { isUp = true }
}

final class FakeAuthorizer: Authorizing {
    var status: AuthStatus
    var failure: AuthFailure?
    init(_ status: AuthStatus, failure: AuthFailure? = nil) {
        self.status = status
        self.failure = failure
    }
    func request() async -> AuthFailure? {
        if failure == nil { status = .approved }
        return failure
    }
}

extension DemoScene {
    static func fromLaunchArguments() -> DemoScene? {
        let args = ProcessInfo.processInfo.arguments
        guard let i = args.firstIndex(of: "-demo"), i + 1 < args.count else { return nil }
        let name = args[i + 1]
        let pairing: PairingStep? = name == "pairing" ? .confirm(code: "482 019") : nil
        return DemoScene(name: name, summary: SelectionSummary(apps: 3, categories: 1, sites: 0), pairing: pairing)
    }

    func environment() -> AppEnvironment {
        let now = Date()
        var state = SharedState()
        let desktop = LoopbackDesktop()
        if name == "monitoring" || name == "both" {
            state.monitor = MonitorBinding(desktopSession: String(repeating: "ab", count: 16),
                                           started: now.addingTimeInterval(-6 * 60),
                                           ends: now.addingTimeInterval(24 * 60), reported: [10, 30])
            state.lastReport = ReportNote(at: now.addingTimeInterval(-90), threshold: 30, outcome: .delivered)
        }
        if name == "blocking" || name == "both" {
            state.block = BlockState(started: now.addingTimeInterval(-5 * 60), ends: now.addingTimeInterval(55 * 60))
        }
        let scheduler = FakeScheduler()
        if state.monitor != nil { scheduler.scheduled.insert(.monitor) }
        if state.block != nil { scheduler.scheduled.insert(.block) }
        let shields = FakeShields()
        if state.block != nil { shields.forceUp() }
        let paired = !["welcome", "unpaired", "pairing"].contains(name)
        let credentials = MemoryCredentialStore(
            paired ? try! DeviceCredential(device: desktop.device, key: Data(repeating: 7, count: 32),
                                           host: "192.0.2.10", port: 47800) : nil)
        return AppEnvironment(credentials: credentials, state: MemoryStateStore(state), connector: desktop,
                              scheduler: scheduler, shields: shields,
                              authorizer: FakeAuthorizer(["unpaired", "welcome"].contains(name) ? .notDetermined : .approved),
                              demo: self)
    }
}
#endif
