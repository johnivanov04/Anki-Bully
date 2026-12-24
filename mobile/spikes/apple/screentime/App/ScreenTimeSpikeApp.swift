// Phase 6B / 6B.1 spike: iOS Screen Time feasibility app (development only; never distributed).
//
// Tests Apple's public Screen Time APIs as an ordinary third-party app would use them:
//   * FamilyControls individual authorization (the user approves with Face ID / passcode);
//   * FamilyActivityPicker: the user picks apps; the app only gets opaque tokens;
//   * pairing with the desktop (ankibully://pair link), device key kept in the Keychain;
//   * a study session bound to the desktop's session: a DeviceActivity schedule with
//     cumulative-usage thresholds (10/30/60/120/180 s) whose callbacks the monitor
//     extension reports to the desktop over TLS-PSK; optionally shielding (strict mode);
//   * probes: event-count and schedule-length limits, re-arming, extension run time.
// Everything is written to the shared App Group log (timings and fixed words only).

import DeviceActivity
import FamilyControls
import ManagedSettings
import SwiftUI

@MainActor
final class Model: ObservableObject {
    @Published var selection = Spike.selection
    @Published var status = ""
    @Published var log = ""
    @Published var minutes = 30
    private let center = DeviceActivityCenter()

    init() { refresh() }

    func refresh() {
        let paired = Keychain.load().0 != nil
        status = "authorization: \(AuthorizationCenter.shared.authorizationStatus) · " +
            "paired: \(paired ? "yes" : "no") · session: \(Spike.session == nil ? "none" : "running")"
        let text = (try? String(contentsOf: Spike.logURL, encoding: .utf8)) ?? ""
        log = text.split(separator: "\n").suffix(40).joined(separator: "\n")
    }

    func authorize() async {
        do {
            try await AuthorizationCenter.shared.requestAuthorization(for: .individual)
            Spike.log("app", "authorized")
        } catch {
            Spike.log("app", "authorization failed: \(error)")
        }
        refresh()
    }

    func save() {
        Spike.defaults.set(try? JSONEncoder().encode(selection), forKey: "selection")
        Spike.log("app", "selection: \(selection.applicationTokens.count) apps, " +
                  "\(selection.categoryTokens.count) categories")
        refresh()
    }

    /// Pair with the desktop from an ankibully://pair link (the desktop confirms the code).
    func pair(uri: String) {
        status = "pairing…"
        DispatchQueue.global().async {
            do {
                let ticket = try Ticket.parse(uri)
                let link = Link(host: ticket.host, port: ticket.port, identity: ticket.offer,
                                psk: tlsPSK(ticket.secret), variant: .ecdhePskChacha)
                try link.open()
                try link.send(["t": "pair", "v": 1, "nonce": randomHex16()])
                let paired = try link.expect("paired", timeout: 70)
                link.close()
                guard let device = paired["device"] as? String, let text = paired["key"] as? String,
                      let key = unb64url(text), key.count == 32
                else { throw LinkError.malformed("paired") }
                let status = Keychain.save(StoredCredential(device: device, key: key,
                                                            host: ticket.host, port: ticket.port))
                Spike.defaults.removeObject(forKey: "epoch")  // a new pairing numbers afresh
                Spike.defaults.set(0, forKey: "seq")
                Spike.log("app", "paired: device key saved in the Keychain group (OSStatus \(status))")
            } catch {
                Spike.log("app", "pairing failed: \(error)")
            }
            DispatchQueue.main.async { self.refresh() }
        }
    }

    /// Accountability (and optionally strict) session, bound to the desktop's study session.
    func startWithDesktop(strict: Bool, rearmProbe: Bool = false) {
        let minutes = rearmProbe ? 15 : self.minutes
        let selection = self.selection
        DispatchQueue.global().async {
            do {
                guard let credential = Keychain.load().0 else { throw LinkError.badCode("not paired") }
                let (link, study) = try openDeviceLink(credential)
                defer { link.close() }
                guard study["state"] as? String == "studying", let session = study["session"] as? String
                else {
                    Spike.log("app", "the desktop isn't studying: no session started")
                    DispatchQueue.main.async { self.refresh() }
                    return
                }
                Spike.sessionEnds = Date().timeIntervalSince1970 + Double(minutes * 60)
                Spike.session = session
                _ = try sendAcked(link, ["t": "status", "monitoring": "active"])
                Spike.defaults.set(rearmProbe, forKey: "rearmProbe")
                Spike.defaults.set(0, forKey: "rearmCount")
                let seconds = rearmProbe ? [10, 20] : Spike.thresholds
                try DeviceActivityCenter().startMonitoring(
                    .study, during: Spike.schedule(minutes: minutes),
                    events: Spike.usageEvents(seconds, selection))
                if strict { Model.shield(selection) }
                Spike.log("app", "session with the desktop: \(minutes) min, thresholds \(seconds) s" +
                          (strict ? ", apps blocked" : "") + (rearmProbe ? ", re-arm probe" : ""))
            } catch {
                Spike.log("app", "starting with the desktop failed: \(error)")
            }
            DispatchQueue.main.async { self.refresh() }
        }
    }

