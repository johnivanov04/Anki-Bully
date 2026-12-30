# Card Bully (iPhone companion): release readiness and TestFlight plan

Status on 29 December 2026, after Phase 7 (implementation) and Phase 7.1
(physical-device acceptance, stopped early at the owner's request). Branch
`feature/mobile-companion` at `ff8e731`; `main` unchanged (`c6aa271`).
Nothing has been submitted to Apple, uploaded or published.

## 0. Phase 8B update: the Card Bully 0.4.0 beta (29 December 2026)

**Verdict: ready for the owner's Apple steps, not for testers.** Everything that
can be done without Apple and without a device is done. Before an internal
verifier can install it: Family Controls (Distribution) on both identifiers, the App
Store Connect record and a distribution certificate. Before any external tester:
the verifier's checks V1–V3 ([release/TESTFLIGHT.md](release/TESTFLIGHT.md) §4).

**Reduced scope.** The beta is accountability only: strict focus (app blocking) is
compiled out because its clean-up was never verified on a device with this app.
It isn't hidden behind a button: the controller, the scheduler and the shield
store each refuse to block, and only clean-up of a block left by an earlier build
can run (Stop, the schedule's end, reconciliation; unit-tested). So the device
gate shrinks from V1–V7 to V1–V3: reminders, Stop and breaks.

| Item | State |
|---|---|
| Public name **Card Bully**: App Store, US trademarks (USPTO), web checked; no conflict | Done ([release/NAMING.md](release/NAMING.md)); App Store Connect confirms availability when the record is created |
| Display name, in-app text, `site/`, App Store text, add-on settings text | Card Bully (add-on stays Anki Bully; identifiers, targets, protocol unchanged) |
| Icon: concept A, "The Glare" | In the asset catalogue; `archive.sh` refuses an archive without it |
| Strict focus off, clean-up kept | Done; 7 new unit tests; a build with it on still compiles |
| `ITSAppUsesNonExemptEncryption = NO` | Done; evidence in [release/APP-STORE.md](release/APP-STORE.md) §4; `archive.sh` checks it |
| Entitlement request, final text for the beta | [ENTITLEMENT-REQUEST.md](ENTITLEMENT-REQUEST.md); not submitted |
| Identifier check after approval | Automatic: `archive.sh <n> --export` fails unless both distribution profiles grant Family Controls |
| Privacy policy, support and landing pages | Final in `site/`; links checked; not published |
| Versions | Add-on 0.4.0b1 (this branch; `main` stays 0.3.0), iPhone 0.4.0 |
| Desktop tester package | `dist/anki_bully-0.4.0b1.ankiaddon`, 41 files, reproducible; companion included; no iPhone code, tools, user data or recordings; system voice |
| Protocol compatibility | The app's client code against the 0.4.0b1 add-on's listener (interop checks) |

**Automated verification (Phase 8B, commits `6a22266` to `b0754ba`):**

| Check | Result |
|---|---|
| iOS unit tests (Simulator) | 77/77 (70 before, plus 7 for strict focus off) |
| Build with strict focus switched back on | Compiles (tests and app) |
| Interop: the app's client against the 0.4.0b1 add-on's listener | 37/37 |
| Desktop: dev suite / Anki 25.7.5 / Anki 26.9.4 | 1,500 (30 skipped) / 1,716 / 1,716 passed |
| Ruff, format, strict mypy | Clean |
| Isolated real-Anki drivers: install-upgrade-removal / companion | 47/47, 30/30 |
| CI, all 10 jobs (Linux, macOS, Windows × Anki 25.7.5 and 26.9.4; lint; package; install) | Passed on `6a22266` (run 52658527803). On `538e972` (docs only) Windows/Anki 25.7.5 failed a pairing-window layout test: a real, random bug (a typed code whose groups start with digits can't wrap at large text), fixed in `b0754ba` with a deterministic regression test; 30 repeated runs pass. CI on `b0754ba`: all 10 passed (run 52665872575) |
| Release archive 0.4.0 (1), clean tree, development-signed | All checks pass: icon, `ITSAppUsesNonExemptEncryption` false, strict focus off, entitlements on both bundles, no debug code. Unsigned SHA-256: app `9b2ac7cf…78e8`, extension `19cffbbc…74a1` (`build/archive/AnkiBully-0.4.0-1/MANIFEST.txt`) |
| Tester package `anki_bully-0.4.0b1.ankiaddon` (from `b0754ba`) | Valid, 41 files, 188,882 bytes, SHA-256 `e6e3ed221e7965846010c88a375c6f8275086134e1fdeea11ff41198d684244d`, reproducible; no personal data |
| Accessibility audit, light/dark × default/largest text | All four pass (dark/largest passed on a rerun; the first runs timed out while the Mac was overloaded, with no findings) |
| Privacy scan of the commit | No team ID, device IDs, addresses, emails, names or keys |

Still not verified on a real iPhone: reminders, Stop, breaks, long sessions,
VoiceOver, and the beta's clean-up of an old block. They stay "not performed" in
the README.

## 0a. Phase 8A update (29 December 2026; superseded by §0 where they differ)

Release preparation done without new features or device testing. The §1 verdict
stands: **not ready for TestFlight**, because the entitlement, the name, the icon
choice and independent device verification are still open. Prepared since §1–§7:

| Item | Where | State |
|---|---|---|
| Entitlement request: identifiers, form answers, submission steps | [ENTITLEMENT-REQUEST.md](ENTITLEMENT-REQUEST.md) | Ready; not submitted |
| Name research ("Bully for Anki"), fallback, disclaimer, draft note to Ankitects | [release/NAMING.md](release/NAMING.md) | Owner decides |
| Three icon concepts, one-step asset script | `branding/` | Owner picks |
| Privacy policy, support and landing pages | `site/` | Ready; not published |
| App Store text, keywords, category, age rating, App Privacy, export compliance, review notes | [release/APP-STORE.md](release/APP-STORE.md) | Ready; nothing entered |
| Reproducible archive (measured: identical unsigned executables), export options | `archive.sh`, `ExportOptions.plist` | Works with development signing |
| Limited-beta plan, verification gate V1–V7, strict-focus fallback | [release/TESTFLIGHT.md](release/TESTFLIGHT.md) | Plan |
| Accessibility audit, every screen, light/dark × default/largest text | `UITests/`, `Tools/audit.sh` | Passes (Simulator) |
| 6.9-inch screenshots, light and dark | `Tools/screenshots.sh` | Generated (`build/screenshots/`) |
| Desktop tester package contents | `tests/test_packaging.py` | Verified and tested |
| "Independent, unofficial" statement in the app's About section | `App/SettingsView.swift` | Added (text only) |

Still not verified on a real iPhone (unchanged): reminders, Stop, break handling,
blocking cleanup, long sessions, VoiceOver. §4's R1–R3 are now the gate V1–V7 in
TESTFLIGHT.md, to be run by someone other than the owner before anyone else gets
a build.

## 1. Verdict

**Not ready for TestFlight yet, but close on the engineering side.** The
code builds, signs and installs, all automated checks pass, and pairing works
on a real iPhone. Four things stand in the way, in order of lead time:

1. **Family Controls (Distribution) entitlement**: required for any
   TestFlight or App Store build; granted by Apple on request; not yet
   requested. This has the longest and least predictable lead time.
2. **The core feature hasn't been seen working in this app on a real phone**
   (usage thresholds becoming reminders in Anki, and Stop lifting a block).
   The 6B.1 spike measured both on the same iPhone, with code this app was
   rebuilt from, so the risk is moderate, not high. About 15 minutes of
   hands-on testing closes it (§4).
3. **App Store Connect basics are missing**: no app icon (an upload is
   rejected without one), no export-compliance key, no privacy policy URL.
4. **Testers need a desktop add-on with the phone companion**, which exists
   only on this branch. There's no released add-on they can install (§5.4).

## 2. Automated verification (29 December 2026)

| Check | Result |
|---|---|
| iOS unit tests (Simulator, iPhone 17 Pro) | 70 / 70 passed |
| Swift client against the production desktop listener (`Tools/desktop_interop.py`) | 37 / 37 passed |
| Signed Release build, permanent prefix, generic iOS device | Succeeded; app 1.9 MB |
| Entitlements (app and extension) | Family Controls, App Group `group.com.johnivanov.ankibully.companion`, keychain group `<team>.com.johnivanov.ankibully.companion.shared`; nothing else |
| Debug-only code in the Release binary | No fakes and no `-demo` handling (only the inert type name `DemoScene` remains) |
| Desktop: ruff, ruff format, strict mypy | Clean |
| Desktop tests (dev environment, Python 3.12) | 1,499 passed, 30 skipped (Anki-only and Python 3.13-only tests) |
| Desktop tests with real Anki 25.7.5 and 26.9.4 (Python 3.13, offscreen Qt) | 1,713 / 1,713 each; strict mypy against Anki 26.9.4 clean |
| Prototype tests | 120 passed |
| Add-on package | Valid, reproducible (byte-identical rebuild), version 0.3.0, contains no mobile code, recordings or user data |
| GitHub Actions on `ff8e731` | See §2.1 |
| Desktop code since `530fa7e` | Unchanged (`anki_bully/`, `tests/`, `tools/`, `.github/`) |

### 2.1 CI

Run 52603526161 (manually dispatched; pushes to this branch don't trigger CI)
on `ff8e731`: **all 10 jobs passed**. Lint, types and tests on Python 3.12
and 3.13; Anki 25.7.5 and 26.9.4 on macOS, Windows and Linux; the package
build; headless install, upgrade and removal on macOS.

CI doesn't build or test the iOS app; the iOS results above are local. An iOS
job (XcodeGen, unit tests, unsigned device build on a macOS runner) is
recommended before Phase 8 (§5.1).

### 2.2 Security and privacy review of the commit

- No team ID, device identifier, IP address, email, key, certificate or
  provisioning profile in the repository. The example address
  `192.168.1.20` and the test UUID are placeholders. The team ID is passed
  at build time and never written to the project.
- Generated files (`*.xcodeproj`, build output, `.ipa`) are ignored.
- The app makes no network calls besides the paired computer's address on
  Wi-Fi (cellular prohibited); no HTTP, discovery, cloud or analytics APIs.
- Logging takes only a fixed event name and an optional integer, so codes,
  keys, addresses and app choices can't be logged (unit tested; not
  inspected on a device, row 25).
- Privacy manifest: no data collected, no tracking, UserDefaults reason
  `CA92.1` only.
- The device key is a single Keychain item, this device only, not synced.

## 3. Physical-device results (Phase 7.1)

Full table: [README.md](README.md), "Phase 7.1 results". In short:

| Area | Rows | Status |
|---|---|---|
| Install, signing, pairing (QR, typed code, refusal) | 1–4 | Passed; first-launch and permission prompts not observed |
| Screen Time authorization, app picker, start refused when not reviewing | 5–7 | Passed |
| Unpairing from either side | 21, 22 | Partly passed (the unreachable case and "monitoring can't start" not performed) |
| Thresholds and reminders | 8–10 | **Not performed** |
| Break, new session, unreachable, Stop, expiry | 11–15 | **Not performed** |
| Strict focus, cleanup, revocation, deletion | 16–20 | **Not performed** |
| 60–120 min session, battery, accessibility, device logs | 23–25 | **Not performed** |

No defects were found in the app. Twice the Mac couldn't reach the iPhone
until its Wi-Fi was toggled (a network problem; the app reported it
correctly). The README's install notes now mention the workaround.

## 4. Risks that need a physical iPhone

Ranked by what would go wrong for a tester. "Spike" means measured on the
same iPhone with the 6B.1 spike app (`docs/MOBILE-6B.md` §9), not with this
app.

| # | Risk | Prior evidence | If it fails | Minimum test |
|---|---|---|---|---|
| R1 | A block doesn't lift (Stop, end time, restart) | Spike: Stop, end time after restart, revocation and deletion all lifted shields. Unit tests for reconciliation | Tester locked out of chosen apps until they revoke Screen Time access or delete the app | Rows 16, 17: a 15-minute block, Stop. Then row 18 once |
| R2 | Thresholds don't reach Anki from this app's extension | Spike: 13 of 13 delivered over TLS from the extension; 37 interop checks on this app's client code | The core feature does nothing; no harm | Row 9: 3½ minutes of use, phone set to never auto-lock |
| R3 | A wrong session gets reminders, or a stale schedule keeps running | Spike: break drop, new-session stop. Unit tests for binding and races. Desktop rejects wrong-session and stale events (6C) | Spurious or missing reminders | Rows 11, 12 |
| R4 | The release (distribution-signed) build behaves differently from development signing | None | Anything above | Repeat R1 and R2 on the first TestFlight build |
| R5 | Long sessions (60–120 min), battery | Never measured, not even in the spike (observed ≈ 4 min) | Missed late thresholds; battery complaints | Row 23 in the background while studying |
| R6 | Accessibility (VoiceOver, largest text, dark mode) | Never tested | App Review or testers can't use it | Row 24, about 10 minutes |
| R7 | Permission flows on a clean install (local network, camera, denial and recovery) | Not observed in 7.1 (granted earlier) | Pairing seems broken after a denial | Delete and reinstall, deny local network, follow the app's guidance |
| R8 | Older iOS versions (minimum 17.4; only 26.6 tested) | None | Crashes or API differences on 17 and 18 | A second device, or ask testers to report their iOS version |
| R9 | Wi-Fi reachability (seen twice in 7.1) | Network-level, not the app | "Anki can't be reached" | Troubleshooting text; collect tester reports |
| R10 | Windows and Linux desktops with a real phone | 6C manual acceptance done on macOS only; Windows listener measured in CI only | Pairing or delivery fails on those desktops | 6C rows on one Windows and one Linux machine |

R1 is the one that matters for testers' trust: run rows 16 and 17 before
anyone else installs the app. R1, R2 and R3 together take about 15–20
minutes, mostly waiting.

## 5. TestFlight plan (Phase 8)

Nothing here has been done. Each outward-facing step needs your go-ahead.

### 5.1 Engineering, no Apple account changes

1. App icon: a 1024 × 1024 asset catalogue entry, referenced from `project.yml`.
2. `ITSAppUsesNonExemptEncryption`: the app uses only Apple's TLS through
   Network.framework, which normally qualifies for the exemption. Confirm
   against Apple's export compliance questions, then set the key so uploads
   don't ask every time.
3. Names: `CFBundleDisplayName` is "Anki Bully"; the entitlement draft says
   "Anki Bully Companion". Pick one. Also see §6, naming.
4. Update `ENTITLEMENT-REQUEST.md`: the permanent prefix is now chosen
   (`com.johnivanov.ankibully`), so its "still to be chosen" note is out of date.
5. Add an iOS CI job: XcodeGen, unit tests on a Simulator, an unsigned device
   build. Runs on a GitHub macOS runner; never signs.
6. Versioning: `MARKETING_VERSION` 0.1.0, `CURRENT_PROJECT_VERSION` must
   increase with every upload.

### 5.2 Apple account steps (each needs your approval)

1. **Request Family Controls (Distribution)** for
   `com.johnivanov.ankibully.companion` and `.companion.monitor`, using the
   reviewed draft in `ENTITLEMENT-REQUEST.md`, from the Account Holder.
   Do this first: everything else can proceed while Apple reviews it.
2. App Store Connect: create the app record (name, primary language, the
   existing bundle ID, SKU).
3. An **Apple Distribution** certificate (Xcode can create it) and App Store
   provisioning profiles for both identifiers, which include the entitlement
   only after it's granted.
4. Archive and upload:
   `xcodebuild archive` with `DEVELOPMENT_TEAM`, then `-exportArchive` with
   method `app-store-connect`, or Xcode's Organizer.

### 5.3 Testing tracks

1. **Internal testing** (your App Store Connect team, no Beta App Review):
   install the TestFlight build on your iPhone and run the full 25-row
   checklist against it, at least R1–R4. This is the real Phase 7.1 sign-off.
2. **External testing** (up to 10,000 testers by invitation or public link):
   needs Beta App Review for the first build, plus test information (what to
   test, feedback email) and, in practice, a privacy policy. The reviewer
   can't use the app without Anki and the add-on, so the review notes need
   step-by-step instructions and a screen recording of pairing and a
   reminder.

### 5.4 The desktop side for testers

The iPhone app is useless without Anki Bully's phone companion (Phase 6C),
which is on this branch only, in an add-on that isn't published. Options:

- **A. Hand testers a package built from this branch** (`tools/package_addon.py`).
  Fine for internal testing and a few trusted people; no AnkiWeb listing.
- **B. Merge the companion into `main` and release the desktop beta with it**
  (0.3.x or 0.4.0). The companion is off by default, so desktop-only users are
  unaffected. Needs Windows and Linux manual acceptance of 6C (R10), and the
  natural-voice decision (the package already leaves unapproved recordings out).

Recommendation: A for internal testing, B before external testing.

### 5.5 Before external testers

- Privacy policy page (no data collected; local network only; what the
  phone sends: a number of seconds).
- App privacy label: Data Not Collected.
- Review notes: why Family Controls (self-management, individual
  authorization), why local network, how to test.
- R5–R8 done or accepted as known limitations in the beta description.

## 6. Other risks and open decisions

- **Naming.** "Anki" is the name of an existing project with its own paid
  iOS app (AnkiMobile). App Review may treat an "Anki …" name as confusing
  or infringing (guideline 5.2). Consider a name that describes the
  relationship ("… for Anki") and check Anki's trademark position before
  creating the App Store Connect record, because the record's name is hard
  to change later.
- **Permanent bundle prefix** `com.johnivanov.ankibully` is tied to a personal
  name; fine for a personal developer account, permanent once shipped.
- **Development profile** expires 25 December 2027; development installs
  stop launching after that until rebuilt.
- **Apple's entitlement review** may ask for changes or a demo; the draft
  describes only what exists.
- **Android** is deferred indefinitely; nothing here depends on it.

## 7. Recommended order

1. Decide the name (§6) and approve the entitlement request (§5.2.1).
2. While Apple reviews: the engineering items in §5.1, plus R1–R3 on your
   iPhone with the current development build (15–20 minutes).
3. Once granted: distribution certificate and profiles, upload, internal
   TestFlight, then the checklist on the TestFlight build (R4).
4. Desktop option A for yourself; then option B, R5–R8 and §5.5 before
   inviting external testers.
