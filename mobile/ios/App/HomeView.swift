// Anki Bully companion: the welcome screen and the home screen.

import FamilyControls
import SwiftUI

struct WelcomeView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text("Card Bully")
                    .font(.largeTitle.bold())
                    .accessibilityAddTraits(.isHeader)
                Text("Keeps your phone honest while you review in Anki on your computer.")
                    .font(.title3)
                VStack(alignment: .leading, spacing: 14) {
                    Point(icon: "hand.raised", title: "You choose",
                          text: "Pick the apps that distract you, and start a time-limited session on this iPhone.")
                    Point(icon: "bell.badge", title: "Anki reminds you",
                          text: "When those apps reach 10 seconds, 30 seconds, 1, 2 and 3 minutes of use in total, Anki Bully on your computer may remind you to get back to your cards.")
                    Point(icon: "lock.shield", title: "Little leaves the phone",
                          text: "Anki only hears that the chosen apps reached a number of seconds. Not which apps, not what you did. Your choice of apps stays on this iPhone.")
                    Point(icon: "wifi", title: "Local and private",
                          text: "Your iPhone and computer talk directly over your Wi-Fi, encrypted. No account, no cloud, no tracking, no ads.")
                }
                Spacer(minLength: 12)
                Button {
                    model.beginPairingFlow()
                } label: {
                    Text("Pair with Anki").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                Button("Not now") { model.welcomeDone = true }
                    .frame(maxWidth: .infinity)
                NavigationLink("How privacy works") { PrivacyView() }
                    .frame(maxWidth: .infinity)
            }
            .padding()
        }
    }

    struct Point: View {
        let icon: String
        let title: LocalizedStringKey
        let text: LocalizedStringKey

        var body: some View {
            HStack(alignment: .top, spacing: 14) {
                Image(systemName: icon)
                    .font(.title2)
                    .frame(width: 32)
                    .foregroundStyle(.tint)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).font(.headline)
                    Text(text).foregroundStyle(.secondary)
                }
            }
            .accessibilityElement(children: .combine)
        }
    }
}

struct HomeView: View {
    @EnvironmentObject private var model: AppModel
    @State private var picking = false
    @State private var confirmBlock = false
    @State private var showSettings = false

