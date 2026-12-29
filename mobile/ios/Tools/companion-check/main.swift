// Development tool (macOS): drives the iPhone app's own protocol code against a real
// desktop listener, for `desktop_interop.py`. Synthetic events only; no Screen Time.
// Built with swiftc from Shared/Core (see desktop_interop.py). Never shipped.
//
//   companion-check pair <link> <dir>         pair; prints "code NNN NNN", then "paired"
//   companion-check study <dir>               prints idle | studying | break
//   companion-check bind <dir> <minutes>      bind a schedule to the current review session
//   companion-check threshold <dir> <event> [age seconds]
//   companion-check status <dir> active|paused
//   companion-check unpair <dir>
//
// <dir> holds this tool's test credential (a throwaway key) and shared state.

import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
let args = CommandLine.arguments
guard args.count >= 3 else {
    print("usage: companion-check <command> …")
    exit(2)
}

final class FileCredentialStore: CredentialStoring {
    let url: URL
    init(_ dir: URL) { url = dir.appendingPathComponent("test-credential.json") }
    func load() throws -> DeviceCredential? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try JSONDecoder().decode(DeviceCredential.self, from: data)
    }
    func save(_ credential: DeviceCredential) throws { try JSONEncoder().encode(credential).write(to: url) }
    func delete() throws { try? FileManager.default.removeItem(at: url) }
}

func describe(_ error: Error) -> String {
    switch error {
    case DesktopError.link(let e): return "link \(e)"
    case DesktopError.bye(let r): return "bye \(r)"
    default: return "\(error)"
    }
}

let command = args[1]
let dir = URL(fileURLWithPath: command == "pair" ? args[3] : args[2])
let state = FileStateStore(directory: dir)
let credentials = FileCredentialStore(dir)
let client = DesktopClient(state: state)

do {
    switch command {
    case "pair":
        let attempt = try client.beginPairing(Ticket.parse(link: args[2]))
        print("code \(attempt.code)")
        let credential = try attempt.waitForConfirmation(timeout: 20)
        try credentials.save(credential)
        state.update { $0.resetNumbering() }
        print("paired")
    case "study":
        guard let credential = try credentials.load() else { print("not paired"); exit(1) }
        let session = try client.open(credential)
        defer { session.close() }
        print("tls \(session.tlsDescription)")
        switch session.study {
        case .idle: print("idle")
        case .studying: print("studying")
        case .onBreak: print("break")
        }
    case "bind":
        guard let credential = try credentials.load() else { print("not paired"); exit(1) }
        guard case .studying(let token) = try client.studyState(credential) else { print("not studying"); exit(1) }
        let now = Date()
        state.update {
            $0.monitor = MonitorBinding(desktopSession: token, started: now,
                                        ends: now.addingTimeInterval(Double(Int(args[3])!) * 60))
        }
        print("bound")
    case "threshold":
        let age = args.count > 4 ? Double(args[4])! : 0
        let reporter = ThresholdReporter(client: client, credentials: credentials, state: state)
        print("result \(reporter.handle(eventName: args[3], callbackAt: Date().addingTimeInterval(-age)))")
    case "status":
        guard let credential = try credentials.load() else { print("not paired"); exit(1) }
        try client.sendStatus(credential, active: args[3] == "active")
        print("status sent")
    case "unpair":
        guard let credential = try credentials.load() else { print("not paired"); exit(1) }
        try client.unpair(credential)
        try credentials.delete()
        print("unpaired")
    default:
        print("unknown command")
        exit(2)
    }
} catch {
    print("error \(describe(error))")
    exit(1)
}
