// Anki Bully companion: the rules for monitoring and blocking (pure; no Screen Time APIs).
//
// Accountability monitoring (Phase 7 contract, docs/MOBILE.md §15–16):
//   * the user starts it on the iPhone, for 15, 30, 60 or 120 minutes, while Anki is
//     reviewing; it is bound to that review session's token;
//   * iOS reports cumulative use of the chosen apps at 10, 30, 60, 120 and 180 s. Each
//     threshold is a point event ("the chosen apps reached N seconds this session"),
//     never a duration, a "stopped using it" signal or a response time;
//   * a threshold is reported at most once, only to the bound session, only while Anki
//     reviews; during a break, or when Anki can't be reached, it is dropped (never
//     queued or delivered later);
//   * if Anki has started another review session, or says the session is over, the
//     schedule stops: the counts belong to the old session;
//   * it always ends at its end time; the desktop can't extend it; Stop ends it at once.
// Strict blocking is separate and phone-only: started on the phone for a chosen time,
// lifted at its end or by Stop; the desktop can't start, extend or lift it.

import Foundation

public enum Schedule {
    /// Cumulative-use thresholds in seconds (experimental defaults, measured in 6B.1).
    public static let thresholds = [10, 30, 60, 120, 180]
    /// Session lengths offered (iOS refuses schedules shorter than 15 minutes).
    public static let durations = [15, 30, 60, 120]
    /// iOS delivers `intervalDidEnd` a few seconds late; an end this close to the planned
    /// time is the scheduled one. Earlier ends come from a replaced schedule or Stop.
    public static let endTolerance: TimeInterval = 30

    public static func eventName(_ seconds: Int) -> String { "used\(seconds)s" }

    public static func threshold(fromEventName name: String) -> Int? {
        guard name.hasPrefix("used"), name.hasSuffix("s"), let n = Int(name.dropFirst(4).dropLast()),
            thresholds.contains(n)
        else { return nil }
        return n
    }

    /// Whether an interval end at `now` is the planned end of a schedule ending at `ends`.
    public static func isScheduledEnd(ends: Date, now: Date) -> Bool {
        now.timeIntervalSince(ends) >= -endTolerance
    }
}

public enum ThresholdResult: Equatable {
    case delivered(seq: Int)
    case ignored(Ignored)
    case dropped(ReportOutcome)
    /// Anki moved on (another review session, or the session ended): stop the schedule.
    case stopMonitoring(MonitorEnd)

    public enum Ignored: Equatable {
        case noSchedule  // nothing running (stopped, or a local block only)
        case sessionOver  // past the schedule's end
        case alreadyReported
        case notPaired
        case unknownThreshold
    }
}

/// What the monitor extension does when iOS reports a threshold.
public struct ThresholdReporter {
    let client: DesktopClient
    let credentials: CredentialStoring
    let state: StateStoring
    let now: () -> Date

    public init(client: DesktopClient, credentials: CredentialStoring, state: StateStoring,
                now: @escaping () -> Date = Date.init) {
        self.client = client
        self.credentials = credentials
        self.state = state
        self.now = now
    }

    public func handle(eventName: String, callbackAt: Date) -> ThresholdResult {
        guard let threshold = Schedule.threshold(fromEventName: eventName) else {
            return .ignored(.unknownThreshold)
        }
        let snapshot = state.read()
        guard let binding = snapshot.monitor else { return .ignored(.noSchedule) }
        guard now() <= binding.ends.addingTimeInterval(Schedule.endTolerance) else {
            return .ignored(.sessionOver)
        }
        guard !binding.reported.contains(threshold) else { return .ignored(.alreadyReported) }
        guard let credential = (try? credentials.load()) ?? nil else { return .ignored(.notPaired) }

        let result = deliver(threshold, binding: binding, credential: credential, callbackAt: callbackAt)
        state.update { s in
            switch result {
            case .delivered:
                if s.monitor?.id == binding.id { s.monitor?.reported.append(threshold) }
                s.lastReport = ReportNote(at: now(), threshold: threshold, outcome: .delivered)
            case .dropped(let outcome):
                s.lastReport = ReportNote(at: now(), threshold: threshold, outcome: outcome)
            case .stopMonitoring(let reason):
                if s.monitor?.id == binding.id {
                    s.monitor = nil
                    s.lastMonitorEnd = EndNote(at: now(), reason: reason)
                }
            case .ignored:
                break
            }
        }
        return result
    }

