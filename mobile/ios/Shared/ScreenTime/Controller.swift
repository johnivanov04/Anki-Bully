// Anki Bully companion: starting, stopping and cleaning up (app and extension).
//
// Order matters, so nothing is claimed or left behind:
//   * monitoring: ask the desktop for its review session first; record the binding (with
//     its end) before scheduling, so the late "interval ended" of a replaced schedule is
//     recognised; if scheduling fails, the record is removed and nothing is claimed;
//   * blocking: schedule first, raise shields only once the schedule (whose end lifts
//     them) exists; Stop lifts shields first, then ends the schedule;
//   * reconcile at launch and on return: anything past its end, without a schedule, or
//     without Screen Time access is cleared; shields with no block behind them are lifted.

import FamilyControls
import Foundation

public enum StartError: Error, Equatable {
    case notPaired
    case notAuthorized
    case noSelection
    case notReviewing  // Anki answered but isn't in a review session
    case onBreak
    case desktop(DesktopError)
    case scheduling  // iOS refused the schedule
    case blockingUnavailable  // strict focus isn't in this build (Features.strictFocus)
}

public final class CompanionController {
    let credentials: CredentialStoring
    let state: StateStoring
    let client: DesktopClient
    let scheduler: ActivityScheduling
    let shields: Shielding
    let now: () -> Date
    /// Whether this controller may start a block (`Features.strictFocus` in the app; tests
    /// set it). Stopping and clearing blocks never depends on it.
    let allowsBlocking: Bool
    /// Whether a selection names nothing (a seam for tests: real selections hold opaque
    /// tokens that only the system picker can create).
    var isEmpty: (FamilyActivitySelection) -> Bool = { $0.isEmptySelection }

    public init(credentials: CredentialStoring, state: StateStoring, client: DesktopClient,
                scheduler: ActivityScheduling, shields: Shielding, allowsBlocking: Bool = Features.strictFocus,
                now: @escaping () -> Date = Date.init) {
        self.credentials = credentials
        self.state = state
        self.client = client
        self.scheduler = scheduler
        self.shields = shields
        self.allowsBlocking = allowsBlocking
        self.now = now
    }

    var credential: DeviceCredential? { (try? credentials.load()) ?? nil }

    // MARK: Accountability monitoring

    /// Starts a schedule bound to Anki's current review session. Talks to the desktop:
    /// call off the main thread.
    @discardableResult
    public func startMonitoring(minutes: Int, selection: FamilyActivitySelection, authorized: Bool) throws
        -> MonitorBinding
    {
        guard Schedule.durations.contains(minutes) else { throw StartError.scheduling }
        guard authorized else { throw StartError.notAuthorized }
        guard !isEmpty(selection) else { throw StartError.noSelection }
        guard let credential else { throw StartError.notPaired }
        let study: StudyState
        do {
            study = try client.studyState(credential)
        } catch let error as DesktopError {
            throw StartError.desktop(error)
        }
        let token: String
        switch study {
        case .studying(let session): token = session
        case .onBreak: throw StartError.onBreak
        case .idle: throw StartError.notReviewing
        }
        let start = now()
        let binding = MonitorBinding(desktopSession: token, started: start,
                                     ends: start.addingTimeInterval(Double(minutes) * 60))
        state.update { $0.monitor = binding }
        do {
            try scheduler.startMonitor(from: start, minutes: minutes, thresholds: Schedule.thresholds,
                                       selection: selection)
        } catch {
            state.update { if $0.monitor?.id == binding.id { $0.monitor = nil } }
            Log.event(.monitoringStartFailed)
            throw StartError.scheduling
        }
        Log.event(.monitoringStarted, minutes)
        // Best effort: lets the desktop show that an iPhone schedule runs ("unconfirmed").
        if (try? client.sendStatus(credential, active: true)) != nil {
            Log.event(.statusDelivered)
        } else {
            Log.event(.statusNotDelivered)
        }
        return binding
    }

    /// Ends monitoring at once. The desktop is told if it can be reached (best effort,
    /// network: call off the main thread); the schedule stops either way.
    @discardableResult
    public func stopMonitoring(reason: MonitorEnd = .stoppedByUser, tellDesktop: Bool = true) -> Bool {
        scheduler.stop([.monitor])
        let had = state.update { s -> Bool in
            let had = s.monitor != nil
            s.monitor = nil
            if had { s.lastMonitorEnd = EndNote(at: now(), reason: reason) }
            return had
        }
        Log.event(.monitoringStopped)
        guard had, tellDesktop, let credential else { return false }
        let why = reason == .screenTimeOff ? "permission_revoked" : "paused_by_user"
        return (try? client.sendStatus(credential, active: false, reason: why)) != nil
    }

    // MARK: Strict blocking (phone-only)