    /// Strict focus without the desktop: block for a fixed time; the schedule's end unblocks.
    func localBlock(minutes: Int) {
        Spike.session = nil
        Spike.sessionEnds = Date().timeIntervalSince1970 + Double(minutes * 60)
        Spike.defaults.set(false, forKey: "rearmProbe")
        do {
            try center.startMonitoring(.study, during: Spike.schedule(minutes: minutes), events: [:])
            Model.shield(selection)
            Spike.log("app", "local block for \(minutes) min (no desktop)")
        } catch {
            Spike.log("app", "local block failed: \(error)")
        }
        refresh()
    }

    nonisolated static func shield(_ selection: FamilyActivitySelection) {
        Spike.shieldStore.shield.applications = selection.applicationTokens
        Spike.shieldStore.shield.applicationCategories = .specific(selection.categoryTokens)
    }

    func stop() {
        stopEverything("app", "stopped by the user")
        refresh()
    }

    /// How many events one activity accepts, and the shortest schedule (registration only).
    func probeLimits() {
        for count in [10, 50, 100, 250, 500, 1000] {
            let events = Spike.usageEvents(Array(1...count).map { $0 * 10 }, selection)
            do {
                try center.startMonitoring(.probe, during: Spike.schedule(minutes: 60), events: events)
                Spike.log("app", "probe: \(count) events accepted")
            } catch {
                Spike.log("app", "probe: \(count) events refused: \(error)")
            }
            center.stopMonitoring([.probe])
        }
        for minutes in [1, 5, 10, 14, 15] {
            do {
                try center.startMonitoring(.probe, during: Spike.schedule(minutes: minutes),
                                           events: Spike.usageEvents([10], selection))
                Spike.log("app", "probe: a \(minutes)-minute schedule accepted")
            } catch {
                Spike.log("app", "probe: a \(minutes)-minute schedule refused: \(error)")
            }
            center.stopMonitoring([.probe])
        }
        Spike.log("app", "probe: activities now monitored: \(center.activities.map(\.rawValue))")
        refresh()
    }

    func lingerNext() {
        Spike.defaults.set(true, forKey: "lingerProbe")
        Spike.log("app", "linger probe armed for the next callback")
        refresh()
    }

    func clearLog() {
        try? FileManager.default.removeItem(at: Spike.logURL)
        refresh()
    }
}

@main
struct ScreenTimeSpikeApp: App {
    @StateObject private var model = Model()
    @State private var picking = false

    var body: some Scene {
        WindowGroup {
            NavigationStack {
                List {
                    Section("Setup") {
                        Text(model.status).font(.footnote)
                        Button("1. Authorize (Face ID / passcode)") { Task { await model.authorize() } }
                        Button("2. Choose distracting apps") { picking = true }
                    }
                    Section("Study session") {
                        Stepper("Length: \(model.minutes) min", value: $model.minutes, in: 15...60, step: 5)
                        Button("A. Start with desktop (accountability)") { model.startWithDesktop(strict: false) }
                        Button("B. Start with desktop + BLOCK apps (strict)") { model.startWithDesktop(strict: true) }
                        Button("C. Local block, 15 min (no desktop)") { model.localBlock(minutes: 15) }
                        Button("STOP session and clear everything", role: .destructive) { model.stop() }
                    }
                    Section("Probes") {
                        Button("P1. Probe limits (events, schedule length)") { model.probeLimits() }
                        Button("P2. Re-arm probe session (10/20 s, 15 min)") {
                            model.startWithDesktop(strict: false, rearmProbe: true)
                        }
                        Button("P3. Linger probe on the next callback") { model.lingerNext() }
                    }
                    Section("Log") {
                        Button("Refresh log") { model.refresh() }
                        Button("Clear log") { model.clearLog() }
                        Text(model.log).font(.system(.caption2, design: .monospaced))
                    }
                }
                .familyActivityPicker(isPresented: $picking, selection: $model.selection)
                .onChange(of: model.selection) { model.save() }
                .onOpenURL { url in model.pair(uri: url.absoluteString) }
            }
        }
    }
}
