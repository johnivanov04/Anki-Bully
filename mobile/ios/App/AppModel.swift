// Anki Bully companion: what the screens show, and the actions behind their buttons.
//
// Network calls (pairing, checking Anki, starting and stopping) run off the main thread;
// results come back to the main actor. The chosen apps are kept in this app's own
// storage as Apple's opaque tokens: they never leave the phone, and nothing here can
// turn them into app names.

import FamilyControls
import Foundation
import SwiftUI

enum DesktopStatus: Equatable {
    case notPaired
    case checking
    case reviewing
    case onBreak
    case notReviewing  // nothing listening: Anki isn't reviewing, or isn't reachable at the paired address
    case notAccepted  // Anki no longer knows this phone
    case localNetwork  // Wi-Fi off, or Local Network access denied
    case unreachable
    case unknown
}

enum PairingStep: Equatable {
    case idle
    case connecting
    case confirm(code: String)
    case paired
    case failed(PairingFailure)
}

enum PairingFailure: Equatable {
    case invalidCode, invalidAddress, notAPairingLink
    case refused  // nothing listening: the pairing window is closed, or the address is wrong
    case notAccepted  // the code was used, expired or is wrong
    case cancelled  // "Don't match", the window was closed, or the code expired meanwhile
    case localNetwork
    case unreachable
    case couldNotSave
}

struct SelectionSummary: Equatable {
    var apps = 0
    var categories = 0
    var sites = 0
    var isEmpty: Bool { apps + categories + sites == 0 }
}

@MainActor
final class AppModel: ObservableObject {
    @Published private(set) var paired = false
    @Published private(set) var desktop: DesktopStatus = .unknown
    @Published private(set) var authorization: AuthStatus = .notDetermined
    @Published private(set) var authFailure: AuthFailure?
    @Published var selection = FamilyActivitySelection()
    @Published private(set) var summary = SelectionSummary()
    @Published private(set) var shared = SharedState()
    @Published private(set) var pairing: PairingStep = .idle
    @Published var monitorMinutes = 30
    @Published var blockMinutes = 30
    @Published private(set) var busy = false
    @Published var notice: Notice?
    @Published var showPairing = false
    @Published var welcomeDone: Bool {
        didSet { UserDefaults.standard.set(welcomeDone, forKey: "welcomeDone") }
    }

    struct Notice: Identifiable, Equatable {
        let id = UUID()
        let title: String
        let message: String
    }

    let env: AppEnvironment
    private var attempt: PairingAttempt?

    init(env: AppEnvironment) {
        self.env = env
        welcomeDone = env.demo.map { $0.name != "welcome" } ?? UserDefaults.standard.bool(forKey: "welcomeDone")
        selection = env.loadSelection()
        summary = env.demo?.summary ?? Self.summarize(selection)
        if let step = env.demo?.pairing {
            pairing = step
            showPairing = true
        }
        refreshLocal()
        if env.demo?.name == "unpaired" {
            authFailure = nil
        }
    }

    /// Back in the foreground: clean up anything past its end, then ask Anki how it is.
    func becameActive() {
        refreshLocal()
        checkDesktop()
    }

    /// An `ankibully://pair` link, e.g. from scanning the desktop's QR code with the Camera app.
    func openedLink(_ url: URL) {
        guard url.scheme == "ankibully" else { return }
        showPairing = true
        pair(link: url.absoluteString)
    }

    var monitor: MonitorBinding? { shared.monitor }
    var block: BlockState? { shared.block }

    static func summarize(_ s: FamilyActivitySelection) -> SelectionSummary {
        SelectionSummary(apps: s.applicationTokens.count, categories: s.categoryTokens.count,
                         sites: s.webDomainTokens.count)
    }

    // MARK: Refreshing

    /// Local state only (no network): pairing, Screen Time access, schedules, clean-up.
    func refreshLocal() {
        authorization = env.authorizer.status
        paired = env.credentialStore.paired
        env.controller.reconcile(authorized: authorization == .approved)
        shared = env.state.read()
        if !paired { desktop = .notPaired }
    }

    /// Whether Anki is reviewing (one short connection).
    func checkDesktop() {
        refreshLocal()
        guard paired else { return }
        desktop = .checking
        let env = env
        Task.detached {
            let status: DesktopStatus
            if let credential = env.credentialStore.current {
                do {
                    switch try env.client.studyState(credential) {
                    case .studying: status = .reviewing
                    case .onBreak: status = .onBreak
                    case .idle: status = .notReviewing
                    }
                } catch let error as DesktopError {
                    status = Self.status(for: error)
                } catch {
                    status = .unknown
                }
            } else {
                status = .notPaired
            }
            await MainActor.run { self.desktop = status }
        }
    }

    nonisolated static func status(for error: DesktopError) -> DesktopStatus {
        switch error {
        case .link(.refused): return .notReviewing
        case .link(.notAccepted), .bye("unpaired"): return .notAccepted
        case .link(.localNetworkUnavailable): return .localNetwork
        default: return .unreachable
        }
    }

    // MARK: Screen Time

    func requestAuthorization() {
        Task {
            authFailure = await env.authorizer.request()
            Log.event(authFailure == nil ? .authorizationApproved : .authorizationFailed)
            refreshLocal()
        }
    }

    func selectionChanged() {
        env.saveSelection(selection)
        summary = Self.summarize(selection)
    }

    // MARK: Pairing

    func pair(link: String) {
        do {
            startPairing(try Ticket.parse(link: link))
        } catch {
            pairing = .failed(.notAPairingLink)
        }
    }

