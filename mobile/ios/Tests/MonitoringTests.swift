// Monitoring, blocking and clean-up rules, with fakes for Screen Time and the desktop.
// These check the app's logic only; real DeviceActivity callbacks and shields need a
// physical iPhone (Phase 7.1 checklist).

import FamilyControls
import XCTest
@testable import AnkiBully

private let token = String(repeating: "ab", count: 16)
private let otherToken = String(repeating: "cd", count: 16)

/// A movable clock.
private final class Clock {
    var now = Date(timeIntervalSince1970: 1_800_000_000)
    func advance(_ seconds: TimeInterval) { now = now.addingTimeInterval(seconds) }
}

private struct Rig {
    let clock = Clock()
    let desktop = LoopbackDesktop()
    let credentials: MemoryCredentialStore
    let state = MemoryStateStore()
    let scheduler = FakeScheduler()
    let shields = FakeShields()
    let controller: CompanionController
    let handler: MonitorHandler

    init(paired: Bool = true, allowsBlocking: Bool = true) {
        credentials = MemoryCredentialStore(
            paired ? try! DeviceCredential(device: desktop.device, key: Data(repeating: 7, count: 32),
                                           host: "192.0.2.10", port: 47800) : nil)
        let client = DesktopClient(connector: desktop, state: state)
        let clock = self.clock
        controller = CompanionController(credentials: credentials, state: state, client: client,
                                         scheduler: scheduler, shields: shields, allowsBlocking: allowsBlocking,
                                         now: { clock.now })
        controller.isEmpty = { _ in false }  // stands in for a picker selection
        let reporter = ThresholdReporter(client: client, credentials: credentials, state: state, now: { clock.now })
        handler = MonitorHandler(reporter: reporter, state: state, scheduler: scheduler, shields: shields,
                                 now: { clock.now })
    }

    var selection: FamilyActivitySelection { FamilyActivitySelection() }

    @discardableResult
    func startMonitoring(minutes: Int = 30) throws -> MonitorBinding {
        try controller.startMonitoring(minutes: minutes, selection: selection, authorized: true)
    }

    func threshold(_ seconds: Int) -> ThresholdResult {
        handler.thresholdReached(eventName: Schedule.eventName(seconds), activity: .monitor)
    }

    var usage: [Int] { desktop.messages("usage").compactMap { $0.int("used_s") } }
}

final class ScheduleTests: XCTestCase {
    func testTheApprovedThresholdsAndDurations() {
        XCTAssertEqual(Schedule.thresholds, [10, 30, 60, 120, 180])
        XCTAssertEqual(Schedule.durations, [15, 30, 60, 120])
        for t in Schedule.thresholds { XCTAssertEqual(Schedule.threshold(fromEventName: Schedule.eventName(t)), t) }
        for bad in ["used15s", "used10", "10s", "usedXs", "used-10s", ""] {
            XCTAssertNil(Schedule.threshold(fromEventName: bad), bad)
        }
    }

    func testOnlyThePlannedEndCounts() {
        let ends = Date(timeIntervalSince1970: 1000)
        XCTAssertTrue(Schedule.isScheduledEnd(ends: ends, now: ends.addingTimeInterval(3)))  // iOS is a little late
        XCTAssertTrue(Schedule.isScheduledEnd(ends: ends, now: ends.addingTimeInterval(-29)))
        XCTAssertFalse(Schedule.isScheduledEnd(ends: ends, now: ends.addingTimeInterval(-31)))  // replaced or stopped
    }
}

final class StartMonitoringTests: XCTestCase {
    func testStartBindsToTheReviewSessionAndSchedulesTheThresholds() throws {
        let rig = Rig()
        let binding = try rig.startMonitoring(minutes: 60)
        XCTAssertEqual(binding.desktopSession, token)
        XCTAssertEqual(binding.ends.timeIntervalSince(binding.started), 3600)
        XCTAssertEqual(rig.state.read().monitor, binding)
        XCTAssertEqual(rig.scheduler.started.first?.1, 60)
        XCTAssertEqual(rig.scheduler.started.first?.2, [10, 30, 60, 120, 180])
        XCTAssertEqual(rig.desktop.messages("status").first?.string("monitoring"), "active")
    }

