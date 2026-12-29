// Anki Bully companion: the services the app uses.
//
// Normally the real ones (Keychain, App Group file, Network.framework, Screen Time).
// Debug builds also accept `-demo <scene>` to show a screen with fake services and no
// Screen Time or network access at all; it exists only to take screenshots in the
// Simulator, where Screen Time can't run, and is compiled out of release builds.

import FamilyControls
import Foundation

extension CredentialStoring {
    var current: DeviceCredential? { (try? load()) ?? nil }
    var paired: Bool { current != nil }
}

final class AppEnvironment: @unchecked Sendable {
    let credentialStore: CredentialStoring
    let state: StateStoring
    let client: DesktopClient
    let controller: CompanionController
    let authorizer: Authorizing
    let demo: DemoScene?

    init(credentials: CredentialStoring, state: StateStoring, connector: Connecting,
         scheduler: ActivityScheduling, shields: Shielding, authorizer: Authorizing, demo: DemoScene? = nil) {
        credentialStore = credentials
        self.state = state
        client = DesktopClient(connector: connector, state: state)
        controller = CompanionController(credentials: credentials, state: state, client: client,
                                         scheduler: scheduler, shields: shields)
        self.authorizer = authorizer
        self.demo = demo
    }

    static func make() -> AppEnvironment {
        #if DEBUG
        if let scene = DemoScene.fromLaunchArguments() { return scene.environment() }
        #endif
        guard let state = FileStateStore.appGroup() else {
            // No App Group entitlement (a misconfigured build): keep working in memory so
            // the app can still explain itself; nothing is scheduled without the extension.
            return AppEnvironment(credentials: KeychainCredentialStore.fromBundle(), state: MemoryStateStore(),
                                  connector: NetworkConnector(), scheduler: DeviceActivityScheduler(),
                                  shields: ManagedShields(), authorizer: ScreenTimeAuthorization())
        }
        return AppEnvironment(credentials: KeychainCredentialStore.fromBundle(), state: state,
                              connector: NetworkConnector(), scheduler: DeviceActivityScheduler(),
                              shields: ManagedShields(), authorizer: ScreenTimeAuthorization())
    }

    // The chosen apps: Apple's opaque tokens, in this app's own storage (not the App Group).
    func loadSelection() -> FamilyActivitySelection {
        guard demo == nil, let data = UserDefaults.standard.data(forKey: "selection"),
            let selection = try? JSONDecoder().decode(FamilyActivitySelection.self, from: data)
        else { return FamilyActivitySelection() }
        return selection
    }

    func saveSelection(_ selection: FamilyActivitySelection) {
        guard demo == nil else { return }
        UserDefaults.standard.set(try? JSONEncoder().encode(selection), forKey: "selection")
    }
}

/// A screen to show with fake services (debug builds, `-demo <scene>`); never set otherwise.
struct DemoScene {
    let name: String
    let summary: SelectionSummary
    let pairing: PairingStep?
}
