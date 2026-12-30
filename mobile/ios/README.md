# Card Bully: the iPhone companion of Anki Bully (Phase 7; release preparation 8A–8B)

A native SwiftUI app and a DeviceActivity monitor extension that pair with the
Anki Bully add-on on your computer (protocol v1; the tester build is add-on
0.4.0b1). Public name **Card Bully**, version 0.4.0 (Phase 8B); the targets,
bundle identifiers and code keep the `AnkiBully` names.
Design and contract: [docs/MOBILE.md](../../docs/MOBILE.md) §16. Development only:
nothing here is part of the add-on or its package, and it isn't distributed.

- **Accountability (default):** start a 15, 30, 60 or 120-minute session on the
  iPhone while Anki reviews. Anki hears when your chosen apps reach 10 s, 30 s,
  1, 2 and 3 minutes of use in total, and reminds you through its usual cooldown
  and voice. Point events only; nothing is queued.
- **Strict focus (optional):** blocks your chosen apps for a time you pick;
  Stop lifts it at once. Only the iPhone controls it. **Compiled out of the 0.4.0
  beta** (`Shared/Core/Features.swift`; build with the `ANKIBULLY_STRICT_FOCUS`
  compilation condition to include it); clearing a block left by an earlier build
  always stays.

## Layout

```
project.yml            XcodeGen spec (the .xcodeproj, Info.plists and entitlements are generated, never committed)
Shared/Core/           protocol, pairing, TLS link, Keychain, shared state, rules, logging (app + extension)
Shared/ScreenTime/     FamilyControls / DeviceActivity / ManagedSettings wrappers, controller, extension handler
App/                   SwiftUI screens, the app model; Fakes.swift (DEBUG only: demo scenes and test doubles)
Monitor/               the DeviceActivityMonitor extension
Resources/             privacy manifest and the asset catalogue (app icon: concept A, "The Glare")
Tests/                 XCTest unit tests (hosted in the app, run on the Simulator)
UITests/               accessibility audit of every screen (demo scenes, Simulator only)
Tools/                 companion-check (macOS CLI), desktop_interop.py, audit.sh, screenshots.sh
archive.sh             reproducible Release archive with checks; ExportOptions.plist for TestFlight
branding/              icon concepts (SVG sources) and make_icon.sh
release/               App Store and TestFlight preparation (Phases 8A–8B): NAMING, APP-STORE, TESTFLIGHT
ENTITLEMENT-REQUEST.md Family Controls distribution request package (not submitted)
RELEASE-READINESS.md   status, risks and the Phase 8 plan
```

The public privacy policy and support pages are in [`site/`](../../site) at the
repository root (not published yet).

## Build and test (no Apple account needed)

Requires Xcode 26 (iOS 26 SDK; the app targets iOS 17.4+) and
[XcodeGen](https://github.com/yonaskolb/XcodeGen) (`brew install xcodegen`).

```bash
cd mobile/ios
./generate.sh          # xcodegen with the bundle prefix (default dev.ankibully)
# unit tests on the Simulator
xcodebuild -project AnkiBully.xcodeproj -scheme AnkiBully \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' test
# compile for a device without signing (checks the device build only; can't be installed)
xcodebuild -project AnkiBully.xcodeproj -scheme AnkiBully -configuration Release \
  -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build
# accessibility audit of every screen: light/dark x default/largest text
Tools/audit.sh
# App Store screenshots (6.9-inch) from the demo scenes: build/screenshots/
Tools/screenshots.sh
# protocol interop: the Swift client against the add-on's real listener, hub and pairing code
cd ../.. && uv run -p 3.13 --no-project python mobile/ios/Tools/desktop_interop.py
```

The audit runs Apple's `performAccessibilityAudit` (contrast, clipped text, Dynamic
Type, hit regions, labels, traits). Findings reviewed in Phase 8A as not being
defects are listed, with reasons, in `UITests/AccessibilityAuditTests.swift`; any
other finding fails. It doesn't replace trying VoiceOver on a device.

Screens with demo data (DEBUG builds only, nothing real behind them): launch with
`-demo <scene>`, scene one of `welcome home monitoring blocking both pairing settings
unpaired`, e.g. `xcrun simctl launch booted dev.ankibully.companion -demo both`
(`<prefix>.companion` if you generated with another prefix).

The Simulator has no Screen Time: authorization, the app picker, threshold
callbacks and shields need a physical iPhone.

## Install on your iPhone (development signing)