    func testNothingStartsWithoutItsPrerequisites() throws {
        let rig = Rig()
        XCTAssertThrowsError(try rig.controller.startMonitoring(minutes: 30, selection: rig.selection, authorized: false)) {
            XCTAssertEqual($0 as? StartError, .notAuthorized)
        }
        XCTAssertThrowsError(try rig.startMonitoring(minutes: 45)) { XCTAssertEqual($0 as? StartError, .scheduling) }
        rig.controller.isEmpty = { _ in true }
        XCTAssertThrowsError(try rig.startMonitoring()) { XCTAssertEqual($0 as? StartError, .noSelection) }
        XCTAssertThrowsError(try Rig(paired: false).startMonitoring()) { XCTAssertEqual($0 as? StartError, .notPaired) }
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertTrue(rig.scheduler.started.isEmpty)
    }

    func testAnkiMustBeReviewing() {
        let rig = Rig()
        rig.desktop.study = .idle
        XCTAssertThrowsError(try rig.startMonitoring()) { XCTAssertEqual($0 as? StartError, .notReviewing) }
        rig.desktop.study = .onBreak(session: token)
        XCTAssertThrowsError(try rig.startMonitoring()) { XCTAssertEqual($0 as? StartError, .onBreak) }
        rig.desktop.mode = .fail(.refused)
        XCTAssertThrowsError(try rig.startMonitoring()) { XCTAssertEqual($0 as? StartError, .desktop(.link(.refused))) }
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertTrue(rig.scheduler.started.isEmpty)
    }

    func testAFailedScheduleClaimsNothing() {
        let rig = Rig()
        rig.scheduler.failNext = true
        XCTAssertThrowsError(try rig.startMonitoring()) { XCTAssertEqual($0 as? StartError, .scheduling) }
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertTrue(rig.desktop.messages("status").isEmpty)  // the desktop isn't told it runs
    }

    func testStopEndsItAtOnceAndTellsTheDesktop() throws {
        let rig = Rig()
        try rig.startMonitoring()
        XCTAssertTrue(rig.controller.stopMonitoring())
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertFalse(rig.scheduler.scheduled.contains(.monitor))
        XCTAssertEqual(rig.state.read().lastMonitorEnd?.reason, .stoppedByUser)
        let last = try XCTUnwrap(rig.desktop.messages("status").last)
        XCTAssertEqual(last.string("monitoring"), "unavailable")
        XCTAssertEqual(last.string("reason"), "paused_by_user")
    }

    func testStopWorksWithoutTheDesktop() throws {
        let rig = Rig()
        try rig.startMonitoring()
        rig.desktop.mode = .fail(.unreachable)
        XCTAssertFalse(rig.controller.stopMonitoring())  // not told, but stopped all the same
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertFalse(rig.scheduler.scheduled.contains(.monitor))
    }
}

final class ThresholdTests: XCTestCase {
    func testEachThresholdIsReportedOnceToTheBoundSession() throws {
        let rig = Rig()
        try rig.startMonitoring()
        for t in [10, 30, 60, 120, 180] {
            guard case .delivered = rig.threshold(t) else { return XCTFail("\(t)") }
        }
        XCTAssertEqual(rig.threshold(30), .ignored(.alreadyReported))  // iOS repeats a callback
        XCTAssertEqual(rig.usage, [10, 30, 60, 120, 180])
        XCTAssertEqual(Set(rig.desktop.messages("usage").compactMap { $0.string("session") }), [token])
        XCTAssertEqual(rig.state.read().monitor?.reported, [10, 30, 60, 120, 180])
    }

    func testOnlyCumulativeThresholdsAreSentNeverDurations() throws {
        let rig = Rig()
        try rig.startMonitoring()
        _ = rig.threshold(60)
        let usage = try XCTUnwrap(rig.desktop.messages("usage").first)
        XCTAssertEqual(Set(usage.fields.keys), ["seq", "age_ms", "session", "used_s"])
    }

    func testTheCallbackAgeIsMeasuredFromTheCallback() throws {
        let rig = Rig()
        try rig.startMonitoring()
        let reporter = ThresholdReporter(client: DesktopClient(connector: rig.desktop, state: rig.state),
                                         credentials: rig.credentials, state: rig.state, now: { rig.clock.now })
        let callback = rig.clock.now
        rig.clock.advance(2.5)
        _ = reporter.handle(eventName: Schedule.eventName(10), callbackAt: callback)
        XCTAssertEqual(rig.desktop.messages("usage").first?.int("age_ms"), 2500)
    }