    var body: some View {
        ScrollViewReader { scroller in
            List {
                desktopSection
                screenTimeSection
                appsSection
                monitoringSection
                // Strict focus is off in this build: the section appears only to show and
                // stop a block left by an earlier build.
                if Features.strictFocus || model.block != nil {
                    blockingSection.id("blocking")
                }
            }
            .onAppear {
                // Debug demo scenes only (screenshots): open the part being shown.
                switch model.env.demo?.name {
                case "settings": showSettings = true
                case "blocking": scroller.scrollTo("blocking", anchor: .bottom)
                default: break
                }
            }
        }
        .navigationTitle("Card Bully")
        .toolbar {
            Button {
                showSettings = true
            } label: {
                Label("Settings", systemImage: "gearshape")
            }
        }
        .navigationDestination(isPresented: $showSettings) { SettingsView() }
        .refreshable { model.checkDesktop() }
        .familyActivityPicker(isPresented: $picking, selection: $model.selection)
        .onChange(of: model.selection) { model.selectionChanged() }
        .confirmationDialog("Block your chosen apps for \(model.blockMinutes) minutes?",
                            isPresented: $confirmBlock, titleVisibility: .visible) {
            Button("Block for \(model.blockMinutes) minutes") { model.startBlock() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("They show Screen Time's “Restricted” screen until the end time. Stop ends the block at once. Anki on your computer can't start, extend or end it.")
        }
    }

    // MARK: Sections

    private var desktopSection: some View {
        Section {
            StatusRow(desktop: model.desktop)
            if model.paired {
                Button("Check again") { model.checkDesktop() }
                    .disabled(model.desktop == .checking)
            } else {
                Button("Pair with Anki") { model.beginPairingFlow() }
            }
        } header: {
            Text("Anki on your computer")
        } footer: {
            if model.desktop == .notReviewing {
                Text("The Anki Bully add-on listens for this iPhone only while you review, on the same Wi-Fi.")
            }
        }
    }

    private var screenTimeSection: some View {
        Section {
            switch model.authorization {
            case .approved:
                Label("Screen Time access allowed", systemImage: "checkmark.circle")
            case .denied:
                Label("Screen Time access not allowed", systemImage: "xmark.circle")
                Button("Allow Screen Time access") { model.requestAuthorization() }
            case .notDetermined:
                Label("Screen Time access needed", systemImage: "hourglass")
                Button("Allow Screen Time access") { model.requestAuthorization() }
            }
            if let failure = model.authFailure {
                Text(AuthText.explanation(failure)).font(.footnote).foregroundStyle(.secondary)
            }
        } header: {
            Text("Screen Time")
        } footer: {
            if model.authorization != .approved {
                Text(Features.strictFocus
                     ? "Needed to count use of the apps you choose, and to block them if you ask. You confirm with Face ID or your passcode."
                     : "Needed to count use of the apps you choose. You confirm with Face ID or your passcode.")
            }
        }
    }

    private var appsSection: some View {
        Section {
            HStack {
                Text(SelectionText.describe(model.summary))
                Spacer()
                Button(model.summary.isEmpty ? "Choose" : "Change") { picking = true }
                    .disabled(model.authorization != .approved)
            }
        } header: {
            Text("Distracting apps")
        } footer: {
            Text("Only this iPhone knows which apps you chose. Changes apply to the next session.")
        }
    }

    private var monitoringSection: some View {
        Section {
            if let monitor = model.monitor {
                RunningRow(title: "Watching your chosen apps", ends: monitor.ends)
                if let note = model.shared.lastReport, note.at >= monitor.started {
                    Text(ReportText.describe(note)).font(.footnote).foregroundStyle(.secondary)
                }
                Button("Stop", role: .destructive) { model.stopMonitoring() }
                    .disabled(model.busy)
            } else {
                DurationPicker(minutes: $model.monitorMinutes)
                Button("Start") { model.startMonitoring() }
                    .disabled(model.busy || !model.paired || model.summary.isEmpty
                              || model.authorization != .approved)
                if let end = model.shared.lastMonitorEnd {
                    Text(ReportText.describe(end)).font(.footnote).foregroundStyle(.secondary)
                }
            }
        } header: {
            Text("Accountability")
        } footer: {
            Text("Start while Anki is reviewing. Anki hears when your chosen apps reach 10 s, 30 s, 1, 2 and 3 minutes of use in total during the session, nothing else. It ends by itself at the end time; it may keep counting until then if your computer goes away.")
        }
    }

    private var blockingSection: some View {
        Section {
            if let block = model.block {
                RunningRow(title: "Blocking your chosen apps", ends: block.ends)
                Button("Stop blocking", role: .destructive) { model.stopBlock() }
            } else if Features.strictFocus {
                DurationPicker(minutes: $model.blockMinutes)
                Button("Block chosen apps…") { confirmBlock = true }
                    .disabled(model.summary.isEmpty || model.authorization != .approved)
            }
        } header: {
            Text(Features.strictFocus ? "Strict focus (optional)" : "Blocking")
        } footer: {
            if Features.strictFocus {
                Text("Only you can start this, on this iPhone. It ends by itself at the end time, and Stop ends it at once. Anki can't start, extend or end it.")
            } else {
                Text("Left by an earlier test version. This version doesn't block apps: Stop ends it now, and it also ends by itself at the end time.")
            }
        }
    }
}

// MARK: - Pieces

struct StatusRow: View {
    let desktop: DesktopStatus

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .foregroundStyle(tint)
                .accessibilityHidden(true)
            Text(text)
            if desktop == .checking {
                Spacer()
                ProgressView()
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var icon: String {
        switch desktop {
        case .reviewing: return "checkmark.circle.fill"
        case .onBreak: return "cup.and.saucer"
        case .notPaired: return "link"
        case .checking, .unknown: return "ellipsis.circle"
        case .notReviewing: return "moon.zzz"
        case .notAccepted, .localNetwork, .unreachable: return "exclamationmark.triangle"
        }
    }

    private var tint: Color {
        switch desktop {
        case .reviewing: return .green
        case .notAccepted, .localNetwork, .unreachable: return .orange
        default: return .secondary
        }
    }

    private var text: LocalizedStringKey {
        switch desktop {
        case .notPaired: return "Not paired with Anki"
        case .checking: return "Checking…"
        case .reviewing: return "Paired · Anki is reviewing"
        case .onBreak: return "Paired · Anki is on a break"
        case .notReviewing: return "Paired · Anki isn't reviewing right now"
        case .notAccepted: return "Anki doesn't recognise this iPhone. Pair again in Settings."
        case .localNetwork: return "Can't use the local network. Check Wi-Fi and Local Network access."
        case .unreachable: return "Paired · Anki can't be reached"
        case .unknown: return "Paired · not checked yet"
        }
    }
}

struct RunningRow: View {
    let title: LocalizedStringKey
    let ends: Date

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.headline)
            Text("Until \(ends, style: .time) (\(ends, style: .relative) left)")
                .foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }
}

