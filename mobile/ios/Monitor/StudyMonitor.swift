// Anki Bully companion: the DeviceActivityMonitor extension.
//
// iOS launches it briefly for each callback (measured: a few MB, and well over the
// < 1 s a report needs). All decisions are in MonitorHandler / ThresholdReporter
// (Shared/), which are unit-tested; this class only forwards.
//
//   * a threshold of the accountability schedule: report it to Anki over the paired
//     TLS link if Anki is reviewing the bound session; otherwise drop it (never queue);
//     stop the schedule if Anki has moved on to another session;
//   * the planned end of a block: lift Anki Bully's shields, even if the app never runs
//     again (measured across a phone restart).

import DeviceActivity
import Foundation

final class StudyMonitor: DeviceActivityMonitor {
    private lazy var handler: MonitorHandler? = {
        guard let state = FileStateStore.appGroup() else { return nil }
        let credentials = KeychainCredentialStore.fromBundle()
        let client = DesktopClient(state: state)
        return MonitorHandler(
            reporter: ThresholdReporter(client: client, credentials: credentials, state: state),
            state: state, scheduler: DeviceActivityScheduler(), shields: ManagedShields())
    }()

    override func eventDidReachThreshold(_ event: DeviceActivityEvent.Name, activity: DeviceActivityName) {
        handler?.thresholdReached(eventName: event.rawValue, activity: Activity(rawValue: activity.rawValue))
    }

    override func intervalDidEnd(for activity: DeviceActivityName) {
        if let handler {
            handler.intervalDidEnd(Activity(rawValue: activity.rawValue))
        } else if activity == .block {
            ManagedShields().lift()  // no shared state at all: never leave a block behind
        }
    }
}