    func testDuringABreakItIsDroppedNotQueued() throws {
        let rig = Rig()
        try rig.startMonitoring()
        rig.desktop.study = .onBreak(session: token)
        XCTAssertEqual(rig.threshold(10), .dropped(.desktopOnBreak))
        rig.desktop.study = .studying(session: token)  // resumed: the dropped one stays dropped
        XCTAssertEqual(rig.threshold(30), .delivered(seq: 2))  // seq 1 was the start's status
        XCTAssertEqual(rig.usage, [30])
        XCTAssertEqual(rig.state.read().lastReport?.outcome, .delivered)
    }

    func testUnreachableIsDroppedAndNeverRetriedLater() throws {
        let rig = Rig()
        try rig.startMonitoring()
        for (failure, outcome) in [(LinkError.unreachable, ReportOutcome.desktopUnreachable),
                                   (.timeout, .desktopUnreachable), (.refused, .desktopNotReviewing),
                                   (.localNetworkUnavailable, .localNetworkUnavailable), (.notAccepted, .notAccepted)] {
            rig.desktop.mode = .fail(failure)
            XCTAssertEqual(rig.threshold(10), .dropped(outcome))
        }
        rig.desktop.mode = .answer
        XCTAssertEqual(rig.usage, [])
        guard case .delivered = rig.threshold(30) else { return XCTFail() }
        XCTAssertEqual(rig.usage, [30])  // 10 was never reported, and isn't now
    }

    func testANewReviewSessionStopsTheOldSchedule() throws {
        let rig = Rig()
        try rig.startMonitoring()
        rig.desktop.study = .studying(session: otherToken)
        XCTAssertEqual(rig.threshold(10), .stopMonitoring(.newDesktopSession))
        XCTAssertEqual(rig.usage, [])  // the old session's count never reaches the new one
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertFalse(rig.scheduler.scheduled.contains(.monitor))
        XCTAssertEqual(rig.threshold(30), .ignored(.noSchedule))
    }

    func testAnEndedReviewSessionStopsTheSchedule() throws {
        let rig = Rig()
        try rig.startMonitoring()
        rig.desktop.study = .idle
        XCTAssertEqual(rig.threshold(10), .stopMonitoring(.desktopSessionOver))
        XCTAssertEqual(rig.state.read().lastMonitorEnd?.reason, .desktopSessionOver)
    }

    func testLateCallbacksAfterTheEndAreIgnored() throws {
        let rig = Rig()
        try rig.startMonitoring(minutes: 15)
        rig.clock.advance(15 * 60 + 31)
        XCTAssertEqual(rig.threshold(10), .ignored(.sessionOver))
        XCTAssertEqual(rig.usage, [])
    }

    func testOtherActivitiesAndUnknownEventsAreIgnored() throws {
        let rig = Rig()
        try rig.startMonitoring()
        XCTAssertEqual(rig.handler.thresholdReached(eventName: "used10s", activity: .block), .ignored(.noSchedule))
        XCTAssertEqual(rig.handler.thresholdReached(eventName: "used11s", activity: .monitor), .ignored(.unknownThreshold))
        XCTAssertEqual(rig.usage, [])
    }

    func testUnpairedPhonesSendNothing() throws {
        let rig = Rig()
        try rig.startMonitoring()
        try rig.credentials.delete()
        XCTAssertEqual(rig.threshold(10), .ignored(.notPaired))
        XCTAssertTrue(rig.desktop.connections.count == 2)  // the start's two, nothing since
    }

    func testARestartDuringACallbackKeepsTheNewSchedule() throws {
        // The user stops and starts again while the extension is still reporting for the
        // old schedule: the old callback's result must not mark (or clear) the new one.
        let rig = Rig()
        try rig.startMonitoring()
        let fresh = MonitorBinding(desktopSession: token, started: rig.clock.now, ends: rig.clock.now + 900)
        let hook = HookConnector(rig.desktop) { rig.state.update { $0.monitor = fresh } }
        let reporter = ThresholdReporter(client: DesktopClient(connector: hook, state: rig.state),
                                         credentials: rig.credentials, state: rig.state, now: { rig.clock.now })
        guard case .delivered = reporter.handle(eventName: Schedule.eventName(10), callbackAt: rig.clock.now)
        else { return XCTFail() }
        XCTAssertEqual(rig.state.read().monitor, fresh)  // still unreported: its own 10 s is still to come

        rig.desktop.study = .studying(session: otherToken)
        let stop = ThresholdReporter(client: DesktopClient(connector: HookConnector(rig.desktop) {
            rig.state.update { $0.monitor = fresh }
        }, state: rig.state), credentials: rig.credentials, state: rig.state, now: { rig.clock.now })
        rig.state.update { $0.monitor = MonitorBinding(desktopSession: token, started: rig.clock.now, ends: rig.clock.now + 900) }
        _ = stop.handle(eventName: Schedule.eventName(30), callbackAt: rig.clock.now)
        XCTAssertEqual(rig.state.read().monitor, fresh, "an old schedule's stop never clears the new one")
    }