    func pair(code: String, address: String) {
        do {
            startPairing(try Ticket.parse(code: code, address: address))
        } catch PairingCodeError.invalidAddress {
            pairing = .failed(.invalidAddress)
        } catch {
            pairing = .failed(.invalidCode)
        }
    }

    private func startPairing(_ ticket: Ticket) {
        attempt?.cancel()
        pairing = .connecting
        let env = env
        Task.detached {
            do {
                let attempt = try env.client.beginPairing(ticket)
                await MainActor.run {
                    self.attempt = attempt
                    self.pairing = .confirm(code: attempt.code)
                }
                let credential = try attempt.waitForConfirmation()
                do {
                    try env.controller.didPair(credential)
                } catch {
                    await MainActor.run { self.pairing = .failed(.couldNotSave) }
                    return
                }
                await MainActor.run {
                    self.pairing = .paired
                    self.welcomeDone = true
                    self.refreshLocal()
                    self.checkDesktop()
                }
            } catch let error as DesktopError {
                Log.event(.pairingFailed)
                let failure: PairingFailure
                switch error {
                case .link(.refused): failure = .refused
                case .link(.notAccepted): failure = .notAccepted
                case .link(.localNetworkUnavailable): failure = .localNetwork
                case .link(.unreachable), .link(.timeout): failure = .unreachable
                default: failure = .cancelled
                }
                await MainActor.run { self.pairing = .failed(failure) }
            } catch {
                await MainActor.run { self.pairing = .failed(.cancelled) }
            }
        }
    }

    func cancelPairing() {
        attempt?.cancel()
        attempt = nil
        if case .paired = pairing {} else if pairing != .idle { Log.event(.pairingCancelled) }
        pairing = .idle
    }

    func beginPairingFlow() {
        pairing = .idle
        showPairing = true
    }

    func unpair() {
        busy = true
        let env = env
        Task.detached {
            let told = env.controller.unpair()
            await MainActor.run {
                self.busy = false
                self.refreshLocal()
                if !told {
                    self.notice = Notice(
                        title: String(localized: "Unpaired on this iPhone"),
                        message: String(localized: "Anki couldn't be reached, so it may still list this phone. In Anki, open Tools → Anki Bully → Settings → Detection and choose Unpair."))
                }
            }
        }
    }

    // MARK: Monitoring and blocking

    func startMonitoring() {
        busy = true
        let env = env, minutes = monitorMinutes, selection = selection
        let authorized = authorization == .approved
        Task.detached {
            var problem: StartError?
            do {
                try env.controller.startMonitoring(minutes: minutes, selection: selection, authorized: authorized)
            } catch let error as StartError {
                problem = error
            } catch {
                problem = .scheduling
            }
            let failure = problem
            await MainActor.run {
                self.busy = false
                self.refreshLocal()
                if let problem = failure { self.notice = Self.notice(for: problem) }
                self.checkDesktop()
            }
        }
    }

    func stopMonitoring() {
        busy = true
        let env = env
        Task.detached {
            env.controller.stopMonitoring()
            await MainActor.run {
                self.busy = false
                self.refreshLocal()
            }
        }
    }

    func startBlock() {
        guard Features.strictFocus else { return }
        do {
            try env.controller.startBlock(minutes: blockMinutes, selection: selection,
                                          authorized: authorization == .approved)
        } catch let error as StartError {
            notice = Self.notice(for: error)
        } catch {
            notice = Self.notice(for: .scheduling)
        }
        refreshLocal()
    }

    func stopBlock() {
        env.controller.stopBlock()
        refreshLocal()
    }

    static func notice(for error: StartError) -> Notice {
        switch error {
        case .notPaired:
            return Notice(title: String(localized: "Not paired"),
                          message: String(localized: "Pair with Anki first."))
        case .notAuthorized:
            return Notice(title: String(localized: "Screen Time access is off"),
                          message: String(localized: "Allow Screen Time access first."))
        case .noSelection:
            return Notice(title: String(localized: "No apps chosen"),
                          message: String(localized: "Choose at least one distracting app first."))
        case .notReviewing:
            return Notice(title: String(localized: "Anki isn't reviewing"),
                          message: String(localized: "Start reviewing in Anki, then start here."))
        case .onBreak:
            return Notice(title: String(localized: "Anki is on a break"),
                          message: String(localized: "Start again when your break is over."))
        case .desktop(let error):
            switch status(for: error) {
            case .notReviewing:
                return Notice(title: String(localized: "Anki isn't reviewing"),
                              message: String(localized: "The Anki Bully add-on listens for this phone only while you review. Start reviewing in Anki, on the same Wi-Fi, then start here."))
            case .notAccepted:
                return Notice(title: String(localized: "Anki doesn't recognise this iPhone"),
                              message: String(localized: "It was probably unpaired on the computer. Pair again in Settings."))
            case .localNetwork:
                return Notice(title: String(localized: "Can't use the local network"),
                              message: String(localized: "Check that Wi-Fi is on and that Local Network access is allowed for Card Bully in Settings → Privacy & Security → Local Network."))
            default:
                return Notice(title: String(localized: "Anki can't be reached"),
                              message: String(localized: "Check that your iPhone and computer are on the same Wi-Fi."))
            }
        case .scheduling:
            return Notice(title: String(localized: "Couldn't start"),
                          message: String(localized: "iOS didn't accept the schedule, so nothing was started."))
        case .blockingUnavailable:
            return Notice(title: String(localized: "Not in this version"),
                          message: String(localized: "This version doesn't block apps."))
        }
    }
}