    @discardableResult
    public func startBlock(minutes: Int, selection: FamilyActivitySelection, authorized: Bool) throws -> BlockState {
        guard allowsBlocking else {
            Log.event(.blockStartFailed)
            throw StartError.blockingUnavailable
        }
        guard Schedule.durations.contains(minutes) else { throw StartError.scheduling }
        guard authorized else { throw StartError.notAuthorized }
        guard !isEmpty(selection) else { throw StartError.noSelection }
        let start = now()
        let block = BlockState(started: start, ends: start.addingTimeInterval(Double(minutes) * 60))
        state.update { $0.block = block }
        do {
            try scheduler.startBlock(from: start, minutes: minutes)
        } catch {
            state.update { if $0.block?.id == block.id { $0.block = nil } }
            Log.event(.blockStartFailed)
            throw StartError.scheduling
        }
        shields.raise(selection)
        Log.event(.blockStarted, minutes)
        return block
    }

    public func stopBlock() {
        shields.lift()
        scheduler.stop([.block])
        state.update { $0.block = nil }
        Log.event(.blockStopped)
    }

    // MARK: Pairing

    /// Forget the desktop. Tells it (best effort, network) so it deletes its key too;
    /// monitoring stops because there is nowhere to report. A block is phone-only and stays.
    /// Returns whether the desktop heard it.
    @discardableResult
    public func unpair() -> Bool {
        let told: Bool
        if let credential {
            told = (try? client.unpair(credential)) != nil
        } else {
            told = false
        }
        stopMonitoring(reason: .unpaired, tellDesktop: false)
        try? credentials.delete()
        state.update { $0.resetNumbering() }
        Log.event(told ? .unpaired : .unpairNotDelivered)
        return told
    }

    /// After a new pairing: number messages afresh; an old schedule belongs to another desktop.
    public func didPair(_ credential: DeviceCredential) throws {
        stopMonitoring(reason: .unpaired, tellDesktop: false)
        try credentials.save(credential)
        state.update { $0.resetNumbering() }
        Log.event(.paired)
    }

    // MARK: Clean-up

    @discardableResult
    public func reconcile(authorized: Bool) -> Reconciliation {
        let plan = Reconciliation.plan(
            state: state.read(), monitorScheduled: scheduler.scheduled.contains(.monitor),
            blockScheduled: scheduler.scheduled.contains(.block), shieldsUp: shields.isUp,
            authorized: authorized, paired: credential != nil, now: now())
        if plan.liftShields { shields.lift() }
        var stop: Set<Activity> = []
        if plan.stopMonitorActivity { stop.insert(.monitor) }
        if plan.clearBlock, scheduler.scheduled.contains(.block) { stop.insert(.block) }
        if !stop.isEmpty { scheduler.stop(stop) }
        state.update { s in
            if plan.clearMonitor, s.monitor != nil {
                s.monitor = nil
                if let end = plan.monitorEnd { s.lastMonitorEnd = EndNote(at: now(), reason: end) }
            }
            if plan.clearBlock { s.block = nil }
        }
        if !plan.nothing { Log.event(.reconciled) }
        if plan.liftShields, state.read().block == nil { Log.event(.shieldsLiftedOrphaned) }
        return plan
    }
}

/// What the DeviceActivityMonitor extension does with each callback.
public final class MonitorHandler {
    let reporter: ThresholdReporter
    let state: StateStoring
    let scheduler: ActivityScheduling
    let shields: Shielding
    let now: () -> Date

    public init(reporter: ThresholdReporter, state: StateStoring, scheduler: ActivityScheduling,
                shields: Shielding, now: @escaping () -> Date = Date.init) {
        self.reporter = reporter
        self.state = state
        self.scheduler = scheduler
        self.shields = shields
        self.now = now
    }

    @discardableResult
    public func thresholdReached(eventName: String, activity: Activity?) -> ThresholdResult {
        guard activity == .monitor else { return .ignored(.noSchedule) }
        let callbackAt = now()
        Log.event(.thresholdReached, Schedule.threshold(fromEventName: eventName))
        let result = reporter.handle(eventName: eventName, callbackAt: callbackAt)
        switch result {
        case .delivered: Log.event(.thresholdDelivered)
        case .dropped: Log.event(.thresholdDropped)
        case .ignored: Log.event(.thresholdIgnored)
        case .stopMonitoring:
            // Anki moved on: this schedule's counts belong to the old review session. If the
            // user started a new schedule meanwhile (same activity name), leave that one alone.
            if state.read().monitor == nil {
                scheduler.stop([.monitor])
                Log.event(.monitoringEnded)
            }
        }
        return result
    }

    /// iOS also ends an interval when the app replaces or stops a schedule; only the
    /// planned end (within the tolerance) acts here. Those other ends are the app's.
    public func intervalDidEnd(_ activity: Activity?) {
        let at = now()
        switch activity {
        case .monitor:
            state.update { s in
                if let monitor = s.monitor, Schedule.isScheduledEnd(ends: monitor.ends, now: at) {
                    s.monitor = nil
                    s.lastMonitorEnd = EndNote(at: at, reason: .scheduledEnd)
                }
            }
        case .block:
            let lift = state.update { s -> Bool in
                if let block = s.block {
                    guard Schedule.isScheduledEnd(ends: block.ends, now: at) else { return false }
                    s.block = nil
                    return true
                }
                return true  // no block recorded: any shields of ours are left over
            }
            if lift, shields.isUp {
                shields.lift()
                Log.event(.blockEnded)
            }
        case nil:
            break
        }
    }
}