    func testTheExtensionLeavesARestartedScheduleRunning() throws {
        let rig = Rig()
        try rig.startMonitoring()
        rig.desktop.study = .studying(session: otherToken)
        let fresh = MonitorBinding(desktopSession: otherToken, started: rig.clock.now, ends: rig.clock.now + 900)
        let hook = HookConnector(rig.desktop) { rig.state.update { $0.monitor = fresh } }
        let client = DesktopClient(connector: hook, state: rig.state)
        let handler = MonitorHandler(
            reporter: ThresholdReporter(client: client, credentials: rig.credentials, state: rig.state,
                                        now: { rig.clock.now }),
            state: rig.state, scheduler: rig.scheduler, shields: rig.shields, now: { rig.clock.now })
        XCTAssertEqual(handler.thresholdReached(eventName: "used10s", activity: .monitor),
                       .stopMonitoring(.newDesktopSession))
        XCTAssertTrue(rig.scheduler.scheduled.contains(.monitor))
        XCTAssertEqual(rig.state.read().monitor, fresh)
    }
}

/// Runs `hook` when a connection opens (to change state mid-report).
private final class HookConnector: Connecting {
    let inner: Connecting
    let hook: () -> Void
    init(_ inner: Connecting, _ hook: @escaping () -> Void) {
        self.inner = inner
        self.hook = hook
    }
    func connect(host: String, port: UInt16, identity: String, psk: Data, timeout: TimeInterval) throws -> Transport {
        hook()
        return try inner.connect(host: host, port: port, identity: identity, psk: psk, timeout: timeout)
    }
}

final class IntervalEndTests: XCTestCase {
    func testThePlannedEndClearsMonitoring() throws {
        let rig = Rig()
        try rig.startMonitoring(minutes: 15)
        rig.clock.advance(15 * 60 + 2)
        rig.handler.intervalDidEnd(.monitor)
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertEqual(rig.state.read().lastMonitorEnd?.reason, .scheduledEnd)
    }

    func testAReplacedSchedulesLateEndLeavesTheNewOneAlone() throws {
        let rig = Rig()
        try rig.startMonitoring(minutes: 30)
        rig.controller.stopMonitoring()
        let fresh = try rig.startMonitoring(minutes: 30)
        rig.clock.advance(5)
        rig.handler.intervalDidEnd(.monitor)  // iOS reports the old schedule's end late
        XCTAssertEqual(rig.state.read().monitor, fresh)
    }

    func testABlockIsLiftedAtItsEnd() throws {
        let rig = Rig()
        try rig.controller.startBlock(minutes: 15, selection: rig.selection, authorized: true)
        XCTAssertTrue(rig.shields.isUp)
        rig.clock.advance(60)
        rig.handler.intervalDidEnd(.block)  // early: a replaced schedule, not this one
        XCTAssertTrue(rig.shields.isUp)
        rig.clock.advance(14 * 60 + 3)
        rig.handler.intervalDidEnd(.block)
        XCTAssertFalse(rig.shields.isUp)
        XCTAssertNil(rig.state.read().block)
    }

    func testLeftoverShieldsAreLiftedWhenNoBlockIsRecorded() {
        let rig = Rig()
        rig.shields.forceUp()
        rig.handler.intervalDidEnd(.block)
        XCTAssertFalse(rig.shields.isUp)
    }
}

