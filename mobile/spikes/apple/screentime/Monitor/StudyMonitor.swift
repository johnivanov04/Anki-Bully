// Phase 6B.1 spike: the DeviceActivityMonitor extension.
//
// iOS launches it briefly for each callback. On a cumulative-usage threshold it reports
// to the desktop over the full TLS-PSK protocol (Shared/Companion.swift). At the
// schedule's planned end it clears the shields itself, so a block can't outlive the
// session even if the app never runs again (measured: 3 s late, app closed, after a
// phone restart). Ends caused by the app (a new schedule, Stop) are left to the app;
// revocation lifts shields without help (iOS does it).
// Probes (set by the app): re-arming thresholds from here, and how long the extension may
// keep running after a callback.

import DeviceActivity
import FamilyControls
import Foundation

final class StudyMonitor: DeviceActivityMonitor {
    override func intervalDidStart(for activity: DeviceActivityName) {
        Spike.log("extension", "intervalDidStart \(activity.rawValue) (memory \(Spike.footprintMB()))")
    }

    override func intervalDidEnd(for activity: DeviceActivityName) {
        // Measured: authorizationStatus reads "notDetermined" in here even while the app is
        // authorized, so it can't tell revocation from an ordinary end; it's logged only.
        let authorization = AuthorizationCenter.shared.authorizationStatus
        let early = Spike.sessionEnds - Date().timeIntervalSince1970
        Spike.log("extension", "intervalDidEnd \(activity.rawValue), authorization reads " +
                  "\(authorization), " + String(format: "%.0f s before the scheduled end", early))
        guard activity == .study else { return }
        // iOS also ends the old interval when the app starts a new schedule, or stops
        // monitoring; the app cleans up those itself. Only the scheduled end acts here.
        guard early <= 30 else {
            Spike.log("extension", "not the scheduled end: shields and session left alone")
            return
        }
        Spike.shieldStore.clearAllSettings()
        Spike.session = nil
        Spike.sessionEnds = 0
        Spike.log("extension", "shields cleared at the scheduled end of the session")
    }

    override func eventDidReachThreshold(_ event: DeviceActivityEvent.Name,
                                         activity: DeviceActivityName) {
        let started = Date()
        let name = event.rawValue
        Spike.log("extension", "eventDidReachThreshold \(name) (memory \(Spike.footprintMB()))")
        guard name.hasPrefix("used"), name.hasSuffix("s"),
              let seconds = Int(name.dropFirst(4).dropLast())
        else { return }
        if activity == .study, Spike.defaults.bool(forKey: "rearmProbe") { rearm(name) }
        reportToDesktop("extension", started: started, ["t": "usage", "used_s": seconds])
        Spike.log("extension", "done after " +
                  String(format: "%.0f ms", Date().timeIntervalSince(started) * 1000) +
                  " (memory \(Spike.footprintMB()))")
        if Spike.defaults.bool(forKey: "lingerProbe") { linger() }
    }

    override func eventWillReachThresholdWarning(_ event: DeviceActivityEvent.Name,
                                                 activity: DeviceActivityName) {
        Spike.log("extension", "eventWillReachThresholdWarning \(event.rawValue)")
    }

    /// Probe: after the last threshold, start the interval again so the thresholds re-arm.
    private func rearm(_ name: String) {
        let count = Spike.defaults.integer(forKey: "rearmCount")
        guard name == "used20s", count < 3 else { return }
        Spike.defaults.set(count + 1, forKey: "rearmCount")
        do {
            try DeviceActivityCenter().startMonitoring(
                .study, during: Spike.schedule(minutes: 15),
                events: Spike.usageEvents([10, 20], Spike.selection))
            Spike.log("extension", "re-armed from the extension (\(count + 1) of 3)")
        } catch {
            Spike.log("extension", "re-arming failed: \(error)")
        }
    }

    /// Probe: keep running and log every second until iOS stops the extension.
    private func linger() {
        Spike.defaults.set(false, forKey: "lingerProbe")
        for second in 1...120 {
            Thread.sleep(forTimeInterval: 1)
            Spike.log("extension", "still running \(second) s after the callback")
        }
    }
}
