// Anki Bully companion: Apple's Screen Time frameworks behind small protocols.
//
// FamilyControls (individual authorization, the app picker), DeviceActivity (bounded
// schedules with cumulative-usage threshold events) and ManagedSettings (shields).
// The protocols exist so the start, stop and clean-up rules can be tested with fakes;
// the real implementations are thin.
//
// Only Anki Bully's own named ManagedSettingsStore is ever written or cleared, so no
// restriction set by Screen Time itself, a parent or another app is touched.

import DeviceActivity
import FamilyControls
import Foundation
import ManagedSettings

extension DeviceActivityName {
    static let monitor = Self("ankibully.monitor")
    static let block = Self("ankibully.block")
}

public enum Activity: String, CaseIterable {
    case monitor = "ankibully.monitor"
    case block = "ankibully.block"
}

public enum AuthStatus: Equatable {
    case notDetermined, denied, approved
}

/// Why Screen Time access couldn't be granted (from FamilyControlsError), for the user.
public enum AuthFailure: Equatable {
    case restricted  // Screen Time is managed or restricted on this device
    case unavailable  // not supported here (e.g. the Simulator), or this build lacks the entitlement
    case noPasscode  // individual authorization needs a device passcode
    case conflict  // another app already manages Screen Time for this user
    case network
    case cancelled
    case other
}

public protocol Authorizing: AnyObject {
    var status: AuthStatus { get }
    func request() async -> AuthFailure?
}

public final class ScreenTimeAuthorization: Authorizing {
    public init() {}

    public var status: AuthStatus {
        switch AuthorizationCenter.shared.authorizationStatus {
        case .approved: return .approved
        case .denied: return .denied
        default: return .notDetermined
        }
    }

    public func request() async -> AuthFailure? {
        do {
            try await AuthorizationCenter.shared.requestAuthorization(for: .individual)
            return nil
        } catch let error as FamilyControlsError {
            switch error {
            case .restricted: return .restricted
            case .unavailable, .invalidAccountType, .invalidArgument: return .unavailable
            case .authenticationMethodUnavailable: return .noPasscode
            case .authorizationConflict: return .conflict
            case .networkError: return .network
            case .authorizationCanceled: return .cancelled
            default: return .other
            }
        } catch {
            return .other
        }
    }
}

public protocol ActivityScheduling: AnyObject {
    /// Activities iOS currently monitors for this app.
    var scheduled: Set<Activity> { get }
    func startMonitor(from start: Date, minutes: Int, thresholds: [Int], selection: FamilyActivitySelection) throws
    func startBlock(from start: Date, minutes: Int) throws
    func stop(_ activities: Set<Activity>)
}

public final class DeviceActivityScheduler: ActivityScheduling {
    private let center = DeviceActivityCenter()
    public init() {}

    public var scheduled: Set<Activity> {
        Set(center.activities.compactMap { Activity(rawValue: $0.rawValue) })
    }

    public func startMonitor(from start: Date, minutes: Int, thresholds: [Int],
                             selection: FamilyActivitySelection) throws {
        var events: [DeviceActivityEvent.Name: DeviceActivityEvent] = [:]
        for seconds in thresholds {
            events[.init(Schedule.eventName(seconds))] = Self.event(seconds, selection)
        }
        try center.startMonitoring(.monitor, during: Self.schedule(start, minutes), events: events)
    }

    public func startBlock(from start: Date, minutes: Int) throws {
        guard Features.strictFocus else { throw BlockingUnavailable() }
        // No events: the schedule exists so that its end lifts the block, even if this
        // app never runs again (measured in 6B.1, including across a phone restart).
        try center.startMonitoring(.block, during: Self.schedule(start, minutes), events: [:])
    }

    public func stop(_ activities: Set<Activity>) {
        center.stopMonitoring(activities.map { DeviceActivityName($0.rawValue) })
    }

    static func event(_ seconds: Int, _ selection: FamilyActivitySelection) -> DeviceActivityEvent {
        // iOS 17.4+ (the deployment target): use before the schedule started never counts.
        DeviceActivityEvent(
            applications: selection.applicationTokens, categories: selection.categoryTokens,
            webDomains: selection.webDomainTokens, threshold: DateComponents(second: seconds),
            includesPastActivity: false)
    }

    /// A one-off interval from now; iOS refuses intervals shorter than 15 minutes.
    static func schedule(_ start: Date, _ minutes: Int) -> DeviceActivitySchedule {
        let calendar = Calendar.current
        let parts: Set<Calendar.Component> = [.hour, .minute, .second]
        return DeviceActivitySchedule(
            intervalStart: calendar.dateComponents(parts, from: start),
            intervalEnd: calendar.dateComponents(parts, from: start.addingTimeInterval(Double(minutes) * 60)),
            repeats: false)
    }
}

public protocol Shielding: AnyObject {
    var isUp: Bool { get }
    func raise(_ selection: FamilyActivitySelection)
    func lift()
}

/// Anki Bully's own named store: lifting it never touches anyone else's restrictions.
public final class ManagedShields: Shielding {
    private let store = ManagedSettingsStore(named: .init("ankibully.block"))
    public init() {}

    public var isUp: Bool {
        !(store.shield.applications ?? []).isEmpty || store.shield.applicationCategories != nil
            || !(store.shield.webDomains ?? []).isEmpty || store.shield.webDomainCategories != nil
    }

    public func raise(_ selection: FamilyActivitySelection) {
        // A second guard below the controller: a build without strict focus never writes
        // shields, whatever calls this. Lifting them (`lift`) is always allowed.
        guard Features.strictFocus else { return }
        store.shield.applications = selection.applicationTokens.isEmpty ? nil : selection.applicationTokens
        store.shield.applicationCategories =
            selection.categoryTokens.isEmpty ? nil : .specific(selection.categoryTokens)
        store.shield.webDomains = selection.webDomainTokens.isEmpty ? nil : selection.webDomainTokens
        store.shield.webDomainCategories =
            selection.categoryTokens.isEmpty ? nil : .specific(selection.categoryTokens)
    }

    public func lift() {
        store.clearAllSettings()
    }
}

/// Thrown when a build without strict focus is asked to schedule a block.
public struct BlockingUnavailable: Error {}

extension FamilyActivitySelection {
    public var isEmptySelection: Bool {
        applicationTokens.isEmpty && categoryTokens.isEmpty && webDomainTokens.isEmpty
    }
}