final class BlockTests: XCTestCase {
    func testABlockIsPhoneOnlyAndFinite() throws {
        let rig = Rig(paired: false)  // works without any desktop
        let block = try rig.controller.startBlock(minutes: 30, selection: rig.selection, authorized: true)
        XCTAssertEqual(block.ends.timeIntervalSince(block.started), 1800)
        XCTAssertTrue(rig.scheduler.scheduled.contains(.block))
        XCTAssertTrue(rig.shields.isUp)
        XCTAssertTrue(rig.desktop.connections.isEmpty)
    }

    func testShieldsGoUpOnlyOnceTheirEndIsScheduled() {
        let rig = Rig()
        rig.scheduler.failNext = true
        XCTAssertThrowsError(try rig.controller.startBlock(minutes: 15, selection: rig.selection, authorized: true))
        XCTAssertFalse(rig.shields.isUp)
        XCTAssertNil(rig.state.read().block)
        XCTAssertThrowsError(try rig.controller.startBlock(minutes: 5, selection: rig.selection, authorized: true))
        XCTAssertThrowsError(try rig.controller.startBlock(minutes: 15, selection: rig.selection, authorized: false))
        XCTAssertFalse(rig.shields.isUp)
    }

    func testStopLiftsAtOnce() throws {
        let rig = Rig()
        try rig.controller.startBlock(minutes: 120, selection: rig.selection, authorized: true)
        rig.controller.stopBlock()
        XCTAssertFalse(rig.shields.isUp)
        XCTAssertFalse(rig.scheduler.scheduled.contains(.block))
        XCTAssertNil(rig.state.read().block)
    }

    func testTheDesktopHasNoWayToControlBlocks() throws {
        // Nothing the desktop can send names a block: its messages are welcome, study,
        // ack, bye and paired, and none of them reaches the block code.
        XCTAssertEqual(Set(Schema.desktop.keys), ["welcome", "study", "ack", "bye", "paired"])
        let rig = Rig()
        try rig.controller.startBlock(minutes: 15, selection: rig.selection, authorized: true)
        rig.desktop.study = .idle
        _ = try? rig.controller.startMonitoring(minutes: 15, selection: rig.selection, authorized: true)
        rig.controller.unpair()
        XCTAssertTrue(rig.shields.isUp, "unpairing or the desktop's state never lifts a phone block")
        XCTAssertNotNil(rig.state.read().block)
    }
}

final class ReconcileTests: XCTestCase {
    func testAnExpiredScheduleIsCleared() throws {
        let rig = Rig()
        try rig.startMonitoring(minutes: 15)
        try rig.controller.startBlock(minutes: 15, selection: rig.selection, authorized: true)
        rig.clock.advance(16 * 60)
        let plan = rig.controller.reconcile(authorized: true)
        XCTAssertTrue(plan.clearMonitor && plan.clearBlock && plan.liftShields)
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertNil(rig.state.read().block)
        XCTAssertFalse(rig.shields.isUp)
        XCTAssertTrue(rig.scheduler.scheduled.isEmpty)
    }

    func testRevokedScreenTimeEndsEverything() throws {
        let rig = Rig()
        try rig.startMonitoring()
        try rig.controller.startBlock(minutes: 60, selection: rig.selection, authorized: true)
        rig.controller.reconcile(authorized: false)
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertEqual(rig.state.read().lastMonitorEnd?.reason, .screenTimeOff)
        XCTAssertNil(rig.state.read().block)
        XCTAssertFalse(rig.shields.isUp)
    }

    func testRecordsWithoutSchedulesAndSchedulesWithoutRecordsAreCleared() throws {
        let rig = Rig()
        try rig.startMonitoring()
        rig.scheduler.stop([.monitor])  // e.g. iOS dropped it
        rig.controller.reconcile(authorized: true)
        XCTAssertNil(rig.state.read().monitor)

        rig.scheduler.scheduled.insert(.monitor)  // a schedule nobody recorded
        rig.shields.forceUp()  // shields nobody recorded
        rig.controller.reconcile(authorized: true)
        XCTAssertFalse(rig.scheduler.scheduled.contains(.monitor))
        XCTAssertFalse(rig.shields.isUp)
    }

    func testRunningSchedulesAreLeftAlone() throws {
        let rig = Rig()
        try rig.startMonitoring()
        try rig.controller.startBlock(minutes: 60, selection: rig.selection, authorized: true)
        rig.clock.advance(60)
        XCTAssertTrue(rig.controller.reconcile(authorized: true).nothing)
        XCTAssertTrue(rig.shields.isUp)
    }