This uses your Apple developer account: when Xcode signs for a device it
**registers** the app's identifiers (`<prefix>.companion`,
`<prefix>.companion.monitor`), the App Group `group.<prefix>.companion`,
and development profiles with Family Controls (Development) in your team. That's an
account change; nothing is submitted for review and nothing is distributed.
The prefix comes from `ANKIBULLY_BUNDLE_PREFIX` when the project is generated
(default `dev.ankibully`; Phase 7.1 used the permanent `com.johnivanov.ankibully`).
It's substituted into the bundle IDs, the App Group and the keychain group, so
regenerate after changing it.

1. On the iPhone: Developer Mode on (Settings → Privacy & Security → Developer
   Mode; already on from 6B), connected by cable or on the same network as the Mac,
   unlocked and trusted.
2. Generate and open the project:
   ```bash
   cd mobile/ios && ANKIBULLY_BUNDLE_PREFIX=<prefix> ./generate.sh && open AnkiBully.xcodeproj
   ```
3. In Xcode, for **both** targets (AnkiBully and AnkiBullyMonitor), Signing &
   Capabilities → Team: your team. Xcode creates the identifiers and profiles.
   If the profiles come back without the App Group, tick App Groups for both
   targets once in that tab (Phase 7.1 needed this) and build again.
   Command-line equivalent (your team ID stays on your machine):
   ```bash
   xcodebuild -project AnkiBully.xcodeproj -scheme AnkiBully \
     -destination 'platform=iOS,name=<your iPhone>' \
     DEVELOPMENT_TEAM=<your team id> -allowProvisioningUpdates build
   xcrun devicectl device install app --device <device id> \
     <DerivedData>/Build/Products/Debug-iphoneos/AnkiBully.app
   ```
4. Run it (⌘R in Xcode, or tap the icon). The first launch shows the Welcome screen.
   If the app says Anki can't be reached although both are on the same Wi-Fi,
   turn the iPhone's Wi-Fi off and on (seen in 7.1: the Mac couldn't reach the
   phone at all until then; not an app fault).
5. Optionally delete the 6B spike apps (AB Link Spike, AB Screen Time Spike) so
   only one app holds Screen Time access.

## Entitlements and permissions

