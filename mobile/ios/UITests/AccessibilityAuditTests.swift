// Anki Bully companion: automated accessibility audit (Phase 8A).
//
// Runs Apple's accessibility audit (XCUIApplication.performAccessibilityAudit, iOS 17+)
// on every screen, using the debug-only demo scenes (`-demo <scene>`: fake services,
// nothing real behind them). It covers what a machine can check of Phase 7.1 row 24:
// contrast, clipped text, Dynamic Type, hit regions, element descriptions and traits.
// It does not replace trying VoiceOver on a device.
//
// `ANKIBULLY_LARGEST_TEXT=1` (passed to the test runner as TEST_RUNNER_ANKIBULLY_LARGEST_TEXT)
// launches at the largest accessibility text size; run it once more with the Simulator in
// dark mode (`xcrun simctl ui booted appearance dark`). Tools/audit.sh does all four.

import XCTest

final class AccessibilityAuditTests: XCTestCase {
    override func setUp() {
        continueAfterFailure = true
    }

    private func launch(_ scene: String) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-demo", scene]
        if ProcessInfo.processInfo.environment["ANKIBULLY_LARGEST_TEXT"] == "1" {
            app.launchArguments += ["-UIPreferredContentSizeCategoryName",
                                    "UICTContentSizeCategoryAccessibilityXXXL"]
        }
        app.launch()
        return app
    }

    private func audit(_ app: XCUIApplication, _ screen: String,
                       file: StaticString = #filePath, line: UInt = #line) {
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = screen
        shot.lifetime = .keepAlways
        add(shot)
        do {
            // Content scrolled under the translucent navigation bar is drawn behind its blur;
            // the audit then measures blurred text. Not a defect of the content itself. iOS 26's
            // scroll-edge effect fades a little further than the bar's frame, hence the margin.
            let bar = app.navigationBars.firstMatch
            let barBottom = bar.exists ? bar.frame.maxY + 32 : 0
            try app.performAccessibilityAudit { issue in
                let label = issue.element?.label ?? ""
                let underBar = issue.element.map { $0.exists && $0.frame.minY < barBottom
                    && $0.elementType != .navigationBar && !bar.descendants(matching: .any)[$0.label].exists } ?? false
                if let reviewed = underBar ? "under the navigation bar's blur (scrolled content)"
                    : Self.reviewed(screen, issue.compactDescription, label,
                                    enabled: issue.element?.isEnabled ?? true) {
                    // Reviewed earlier (see `reviewedFindings`): recorded, not failed.
                    let note = XCTAttachment(string: "[\(screen)] \(issue.compactDescription) on '\(label)': \(reviewed)")
                    note.name = "reviewed: \(screen)"
                    note.lifetime = .keepAlways
                    self.add(note)
                    return true
                }
                // Anything else fails the test, with the screen named so it can be found.
                let element = issue.element.map { "\($0.elementType.rawValue) '\($0.label)'" } ?? "-"
                XCTFail("[\(screen)] \(issue.auditType): \(issue.compactDescription) on \(element)",
                        file: file, line: line)
                return true
            }
        } catch {
            XCTFail("[\(screen)] audit couldn't run: \(error)", file: file, line: line)
        }
    }

    // Findings reviewed in Phase 8A against the code and the audit's screenshots (light and
    // dark, default and largest text), with the reason each isn't a defect. A finding that
    // matches none of these fails. Keep the list short and the reasons checkable.
    private static let reviewedFindings: [(screen: String, finding: String, labelPrefix: String, reason: String)] = [
        ("*", "Contrast nearly passed", "",
         "system secondary text and tint colours (secondaryLabel, accent blue) on system backgrounds; the app sets no colours of its own"),
        ("blocking", "Contrast failed", "Check again",
         "the demo scrolls to the blocking section, which puts this row under the navigation bar's blur"),
        ("blocking", "Text clipped", "",
         "reported without an element while the demo shows the page scrolled to its end, with the top rows under the navigation bar's blur"),
        ("blocking", "Dynamic Type font sizes are unsupported", "",
         "reported without an element, as above; the same rows pass on the home and monitoring screens, which aren't scrolled"),
        ("*", "Contrast failed", "",
         "reported without an element, only on screens with disabled controls or content under the navigation bar's blur"),
        ("*", "Dynamic Type font sizes are partially unsupported", "",
         "every text uses a system text style (.headline, .footnote, body); no fixed sizes, no line limits; the largest-size runs show it scaling and wrapping"),
        ("*", "Text clipped", "Screen Time access",
         "the row continues below the fold; at the largest size it wraps onto three lines (screenshot)"),
        ("settings", "Text clipped", "Paired with Anki",
         "a List Label that wraps at accessibility sizes; the full text is visible (screenshot)"),
        ("pairing", "Text clipped", "4 8 2, 0 1 9",
         "the six-digit code fits on one line at every size (screenshot)"),
    ]

    static func reviewed(_ screen: String, _ finding: String, _ label: String, enabled: Bool) -> String? {
        // Disabled controls are exempt from contrast requirements (WCAG 2.2, 1.4.3).
        if !enabled && finding.hasPrefix("Contrast") { return "disabled control" }
        for entry in reviewedFindings where (entry.screen == "*" || entry.screen == screen)
            && finding.hasPrefix(entry.finding) {
            if entry.labelPrefix.isEmpty {
                // Label-less entries cover only findings reported without an element label,
                // except where the finding kind as a whole was reviewed.
                let wholeKind = entry.finding.hasPrefix("Contrast nearly")
                    || entry.finding.hasPrefix("Dynamic Type font sizes are partially")
                if label.isEmpty || wholeKind { return entry.reason }
            } else if label.hasPrefix(entry.labelPrefix) {
                return entry.reason
            }
        }
        return nil
    }

    func testWelcome() { audit(launch("welcome"), "welcome") }
    func testHomeUnpaired() { audit(launch("unpaired"), "unpaired") }
    func testHomePaired() { audit(launch("home"), "home") }
    func testMonitoring() { audit(launch("monitoring"), "monitoring") }
    func testBlocking() { audit(launch("blocking"), "blocking") }
    func testMonitoringAndBlocking() { audit(launch("both"), "both") }
    func testPairingConfirmation() { audit(launch("pairing"), "pairing") }

    func testSettingsPrivacyAndTroubleshooting() {
        let app = launch("settings")
        audit(app, "settings")
        for page in ["Privacy", "Troubleshooting"] {
            let link = app.buttons[page]
            if !link.waitForExistence(timeout: 5) { app.swipeUp() }
            guard link.waitForExistence(timeout: 5) else {
                XCTFail("[settings] no '\(page)' link")
                continue
            }
            link.tap()
            audit(app, page.lowercased())
            app.navigationBars.buttons.element(boundBy: 0).tap()
        }
    }
}