    func testUnpairingEndsMonitoringOnly() throws {
        let rig = Rig()
        try rig.startMonitoring()
        XCTAssertTrue(rig.controller.unpair())
        XCTAssertNil(try rig.credentials.load())
        XCTAssertNil(rig.state.read().monitor)
        XCTAssertEqual(rig.state.read().seq, 0)
        XCTAssertEqual(rig.desktop.messages("unpair").count, 1)
    }

    func testUnpairingWorksOffline() throws {
        let rig = Rig()
        rig.desktop.mode = .fail(.unreachable)
        XCTAssertFalse(rig.controller.unpair())
        XCTAssertNil(try rig.credentials.load())
    }

    func testANewPairingStartsNumberingAfresh() throws {
        let rig = Rig()
        try rig.startMonitoring()
        let epoch = rig.state.read().epoch
        try rig.controller.didPair(try XCTUnwrap(rig.credentials.load()))
        XCTAssertNotEqual(rig.state.read().epoch, epoch)
        XCTAssertEqual(rig.state.read().seq, 0)
        XCTAssertNil(rig.state.read().monitor, "a schedule bound to the old pairing doesn't carry over")
    }
}

/// The initial beta ships without strict focus (Features.strictFocus); a block left by an
/// earlier build must still end.
final class StrictFocusOffTests: XCTestCase {
    func testThisBuildHasNoStrictFocus() {
        XCTAssertFalse(Features.strictFocus, "strict focus is off until blocking clean-up is verified on a device")
    }

    func testTheRealControllerCannotStartABlock() {
        let rig = Rig(allowsBlocking: Features.strictFocus)
        XCTAssertThrowsError(try rig.controller.startBlock(minutes: 15, selection: rig.selection, authorized: true)) {
            XCTAssertEqual($0 as? StartError, .blockingUnavailable)
        }
        XCTAssertFalse(rig.shields.isUp)
        XCTAssertFalse(rig.scheduler.scheduled.contains(.block))
        XCTAssertNil(rig.state.read().block)
    }

    func testTheRealSchedulerAndShieldsRefuseToBlock() {
        XCTAssertThrowsError(try DeviceActivityScheduler().startBlock(from: Date(), minutes: 15)) {
            XCTAssertTrue($0 is BlockingUnavailable)
        }
    }

    /// An earlier build's block: recorded in the App Group, scheduled, shields up.
    private func upgradedRig() -> Rig {
        let rig = Rig(allowsBlocking: false)
        let started = rig.clock.now.addingTimeInterval(-5 * 60)
        rig.state.update { $0.block = BlockState(started: started, ends: started.addingTimeInterval(60 * 60)) }
        rig.scheduler.scheduled.insert(.block)
        rig.shields.forceUp()
        return rig
    }

    func testStopStillEndsABlockFromAnEarlierBuild() {
        let rig = upgradedRig()
        XCTAssertTrue(rig.controller.reconcile(authorized: true).nothing, "a running block is left to Stop or its end")
        rig.controller.stopBlock()
        XCTAssertFalse(rig.shields.isUp)
        XCTAssertFalse(rig.scheduler.scheduled.contains(.block))
        XCTAssertNil(rig.state.read().block)
    }

    func testABlockFromAnEarlierBuildStillEndsOnSchedule() {
        let rig = upgradedRig()
        rig.clock.advance(55 * 60 + 2)
        rig.handler.intervalDidEnd(.block)
        XCTAssertFalse(rig.shields.isUp)
        XCTAssertNil(rig.state.read().block)
    }

    func testAnExpiredOrUnauthorizedBlockFromAnEarlierBuildIsCleared() {
        let expired = upgradedRig()
        expired.clock.advance(60 * 60)
        XCTAssertTrue(expired.controller.reconcile(authorized: true).clearBlock)
        XCTAssertFalse(expired.shields.isUp)
        XCTAssertNil(expired.state.read().block)

        let revoked = upgradedRig()
        revoked.controller.reconcile(authorized: false)
        XCTAssertFalse(revoked.shields.isUp)
        XCTAssertNil(revoked.state.read().block)
    }

    func testLeftoverShieldsWithNoRecordAreLifted() {
        let rig = Rig(allowsBlocking: false)
        rig.shields.forceUp()
        rig.controller.reconcile(authorized: true)
        XCTAssertFalse(rig.shields.isUp)
    }
}
