// Phase 6B spike: iOS connectivity app (development only; never distributed).
//
// Launched by `devicectl device process launch ... <bundle id> <pairing URI> [variant]`.
// Runs the same InteropScript as the macOS CLI and writes every line to the
// console and to Documents/interop.log (copy it off with devicectl).
//
// iOS asks for local-network permission the first time the app connects to a
// LAN address; nothing connects until the user taps Allow. The app first waits
// (up to 3 minutes) for a plain TCP connection to succeed, and logs the wait.

import Network
import SwiftUI

final class Runner: ObservableObject {
    @Published var lines: [String] = []
    private let file: URL = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("interop.log")
    private let started = Date()

    func log(_ text: String) {
        let line = String(format: "%7.3fs ", Date().timeIntervalSince(started)) + text
        NSLog("ANKIBULLY %@", line)
        if let data = (line + "\n").data(using: .utf8) {
            if let handle = try? FileHandle(forWritingTo: file) {
                handle.seekToEndOfFile()
                handle.write(data)
                try? handle.close()
            } else {
                try? data.write(to: file)
            }
        }
        DispatchQueue.main.async { self.lines.append(line) }
    }

    func start() {
        try? FileManager.default.removeItem(at: file)
        let args = ProcessInfo.processInfo.arguments.dropFirst().filter { $0.hasPrefix("ankibully:") || TlsVariant(rawValue: $0) != nil }
        guard let uri = args.first(where: { $0.hasPrefix("ankibully:") }) else {
            log("no pairing URI in the launch arguments")
            return
        }
        let variant = args.compactMap { TlsVariant(rawValue: $0) }.first ?? .ecdhePskChacha
        DispatchQueue.global().async {
            guard let ticket = try? Ticket.parse(uri) else {
                self.log("invalid pairing URI")
                return
            }
            self.waitForLocalNetwork(ticket)
            let ok = InteropScript(uri: uri, variant: variant, log: self.log).run()
            self.log(ok ? "DONE all checks passed" : "DONE with failures")
        }
    }

    private func waitForLocalNetwork(_ ticket: Ticket) {
        let done = DispatchSemaphore(value: 0)
        let probe = NWConnection(host: NWEndpoint.Host(ticket.host),
                                 port: NWEndpoint.Port(rawValue: ticket.port)!, using: .tcp)
        var reported = false
        probe.stateUpdateHandler = { state in
            switch state {
            case .waiting(let error):
                if !reported {
                    reported = true
                    self.log("local network: waiting (\(error)) - tap Allow if iOS asks")
                }
            case .ready:
                self.log("local network: reachable")
                done.signal()
            case .failed(let error):
                self.log("local network: failed (\(error))")
                done.signal()
            default:
                break
            }
        }
        let asked = Date()
        probe.start(queue: .global())
        if done.wait(timeout: .now() + 180) == .timedOut {
            log("local network: still not allowed after 180 s")
        } else {
            log(String(format: "local network: ready after %.1f s", Date().timeIntervalSince(asked)))
        }
        probe.cancel()
    }
}

@main
struct LinkSpikeApp: App {
    @StateObject private var runner = Runner()

    var body: some Scene {
        WindowGroup {
            ScrollView {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Anki Bully link spike (development)").font(.headline)
                    ForEach(Array(runner.lines.enumerated()), id: \.offset) { _, line in
                        Text(line).font(.system(.caption, design: .monospaced))
                    }
                }.padding()
            }
            .onAppear { runner.start() }
        }
    }
}
