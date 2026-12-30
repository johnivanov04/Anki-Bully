# TestFlight: archive, limited beta and the verification gate

Phase 8A plan, updated for the Card Bully 0.4.0 beta in Phase 8B. **Nothing has
been uploaded.** Each step that changes the Apple
account or reaches other people is marked **(owner)** and needs the owner's go-ahead.

## 1. Preconditions

| # | Item | Status (29 December 2026, Phase 8B) |
|---|---|---|
| P1 | Family Controls (Distribution) on both identifiers | Requests ready, not submitted: [../ENTITLEMENT-REQUEST.md](../ENTITLEMENT-REQUEST.md) **(owner submits)** |
| P2 | Public name | **Done:** Card Bully ([NAMING.md](NAMING.md)); App Store Connect confirms availability when the record is created (P6) |
| P3 | App icon | **Done:** concept A, "The Glare" (`Resources/Assets.xcassets`; `archive.sh` refuses an archive without it) |
| P4 | Privacy policy and support pages online | Final in `site/`, not published (§7) **(owner approves publishing)** |
| P5 | `ITSAppUsesNonExemptEncryption = NO` | **Done** ([APP-STORE.md §4](APP-STORE.md)); `archive.sh` checks it |
| P6 | App Store Connect record | Not created **(owner)** |
| P7 | Apple Distribution certificate | Not created; Xcode creates it on the first export **(owner)** |
| P8 | Independent physical-device verification of reminders | Not performed (§4) |
| P9 | Strict focus off in the beta | **Done:** compiled out (`Shared/Core/Features.swift`); `archive.sh` refuses a build with it |

## 2. Reproducible Release archive

```sh
git status                    # clean: the archive refuses uncommitted mobile/ios changes
ANKIBULLY_TEAM_ID=<team id> mobile/ios/archive.sh <build number>            # archive + checks
ANKIBULLY_TEAM_ID=<team id> mobile/ios/archive.sh <build number> --export   # + local .ipa (needs P1, P7)
```

