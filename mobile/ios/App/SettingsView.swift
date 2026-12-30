// Anki Bully companion: settings, privacy and troubleshooting.

import SwiftUI
import UIKit

struct SettingsView: View {
    @EnvironmentObject private var model: AppModel
    @State private var confirmUnpair = false

    var body: some View {
        List {
            Section {
                if model.paired {
                    Label("Paired with Anki", systemImage: "link")
                    Button("Pair again…") { model.beginPairingFlow() }
                    Button("Unpair", role: .destructive) { confirmUnpair = true }
                        .disabled(model.busy)
                } else {
                    Label("Not paired", systemImage: "link.badge.plus")
                    Button("Pair with Anki…") { model.beginPairingFlow() }
                }
            } header: {
                Text("Pairing")
            } footer: {
                Text("One iPhone pairs with one Anki profile. Pairing again replaces the old pairing.")
            }

            Section("Permissions") {
                LabeledContent("Screen Time", value: PermissionText.screenTime(model.authorization))
                LabeledContent("Local Network", value: PermissionText.localNetwork(model.desktop))
                Button("Open iPhone Settings") {
                    if let url = URL(string: UIApplication.openSettingsURLString) {
                        UIApplication.shared.open(url)
                    }
                }
            }

            Section {
                NavigationLink("Privacy") { PrivacyView() }
                NavigationLink("Troubleshooting") { TroubleshootingView() }
            }

            Section("About") {
                LabeledContent("Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?")
                Text("Card Bully and the Anki Bully add-on are free and open source. This app has no account, no cloud service, no analytics and no ads.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                Text("Card Bully is an independent, unofficial companion for the Anki Bully desktop add-on. Not made by, affiliated with or endorsed by Anki, AnkiMobile or Ankitects. Anki is a trademark of Ankitects Pty Ltd.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .navigationTitle("Settings")
        .confirmationDialog("Unpair from Anki?", isPresented: $confirmUnpair, titleVisibility: .visible) {
            Button("Unpair", role: .destructive) { model.unpair() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("This iPhone forgets the key and stops any accountability session. Anki is told if it can be reached. A running block isn't affected.")
        }
    }
}

enum PermissionText {
    static func screenTime(_ status: AuthStatus) -> String {
        switch status {
        case .approved: return String(localized: "Allowed")
        case .denied: return String(localized: "Not allowed")
        case .notDetermined: return String(localized: "Not asked yet")
        }
    }

    /// iOS doesn't tell apps whether Local Network access is on; the last connection does.
    static func localNetwork(_ desktop: DesktopStatus) -> String {
        switch desktop {
        case .localNetwork: return String(localized: "Off or no Wi-Fi")
        case .reviewing, .onBreak, .notAccepted: return String(localized: "Working")
        default: return String(localized: "Unknown")
        }
    }
}

struct PrivacyView: View {
    var body: some View {
        List {
            Section("What Anki on your computer receives") {
                Text("Only that your chosen apps reached 10 s, 30 s, 1, 2 or 3 minutes of use in total during the session you started, and whether this iPhone's session is running. Never which apps, websites or anything you did in them.")
            }
            Section("What stays on this iPhone") {
                Text("Which apps you chose. Apple gives this app only unreadable tokens for them, and they never leave the phone. The key that pairs this iPhone with Anki, in the Keychain.")
            }
            Section("What isn't collected at all") {
                Text("No app names, websites, browsing or usage history, screen contents, photos, recordings, contacts, location or typed text. No account, no cloud service, no analytics, no ads, no tracking.")
            }
            Section("Camera") {
                Text("Used only while the QR scanner is open, to read the pairing code. Nothing is recorded.")
            }
            Section("When monitoring runs") {
                Text("Only after you start it on this iPhone, and only until the end time you chose. Stop ends it at once. If your computer turns off or leaves the Wi-Fi, iOS may keep counting until the end time, but nothing is sent anywhere.")
            }
            Section("Blocking") {
                if Features.strictFocus {
                    Text("Optional, started and ended only on this iPhone. It ends by itself at the end time. Anki on your computer can't start, extend or end it.")
                } else {
                    Text("This version doesn't block apps. Anki on your computer can't block them either.")
                }
            }
        }
        .navigationTitle("Privacy")
    }
}

struct TroubleshootingView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        List {
            if let note = model.shared.lastReport {
                Section("Last report") { Text(ReportText.describe(note)) }
            }
            if let end = model.shared.lastMonitorEnd {
                Section("Last session") { Text(ReportText.describe(end)) }
            }
            Section("Anki says this iPhone isn't reachable") {
                Text("The Anki Bully add-on listens only while you review in Anki (not on the deck list or during a break). Both devices must be on the same Wi-Fi; guest and some school networks block devices from reaching each other.")
            }
            Section("Nothing happens when I use my apps") {
                Text("Check that Screen Time access is allowed, that the apps you use are among the ones you chose, and that the session is still running. Reminders arrive only while Anki is reviewing the same session you started with.")
            }
            Section("“Can't use the local network”") {
                Text("Open Settings → Privacy & Security → Local Network and turn on Card Bully. iOS asks only once.")
            }
            Section("Anki doesn't recognise this iPhone") {
                Text("It was unpaired on the computer, or another phone was paired. Pair again.")
            }
            Section("My computer's address changed") {
                Text("Pair again: the new pairing code carries the new address.")
            }
        }
        .navigationTitle("Troubleshooting")
    }
}