| What | App | Extension | Notes |
|---|---|---|---|
| `com.apple.developer.family-controls` | ✓ | ✓ | Development: automatic. Distribution: Apple approval (Phase 8; see [ENTITLEMENT-REQUEST.md](ENTITLEMENT-REQUEST.md)). |
| App Group `group.<prefix>.companion` | ✓ | ✓ | The shared state file. |
| Keychain group `<team>.<prefix>.companion.shared` | ✓ | ✓ | The device key and the computer's address. |
| Local network (`NSLocalNetworkUsageDescription`) | ✓ | (inherits the app's permission) | Prompted on first pairing. The extension can connect only after the app was allowed (measured in 6B.1). |
| Camera (`NSCameraUsageDescription`) | ✓ | — | Only while the QR scanner is open; typing the code works without it. |
| Screen Time (individual authorization) | ✓ | — | Asked only when you turn it on in the app. |

App Store blockers (Phase 8): the Family Controls **distribution** entitlement for
both identifiers; a permanent bundle prefix; privacy labels (no data collected) and
review notes explaining the local-network pairing; the privacy review of the bounded
monitoring contract (docs/PRIVACY.md, "iPhone: monitoring may outlast the session").

## Phase 7.1 manual checklist (physical iPhone)

Use a scratch Anki profile (`tools/headless` isolation, as in 6C) with phone
companion on. Record each row as passed, failed or not performed, with times.

| # | Check | Expected |
|---|---|---|
| 1 | First launch | Welcome screen; no permission prompts until you act. |
| 2 | Pair by QR | Camera opens only in the scanner; local-network prompt; six digits match Anki; Codes match → "Paired". |
| 3 | Pair by typed code + address | Same, without the camera. Wrong code or expired offer → clear error; nothing saved. |
| 4 | Don't match | Both sides refuse; no key saved. |
| 5 | Screen Time | "Allow Screen Time access" → system prompt → Allowed. Denying shows how to retry. |
| 6 | Pick apps | Native picker; summary counts only; nothing sent to Anki. |
| 7 | Start while Anki isn't reviewing | "Anki isn't reviewing" (or "on a break"); nothing scheduled. |
| 8 | Start while reviewing (15 min) | End time shown; Anki shows the iPhone as monitoring ("unconfirmed"). |
| 9 | Use a chosen app 3½ min, app closed | Anki reminds at 10 s, 30 s, 1, 2 and 3 min (or as its cooldown allows); each once. Log the delays. |
| 10 | Use before starting | Doesn't count toward the new session. |
| 11 | Break in Anki, then use | No reminder; after the break, later thresholds still arrive; the dropped one never does. |
| 12 | New review session in Anki | Next threshold stops the phone's schedule (Home: "Anki started another review session"); no reminder. |
| 13 | Anki closed or Mac asleep | Thresholds dropped; schedule runs to its end and ends by itself. |
| 14 | Stop | Ends at once; Anki shows the phone as paused. |
| 15 | Expiry | At the end time Home shows it ended; nothing after. |
| 16 | Strict focus 15 min | Confirmation; chosen apps show "Restricted"; Anki unaffected. |
| 17 | Stop blocking | Apps open at once. |
| 18 | Block expiry with the app closed, after a phone restart | Apps open at the end time without opening the app. |
| 19 | Revoke Screen Time in Settings during both | Shields lift; Home shows access off and monitoring ended. |
| 20 | Delete the app during a block | Shields lift. |
| 21 | Unpair on the phone (Anki reachable / not) | Anki forgets the phone, or the app says to unpair in Anki too. |
| 22 | Unpair in Anki | Next connection: "Anki doesn't recognise this iPhone"; monitoring can't start. |
| 23 | 60–120 min session with occasional use | Thresholds keep arriving; battery use noted. |
| 24 | Dark mode, largest text, VoiceOver | Everything readable and reachable; buttons announced. |
| 25 | Logs (`log stream --predicate 'subsystem == "ankibully.companion"'`) | Only event names and numbers. |

### Phase 7.1 results (December 2026)

One physical iPhone (iOS 26.6), development-signed Release build with the
permanent prefix, paired with an isolated scratch Anki on macOS over Wi-Fi.
Testing stopped at the user's request after group A and the first half of
group B; everything else is **not performed** (never assumed to pass).

| # | Result | Evidence |
|---|---|---|
| 1 | Partly passed | Welcome screen shown. "No prompts until you act" not observed. |
| 2 | Passed (prompts not observed) | Desktop logged the pairing; listener closed; key file mode 600 (`device`, `key`, `v`). Camera and local-network prompts not observed. |
| 3 | Passed | Wrong code → "Anki didn't accept the code"; right code paired. |
| 4 | Passed | Desktop: "pairing not confirmed", no key saved; phone: pairing didn't finish. |
| 5 | Passed | Deny, retry, allow (user report). |
| 6 | Passed | Native picker (user report). |
| 7 | Passed | "Anki isn't reviewing"; desktop on the deck list, not listening, monitoring off. |
| 8–20 | Not performed | Threshold reminders, break, new session, unreachable, Stop, expiry, strict focus, revocation, deletion on this app. (Measured on the 6B.1 spike app, not on this app.) |
| 21 | Partly passed | Anki reachable: desktop logged "monitoring unavailable (unpaired)" and deleted the key. Anki unreachable: not performed. |
| 22 | Partly passed | Phone showed "Anki doesn't recognise this iPhone". "Monitoring can't start": not performed. |
| 23 | Not performed | Long session and battery. |
| 24 | Not performed on a device | Automated part only (Phases 8A and 8B, Simulator; 8B with the Card Bully text and strict focus off): Apple's accessibility audit passes on every screen in light and dark mode at default and largest text, with the reviewed findings listed in `UITests/AccessibilityAuditTests.swift`. VoiceOver on an iPhone not tried. |
| 25 | Not performed on a device | The logging API accepts only fixed event names and integers (unit tested); the device's log wasn't inspected. |

Phases 8A and 8B added no device results: rows 8–20 and the device parts of 23–25
remain not performed. [release/TESTFLIGHT.md](release/TESTFLIGHT.md) §4 makes the
core ones (V1–V3: reminders, Stop, breaks) a gate before anyone else gets a build.
Rows 16–18 and 20 (strict focus) don't apply to the 0.4.0 beta, where strict focus
is compiled out; they stay "not performed" and are needed before it returns. The
beta's clean-up of a block left by an earlier build is unit-tested only.

Defects found: none in the app. Observation: twice, the Mac couldn't reach the
iPhone (TCP SYN arrived, the handshake never completed; later nothing at all)
until the phone's Wi-Fi was toggled. The app correctly reported "Anki can't be
reached". Before Phase 8, at least row 9 (the core feature) and rows 14, 16, 17
(Stop and blocking cleanup) should be run on this app.
