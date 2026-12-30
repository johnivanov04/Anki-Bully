// Anki Bully companion: pairing with Anki on the computer.
//
// Three ways in, all carrying the same single-use, 2-minute offer from the desktop:
//   * the in-app QR scanner (VisionKit; the camera runs only while it is on screen);
//   * the Camera app (the QR code is an ankibully://pair link that opens this app);
//   * typing the 32-character code and the address the desktop shows.
// Then both screens show a 6-digit code; the user compares them and confirms on the
// computer. A wrong or raced connection produces a different code.

import SwiftUI
import VisionKit

struct PairingView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var scanning = false
    @State private var code = ""
    @State private var address = ""

    var body: some View {
        NavigationStack {
            Form {
                switch model.pairing {
                case .idle, .failed:
                    if case .failed(let failure) = model.pairing {
                        Section {
                            Label(PairingText.failure(failure), systemImage: "exclamationmark.triangle")
                        }
                    }
                    instructions
                    scanSection
                    manualSection
                case .connecting:
                    Section {
                        HStack(spacing: 12) {
                            ProgressView()
                            Text("Connecting to Anki…")
                        }
                    }
                case .confirm(let shown):
                    confirmSection(shown)
                case .paired:
                    Section {
                        Label("Paired with Anki", systemImage: "checkmark.circle.fill")
                            .font(.headline)
                        Text("The key is kept in this iPhone's Keychain. Anki listens for this iPhone only while you review.")
                            .foregroundStyle(.secondary)
                        Button("Done") { dismiss() }
                    }
                }
            }
            .navigationTitle("Pair with Anki")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.pairing == .paired ? "Close" : "Cancel") { dismiss() }
                }
            }
            .fullScreenCover(isPresented: $scanning) {
                ScannerScreen { link in
                    scanning = false
                    model.pair(link: link)
                }
            }
        }
    }

    private var instructions: some View {
        Section {
            Text("On your computer, open Anki, then **Tools → Anki Bully → Settings… → Detection**. Turn on **Use a paired phone** and choose **Save**, then open Settings again and choose **Pair phone…**")
        } header: {
            Text("On your computer")
        }
    }

    @ViewBuilder private var scanSection: some View {
        Section {
            if ScannerScreen.available {
                Button {
                    scanning = true
                } label: {
                    Label("Scan the QR code", systemImage: "qrcode.viewfinder")
                }
            }
        } header: {
            Text("Scan")
        } footer: {
            Text(ScannerScreen.available
                 ? "The camera is used only while the scanner is open. You can also scan the code with the Camera app."
                 : "Scan the code with the Camera app, or type it below.")
        }
    }

    private var manualSection: some View {
        Section {
            TextField("Code, e.g. ABCD-EFGH-…", text: $code)
                .textInputAutocapitalization(.characters)
                .autocorrectionDisabled()
                .font(.body.monospaced())
            TextField("Address, e.g. 192.168.1.20:47800", text: $address)
                .keyboardType(.numbersAndPunctuation)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .font(.body.monospaced())
            Button("Pair") { model.pair(code: code, address: address) }
                .disabled(code.isEmpty || address.isEmpty)
        } header: {
            Text("Or type the code")
        } footer: {
            Text("The code and address are under the QR code on your computer. A code works once, for 2 minutes.")
        }
    }

    private func confirmSection(_ shown: String) -> some View {
        Section {
            VStack(spacing: 12) {
                Text("Your code")
                    .font(.headline)
                Text(shown)
                    .font(.system(.largeTitle, design: .monospaced).bold())
                    .accessibilityLabel(PairingText.spoken(shown))
                ProgressView()
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
            Text("Check that Anki shows the same six digits, then choose **Codes match** on the computer. If they differ, choose **Don't match**.")
        } header: {
            Text("Compare the codes")
        }
    }
}

enum PairingText {
    static func failure(_ failure: PairingFailure) -> String {
        switch failure {
        case .invalidCode: return String(localized: "That code isn't right. It has 32 letters and digits, in groups of four.")
        case .invalidAddress: return String(localized: "That address isn't right. Type it as shown, e.g. 192.168.1.20:47800.")
        case .notAPairingLink: return String(localized: "That isn't an Anki Bully pairing code.")
        case .refused: return String(localized: "Anki isn't waiting for a phone at that address. Choose Pair phone… in Anki again.")
        case .notAccepted: return String(localized: "Anki didn't accept the code. It works once, for 2 minutes: choose Pair phone… again.")
        case .cancelled: return String(localized: "Pairing didn't finish. The codes may not have matched, or the pairing window closed.")
        case .localNetwork: return String(localized: "This iPhone can't use the local network. Check Wi-Fi, and allow Local Network access for Card Bully in Settings → Privacy & Security → Local Network.")
        case .unreachable: return String(localized: "Anki can't be reached. Check that your iPhone and computer are on the same Wi-Fi.")
        case .couldNotSave: return String(localized: "The key couldn't be saved in the Keychain, so nothing was paired.")
        }
    }

    /// "4 8 2, 0 1 9" so VoiceOver reads digits, not a number.
    static func spoken(_ code: String) -> String {
        code.split(separator: " ").map { $0.map(String.init).joined(separator: " ") }.joined(separator: ", ")
    }
}

/// The in-app QR scanner. Accepts only Anki Bully pairing links; anything else is ignored.
struct ScannerScreen: View {
    let found: (String) -> Void
    @Environment(\.dismiss) private var dismiss

    static var available: Bool {
        DataScannerViewController.isSupported && DataScannerViewController.isAvailable
    }

    var body: some View {
        NavigationStack {
            Scanner(found: found)
                .ignoresSafeArea()
                .navigationTitle("Scan the QR code")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                }
        }
    }

    struct Scanner: UIViewControllerRepresentable {
        let found: (String) -> Void

        func makeUIViewController(context: Context) -> DataScannerViewController {
            let scanner = DataScannerViewController(
                recognizedDataTypes: [.barcode(symbologies: [.qr])], qualityLevel: .balanced,
                isHighlightingEnabled: true)
            scanner.delegate = context.coordinator
            try? scanner.startScanning()
            return scanner
        }

        func updateUIViewController(_ controller: DataScannerViewController, context: Context) {}

        static func dismantleUIViewController(_ controller: DataScannerViewController, coordinator: Coordinator) {
            controller.stopScanning()  // the camera stops when the scanner leaves the screen
        }

        func makeCoordinator() -> Coordinator { Coordinator(found: found) }

        final class Coordinator: NSObject, DataScannerViewControllerDelegate {
            let found: (String) -> Void
            private var done = false
            init(found: @escaping (String) -> Void) { self.found = found }

            func dataScanner(_ scanner: DataScannerViewController, didAdd items: [RecognizedItem],
                             allItems: [RecognizedItem]) {
                for case .barcode(let barcode) in items {
                    guard !done, let text = barcode.payloadStringValue, text.hasPrefix("ankibully://pair?") else {
                        continue
                    }
                    done = true
                    scanner.stopScanning()
                    found(text)
                }
            }
        }
    }
}