    private func deliver(_ threshold: Int, binding: MonitorBinding, credential: DeviceCredential,
                         callbackAt: Date) -> ThresholdResult {
        let session: DesktopSession
        do {
            session = try client.open(credential)
        } catch let error as DesktopError {
            return .dropped(Self.outcome(error))
        } catch {
            return .dropped(.failed)
        }
        defer { session.close() }
        switch session.study {
        case .studying(let token) where token == binding.desktopSession:
            let age = max(0, Int(now().timeIntervalSince(callbackAt) * 1000))
            do {
                let seq = try session.sendAcked("usage", [
                    "age_ms": min(age, Wire.maxAgeMs), "session": token, "used_s": threshold,
                ])
                return .delivered(seq: seq)
            } catch let error as DesktopError {
                return .dropped(Self.outcome(error))
            } catch {
                return .dropped(.failed)
            }
        case .onBreak(let token) where token == binding.desktopSession:
            return .dropped(.desktopOnBreak)
        case .idle:
            return .stopMonitoring(.desktopSessionOver)
        default:
            return .stopMonitoring(.newDesktopSession)
        }
    }

    static func outcome(_ error: DesktopError) -> ReportOutcome {
        switch error {
        case .link(.refused): return .desktopNotReviewing
        case .link(.localNetworkUnavailable): return .localNetworkUnavailable
        case .link(.notAccepted), .bye("unpaired"): return .notAccepted
        case .link(.unreachable), .link(.timeout): return .desktopUnreachable
        default: return .failed
        }
    }
}

/// What the app must undo so nothing outlives its schedule (run at launch, on returning
/// to the foreground, and after Screen Time access changes).
public struct Reconciliation: Equatable {
    public var clearMonitor = false
    public var stopMonitorActivity = false
    public var clearBlock = false
    public var liftShields = false
    public var monitorEnd: MonitorEnd?

    public var nothing: Bool { self == Reconciliation() }

    /// - Parameters:
    ///   - monitorScheduled / blockScheduled: whether iOS still lists the activity.
    ///   - shieldsUp: whether Anki Bully's own shield store holds settings.
    ///   - authorized: Screen Time access is approved.
    public static func plan(state: SharedState, monitorScheduled: Bool, blockScheduled: Bool,
                            shieldsUp: Bool, authorized: Bool, paired: Bool, now: Date) -> Reconciliation {
        var r = Reconciliation()
        if let monitor = state.monitor {
            if !authorized {
                r.clearMonitor = true
                r.stopMonitorActivity = monitorScheduled
                r.monitorEnd = .screenTimeOff
            } else if !paired {
                r.clearMonitor = true
                r.stopMonitorActivity = monitorScheduled
                r.monitorEnd = .unpaired
            } else if now >= monitor.ends || !monitorScheduled {
                r.clearMonitor = true
                r.stopMonitorActivity = monitorScheduled
                r.monitorEnd = .scheduledEnd
            }
        } else if monitorScheduled {
            r.stopMonitorActivity = true  // a schedule with no record behind it: never leave it running
        }
        if let block = state.block {
            if !authorized || now >= block.ends || !blockScheduled {
                r.clearBlock = true
                r.liftShields = shieldsUp
            }
        } else if shieldsUp {
            r.liftShields = true  // shields with no block behind them: lift them (only ours)
        }
        return r
    }
}