- The build number must increase with every upload (1, 2, 3 …); the version is
  `MARKETING_VERSION` in `project.yml`: **0.4.0**, matching the desktop beta
  0.4.0b1 (App Store versions can't carry "b1"; every TestFlight build is a beta).
- The script regenerates the project with the permanent prefix
  `com.johnivanov.ankibully`, builds from clean, checks both bundles' entitlements
  (Family Controls, App Group, keychain group), the icon, the export-compliance key,
  that strict focus is compiled out and that no debug-only code (demo scenes, fakes)
  is inside, and writes `build/archive/<name>/MANIFEST.txt`: commit, Xcode and SDK
  versions, and SHA-256 of both executables with their signatures removed.
- **Measured (Phase 8A):** two consecutive clean archives of the same commit with
  Xcode 26.2 produced byte-identical unsigned executables for the app and the
  extension. Signatures differ (they include timestamps), so compare the manifest's
  hashes, not the signed files.
- `--export` uses `ExportOptions.plist` (method `app-store-connect`, destination
  `export`): it writes an `.ipa` locally and uploads nothing. Upload separately with
  Xcode's Organizer or Transporter **(owner)**.
- After P1, check the exported app: `security cms -D -i
  Payload/AnkiBully.app/embedded.mobileprovision` and the extension's profile must
  both list `com.apple.developer.family-controls`.

## 3. The desktop package testers need

The iPhone app works only with the add-on's phone companion, which is on
`feature/mobile-companion` and not in any published add-on.

```sh
python3 tools/package_addon.py                  # dist/anki_bully-<version>.ankiaddon
python3 tools/package_addon.py --check dist/anki_bully-*.ankiaddon
```

**Verified (Phase 8A, and now a regression test,
`test_the_phone_companion_ships_but_no_phone_app_or_tooling`):** the package
contains the companion listener and pairing (`core/companion_hub.py`,
`core/companion_pairing.py`, `core/companion_protocol.py`,
`integration/companion.py`, `integration/companion_link.py`, the vendored
`qrcodegen.py`) and excludes the iPhone app's sources, prototypes, spikes, tools,
tests, docs, user data (settings, analytics, timings, the pairing key) and every
recording. The companion is off by default and the voice is the system voice; the
add-on's natural voice ships no recordings until Resemble AI's permission is
confirmed (`APPROVED_VOICES` is empty, tested). Builds are reproducible.

**Version: 0.4.0b1** (Phase 8B), in `pyproject.toml`, `anki_bully/__init__.py` and
`anki_bully/manifest.json` (a test keeps them in sync); `main` stays 0.3.0. It's a
valid PEP 440 pre-release and the packager accepts it: the tester file is
`dist/anki_bully-0.4.0b1.ankiaddon`. Card Bully 0.4.0 speaks protocol v1, which this
add-on accepts (`core/companion_protocol.py`); `mobile/ios/Tools/desktop_interop.py` checks the
app's own client code against this add-on's real listener.

Send testers the `.ankiaddon` file and the support page (`site/support/`).

## 4. Verification gate before anyone else installs it

The Phase 7.1 checks the owner performed covered pairing, authorization, the app
picker and unpairing. **The production app has not yet been seen delivering
reminders on a real iPhone** (the 6B.1 spike app did, on the owner's iPhone).
Strict focus is out of this beta (P9), so blocking clean-up is no longer part of
the gate. So:

**Rule: no tester outside the verification step gets a build until V1–V3 below
pass on a TestFlight build, on an iPhone other than the owner's, run by someone
other than the owner.**

The verifier is one or two trusted people added as **internal testers** (App Store
Connect users on the team, no Beta App Review) who know the build is unverified.
They need Anki 25.07+ with the tester package (§3), the same Wi-Fi, and about 20
minutes, most of it waiting.

| # | Check | Pass when |
|---|---|---|
| V1 | Pair (QR), then Anki → Study Now, start a 15-min session on the iPhone, set Auto-Lock to Never, open a chosen app and leave it for 3½ minutes | Anki shows reminders at about 10 s, 30 s, 1, 2 and 3 min of use (or fewer if Anki's cooldown merges them), none twice |
| V2 | Same session: tap Stop | Session ends at once; Anki shows the phone as paused |
| V3 | Take a break in Anki, use a chosen app 1 min, end the break, use it 1 more min | No reminder during the break; reminders resume after it; the one from the break never arrives |
| V4 (optional) | Home screen and Settings | No blocking controls anywhere (strict focus is out of this build) |
| V8 (optional) | VoiceOver on, largest text, dark mode: walk through Home and Settings | Everything readable and announced |

What to send back: pass or fail per row, iPhone model and iOS version, and the
time of each reminder on the computer. The add-on's log has the exact times: Tools
→ Add-ons → Anki Bully → View Files → `../../logs/addons/anki_bully/` (lines
"Phone usage reached …" and "Intervention for …"). No pairing codes or QR screenshots.

**Record the results** in `mobile/ios/README.md` (Phase 7.1 results) with the
verifier's device and date. Rows not run stay "not performed".

### Strict focus is off in this beta (Phase 8B, implemented)

Blocking clean-up couldn't be verified on a device, so the 0.4.0 beta ships
**without strict focus**. It's a compile-time switch (`Features.strictFocus`, off
unless the `ANKIBULLY_STRICT_FOCUS` compilation condition is set), not a hidden
button: the controller refuses to start a block, the scheduler refuses to schedule
one and the shield store refuses to raise shields, so no path in the app or the
extension can block an app. Clean-up is always compiled in: a block left by an earlier
development build is shown with **Stop blocking**, ends at its scheduled time (the
extension), and is cleared when expired or when Screen Time access is off
(reconciliation). Unit tests cover each of these (`StrictFocusOffTests`), and a build
with the switch on still compiles. To bring strict focus back later: set the
condition in `project.yml`, run V4–V7 of the Phase 8A plan (blocking, Stop, expiry
after a restart, revoking access) on a device, and update the privacy policy first.

## 5. Limited beta

| Stage | Who | Gate |
|---|---|---|
| 0 | Owner, development build | Done in Phase 7.1 (partial; see README) |
| 1 | 1–2 internal testers (verifiers) | P1–P7, a TestFlight build; runs §4 |
| 2 | Up to ~20 external testers by email invitation (not a public link) | §4 passed; Beta App Review approved; privacy policy online; What to Test from [APP-STORE.md §6](APP-STORE.md) |
| 3 | Public TestFlight link, then App Store | Phase 9, after Windows and Linux desktop acceptance of the companion |

TestFlight builds expire after 90 days. External testing needs Beta App Review for
the first build of each version.

## 6. App Review's screen recording

App Review can't test accountability without a computer. A 60–90 s recording helps:
the pairing window on the computer, scanning, the six digits on both screens,
starting a session, opening a chosen app, and the reminder on the computer. The
verifier in §4 can record it during V1 (iPhone screen recording plus a phone video of
the computer). Host it unlisted and put the link in the review notes. Never show a
pairing QR code that's still valid.

## 7. Publishing the privacy and support pages **(owner)**

`site/` holds three static pages and the icon (no scripts, fonts or trackers). GitHub Pages
serves a branch's root or `/docs`, so publish from a dedicated branch, leaving
`main` untouched:

```sh
git subtree split --prefix site -b gh-pages      # a branch holding only site/
git push origin gh-pages
gh api -X POST repos/johnivanov04/Anki-Bully/pages -f 'source[branch]=gh-pages' -f 'source[path]=/'
# then: https://johnivanov04.github.io/Anki-Bully/privacy/ (allow a few minutes)
```

Update after edits with the same `subtree split` and push.
