// The shared state file (app ↔ extension) and the privacy rules.

import XCTest
@testable import AnkiBully

private let token = String(repeating: "ab", count: 16)

final class FileStateStoreTests: XCTestCase {
    private var directory: URL!

    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: directory)
    }

    func testStateSurvivesReopening() {
        let binding = MonitorBinding(desktopSession: token, started: Date(timeIntervalSince1970: 1),
                                     ends: Date(timeIntervalSince1970: 901), reported: [10])
        FileStateStore(directory: directory).update { s in
            s.monitor = binding
            s.seq = 7
        }
        let reopened = FileStateStore(directory: directory).read()
        XCTAssertEqual(reopened.monitor, binding)
        XCTAssertEqual(reopened.seq, 7)
    }

    func testADamagedFileStartsClean() throws {
        try Data("{not json".utf8).write(to: directory.appendingPathComponent("companion-state.json"))
        XCTAssertEqual(FileStateStore(directory: directory).read(), SharedState())
    }

    func testConcurrentWritersNeverLoseAnUpdate() {
        // The app and the extension are separate processes; two stores on one file
        // stand in for them (each update is a locked read-modify-write).
        let a = FileStateStore(directory: directory), b = FileStateStore(directory: directory)
        DispatchQueue.concurrentPerform(iterations: 200) { i in
            (i.isMultiple(of: 2) ? a : b).update { $0.seq += 1 }
        }
        XCTAssertEqual(a.read().seq, 200)
    }

    func testTheFileIsProtectedAndHoldsNoSecrets() throws {
        let store = FileStateStore(directory: directory)
        store.update { s in
            _ = s.currentEpoch()
            s.seq = 3
            s.monitor = MonitorBinding(desktopSession: token, started: Date(), ends: Date() + 900, reported: [10, 30])
            s.block = BlockState(started: Date(), ends: Date() + 900)
            s.lastReport = ReportNote(at: Date(), threshold: 30, outcome: .delivered)
        }
        let url = directory.appendingPathComponent("companion-state.json")
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        XCTAssertEqual(Set(json.keys), ["epoch", "seq", "monitor", "block", "lastReport"])
        let monitor = try XCTUnwrap(json["monitor"] as? [String: Any])
        XCTAssertEqual(Set(monitor.keys), ["id", "desktopSession", "started", "ends", "reported"])
        // Nothing that identifies the desktop, the phone or the chosen apps.
        let text = try String(contentsOf: url, encoding: .utf8)
        for forbidden in ["key", "device", "host", "port", "selection", "token", "app", "192."] {
            XCTAssertFalse(text.lowercased().contains("\"\(forbidden)"), forbidden)
        }
        #if !targetEnvironment(simulator)
        let protection = try FileManager.default.attributesOfItem(atPath: url.path)[.protectionKey] as? FileProtectionType
        XCTAssertEqual(protection, .completeUntilFirstUserAuthentication)
        #endif
    }
}

final class PrivacyTests: XCTestCase {
    func testTheLogCanOnlyTakeFixedEventsAndNumbers() {
        // The API has no String parameter, so nothing dynamic can be logged. This pins the
        // event names: none of them carries data.
        for event in LogEvent.allCases {
            XCTAssertTrue(event.rawValue.allSatisfy { $0.isLetter }, event.rawValue)
        }
    }

    func testOnlyTheseMessagesCanEverLeaveThePhone() {
        XCTAssertEqual(Set(Schema.phone.keys), ["hello", "status", "usage", "hb", "unpair", "pair"])
        let fields = Set(Schema.phone.values.flatMap(\.keys))
        XCTAssertEqual(fields, ["v", "epoch", "caps", "seq", "monitoring", "reason", "age_ms", "session", "used_s", "nonce"])
    }

    func testFreeTextCanNotBeSmuggledThroughAField() {
        // Every field is a number, a fixed word, or random hex: a name or URL never fits.
        for value in ["Snapchat", "com.toyopagroup.picaboo", "https://example.com", "paused by user"] {
            XCTAssertThrowsError(try Frames.encode("status", ["seq": 1, "monitoring": "unavailable", "reason": value]))
            XCTAssertThrowsError(try Frames.encode("usage", ["seq": 1, "age_ms": 0, "session": value, "used_s": 10]))
            XCTAssertThrowsError(try Frames.encode("hello", ["v": 1, "epoch": value, "caps": ["usage_threshold"]]))
        }
    }

    func testTheSelectionIsKeptOutOfTheSharedContainer() {
        // The selection lives in the app's own defaults, never in the App Group file the
        // extension reads (which gets only the schedule's events from iOS itself).
        let shared = String(describing: SharedState())
        XCTAssertFalse(shared.contains("selection"))
        XCTAssertFalse(Mirror(reflecting: SharedState()).children.contains { $0.label?.contains("selection") == true })
    }

    func testCredentialsAreNotPrintable() throws {
        let c = try DeviceCredential(device: "d." + String(repeating: "Z", count: 22), key: Data(repeating: 1, count: 32),
                                     host: "10.1.2.3", port: 47800)
        let dumped = String(describing: c) + String(reflecting: c)
        for secret in ["ZZZZ", "10.1.2.3", "47800", "AQEB"] {
            XCTAssertFalse(dumped.contains(secret), secret)
        }
    }
}
