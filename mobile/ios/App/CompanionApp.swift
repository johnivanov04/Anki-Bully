// Anki Bully companion: the app's entry point and top-level navigation.

import SwiftUI

@main
struct CompanionApp: App {
    @StateObject private var model = AppModel(env: AppEnvironment.make())
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .onOpenURL { model.openedLink($0) }
                .onChange(of: phase) { _, newPhase in
                    if newPhase == .active { model.becameActive() }
                }
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Group {
            if model.welcomeDone || model.paired {
                NavigationStack { HomeView() }
            } else {
                NavigationStack { WelcomeView() }
            }
        }
        .sheet(isPresented: $model.showPairing, onDismiss: model.cancelPairing) {
            PairingView()
        }
        .alert(item: $model.notice) { notice in
            Alert(title: Text(notice.title), message: Text(notice.message))
        }
    }
}