struct DurationPicker: View {
    @Binding var minutes: Int

    var body: some View {
        Picker("Length", selection: $minutes) {
            ForEach(Schedule.durations, id: \.self) { m in
                Text(DurationText.short(m)).tag(m)
                    .accessibilityLabel(DurationText.long(m))
            }
        }
        .pickerStyle(.segmented)
    }
}

enum DurationText {
    static func short(_ minutes: Int) -> String {
        minutes < 60 ? String(localized: "\(minutes) min") : String(localized: "\(minutes / 60) h")
    }
    static func long(_ minutes: Int) -> String {
        minutes < 60 ? String(localized: "\(minutes) minutes")
            : (minutes == 60 ? String(localized: "1 hour") : String(localized: "\(minutes / 60) hours"))
    }
}

enum SelectionText {
    static func describe(_ s: SelectionSummary) -> String {
        if s.isEmpty { return String(localized: "None chosen") }
        var parts: [String] = []
        if s.apps > 0 { parts.append(s.apps == 1 ? String(localized: "1 app") : String(localized: "\(s.apps) apps")) }
        if s.categories > 0 {
            parts.append(s.categories == 1 ? String(localized: "1 category") : String(localized: "\(s.categories) categories"))
        }
        if s.sites > 0 { parts.append(s.sites == 1 ? String(localized: "1 website") : String(localized: "\(s.sites) websites")) }
        return parts.joined(separator: ", ")
    }
}

enum ReportText {
    static func threshold(_ seconds: Int) -> String {
        seconds < 60 ? String(localized: "\(seconds) s") : String(localized: "\(seconds / 60) min")
    }

    static func describe(_ note: ReportNote) -> String {
        let time = note.at.formatted(date: .omitted, time: .shortened)
        let what = threshold(note.threshold)
        switch note.outcome {
        case .delivered: return String(localized: "Last: \(what) of use reported to Anki at \(time).")
        case .desktopOnBreak: return String(localized: "Last: \(what) of use at \(time), not reported: Anki was on a break.")
        case .desktopNotReviewing: return String(localized: "Last: \(what) of use at \(time), not reported: Anki wasn't reviewing.")
        case .desktopUnreachable, .failed: return String(localized: "Last: \(what) of use at \(time), not reported: Anki couldn't be reached.")
        case .localNetworkUnavailable: return String(localized: "Last: \(what) of use at \(time), not reported: no local network.")
        case .notAccepted: return String(localized: "Last: \(what) of use at \(time), not reported: Anki doesn't recognise this iPhone.")
        }
    }

    static func describe(_ end: EndNote) -> String {
        let time = end.at.formatted(date: .omitted, time: .shortened)
        switch end.reason {
        case .scheduledEnd: return String(localized: "The last session ended at \(time), as planned.")
        case .stoppedByUser: return String(localized: "You stopped the last session at \(time).")
        case .newDesktopSession: return String(localized: "The last session ended at \(time): Anki started another review session.")
        case .desktopSessionOver: return String(localized: "The last session ended at \(time): Anki's review session had ended.")
        case .screenTimeOff: return String(localized: "The last session ended at \(time): Screen Time access was turned off.")
        case .unpaired: return String(localized: "The last session ended at \(time): unpaired.")
        }
    }
}

enum AuthText {
    static func explanation(_ failure: AuthFailure) -> String {
        switch failure {
        case .restricted: return String(localized: "Screen Time is restricted on this iPhone (for example by a device manager).")
        case .unavailable: return String(localized: "Screen Time access isn't available here. It needs a real iPhone, and a build of this app with Apple's Family Controls permission.")
        case .noPasscode: return String(localized: "Set a passcode for this iPhone first: Screen Time access needs one.")
        case .conflict: return String(localized: "Another app already manages Screen Time for you.")
        case .network: return String(localized: "Couldn't confirm with Apple. Check the internet connection and try again.")
        case .cancelled: return String(localized: "Not allowed. You can try again any time.")
        case .other: return String(localized: "Screen Time access couldn't be turned on.")
        }
    }
}
