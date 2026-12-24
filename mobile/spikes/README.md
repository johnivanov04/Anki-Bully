# Phase 6B device spikes (development only)

Minimal native clients and scripts used to check, on real platforms, what
the Phase 6A design assumed. None of this is part of the add-on, none of it
is packaged, and none of it is a product: the screens are plain on purpose.
Results are in [docs/MOBILE-6B.md](../../docs/MOBILE-6B.md).

| Folder | What it is |
|---|---|
| `interop_harness.py` | Plays the desktop's part of the interop script against any client; optional relay records the TLS handshake from the wire, tampers with a record, or a fake desktop impersonates the real one. |
| `apple/Shared/` | Network.framework TLS-PSK link and the interop script (Swift), shared by the macOS CLI and the iOS app. |
| `apple/cli/` | macOS command-line client. |
| `apple/ios/` | iOS connectivity app, built and signed without an Xcode project (`build_link_app.sh`), and `run_on_device.py` to drive it through `devicectl`. |
| `apple/screentime/` | iOS Screen Time spike: app + DeviceActivityMonitor extension (`project.yml` for XcodeGen). |
| `android/` | Kotlin app: the same interop script, plus usage-access monitoring in a `connectedDevice` foreground service; `run_on_emulator.py` and `detection_run.py` drive it over adb. |
| `desktop/` | The prototype listener inside a real, isolated, headless Anki. |

The desktop side of every run is `mobile/prototype/spike_server.py`.

## Running them

All commands from the repository root. Python is 3.13 (`uv run -p 3.13 --no-project`).

**macOS client (no phone needed):**
```bash
swiftc -O mobile/spikes/apple/Shared/*.swift mobile/spikes/apple/cli/main.swift -o /tmp/companion-cli
uv run -p 3.13 --no-project python mobile/spikes/interop_harness.py \
    --client "/tmp/companion-cli {uri} ecdhe-psk-chacha" --relay 47812 --out /tmp/interop-mac
```
Add `--tamper 1` (one flipped bit) or `--impersonate` (a desktop that knows no keys); both must fail.

**Android emulator:** build with Gradle 8.14 and JDK 17 (`gradle assembleDebug` in
`mobile/spikes/android`; TLS-PSK through Bouncy Castle since 6B.1, so the first build
downloads `bctls-jdk18on`; `assembleRelease` exists only to measure the R8 size), `adb install -r -g app-debug.apk`, then
```bash
ADB=adb uv run -p 3.13 --no-project python mobile/spikes/interop_harness.py --host 127.0.0.1 \
    --client "python3 mobile/spikes/android/run_on_emulator.py emulator-5554 {uri}" \
    --relay 47812 --out /tmp/interop-android
ADB=adb uv run -p 3.13 --no-project python mobile/spikes/android/detection_run.py emulator-5554 /tmp/detect
# ONLY=network ...   just pairing, the network outage, force-stop, session end and lease expiry
```

**Listener inside isolated, headless Anki** (macOS or Linux; any Python with `aqt`
installed, never your own Anki data: the isolation guard creates `<out>/base`):
```bash
sh mobile/spikes/desktop/run_listener_in_anki.sh <python> <its site-packages> /tmp/listener \
    sh -c '"$0" "$1" ecdhe-psk-chacha' /tmp/companion-cli
```
Expect `[listener] 10 passed, 0 failed` and the client's `SUMMARY 14/14`.

Any OS, Windows included, with the outside Python client instead of Swift (this is
what `.github/workflows/mobile-spike.yml` runs on Windows runners):
```bash
python mobile/spikes/desktop/run_listener_ci.py <site-packages with aqt> /tmp/listener-ci
```
Expect `[listener] 10 passed, 0 failed` and `SUMMARY 12/12`. For a phone on Windows,
run `run_listener_in_anki.py` directly and the client from another machine with the
URI written to `<out>/base/offer.txt`, then create `<out>/base/client.done`; allow the
Defender firewall prompt for private networks only and note what it asked.

## Tests that need a person (not performed in Phase 6B)

### A. iPhone connectivity (local-network permission)
The app is signed with a wildcard development profile (no special capability).
1. Mac and iPhone on the same Wi-Fi; iPhone unlocked; Developer Mode on.
2. Build and install:
   ```bash
   SPIKE_TEAM_ID=<team> SPIKE_SIGN_IDENTITY="<Apple Development identity>" \
   SPIKE_PROFILE=<wildcard development .mobileprovision> SPIKE_DEVICE=<devicectl id> \
   sh mobile/spikes/apple/ios/build_link_app.sh /tmp/ios-link
   ```
3. Run the harness with the device as client (use the Mac's Wi-Fi address, not 127.0.0.1):
   ```bash
   uv run -p 3.13 --no-project python mobile/spikes/interop_harness.py \
       --client "python3 mobile/spikes/apple/ios/run_on_device.py <devicectl id> {uri}" \
       --relay 47812 --out /tmp/interop-ios --timeout 290
   ```
4. When iOS asks **"AB Link Spike" would like to find and connect to devices on your
   local network**, tap **Allow** (the first run waits up to 3 minutes). Expect
   `SUMMARY 14/14`. Note how long the prompt took and whether the run completed.
5. Afterwards, in Settings → Privacy & Security → Local Network, turn the app off,
   run step 3 again and confirm it reports waiting, never connected.
6. Delete the app when done.

### B. iPhone Screen Time (Family Controls; performed with the user in 6B and 6B.1)
Needs the team's account to have accepted Apple's current Program License Agreement.
Automatic signing registers `dev.ankibully.spike.screentime`, `.monitor`, the app
group `group.dev.ankibully.spike` and the Keychain group
`<team>.dev.ankibully.spike.shared` with Family Controls (Development).
1. Generate, build and install:
   ```bash
   SPIKE_OUT=/tmp/st SPIKE_TEAM_ID=<team> xcodegen generate \
       --spec mobile/spikes/apple/screentime/project.yml --project /tmp/st
   xcodebuild -project /tmp/st/ScreenTimeSpike.xcodeproj -scheme ScreenTimeSpike \
       -derivedDataPath /tmp/st/dd -allowProvisioningUpdates -destination 'generic/platform=iOS' build
   xcrun devicectl device install app --device <id> /tmp/st/dd/Build/Products/Debug-iphoneos/ScreenTimeSpike.app
   ```
2. Desktop: `tail -f cmds.txt | python mobile/prototype/spike_server.py --host <Mac Wi-Fi
   address> --auto-confirm --credentials-file creds.json`; write `study`, then `pair`
   into `cmds.txt`, and open the printed URI in the app:
   `xcrun devicectl device process launch --device <id> --terminate-existing
   --payload-url "<uri>" dev.ankibully.spike.screentime`. Allow local-network access
   when asked (the extension can't ask; without it every report fails).
3. In the app: **1. Authorize**, **2. Choose distracting apps** (individual apps).
4. **A** (accountability) or **B** (with blocking) starts a schedule of the chosen
   length (15–60 min) with thresholds 10/30/60/120/180 s; **C** blocks for 15 min
   without the desktop; **STOP** clears everything. Effects show in the chosen apps,
   not in the spike app.
5. Desktop commands during a session: `break`, `study`, `idle`; restart the server
   with the same `--credentials-file` to test a desktop restart.
6. Probes: **P1** (event count and shortest schedule), **P2** (re-arm from the
   extension), **P3** (how long the extension keeps running after the next callback).

What was run and the results: docs/MOBILE-6B.md §3.2 and §9.1–9.3.

Copy the log off the phone:
`xcrun devicectl device copy from --device <id> --domain-type appGroupDataContainer
--domain-identifier group.dev.ankibully.spike --source screentime.log --destination /tmp/`.

### C. Android on a physical phone
The emulator runs everything in `detection_run.py`, but not real radio, OEM battery
management or battery drain. On one Pixel and one Samsung (or Xiaomi):
1. Enable developer options and USB debugging; `adb install -r -g app-debug.apk`.
2. Phone and Mac on the same Wi-Fi. Run `detection_run.py` with the Mac's Wi-Fi
   address instead of 10.0.2.2 (edit `uri.replace(...)` to keep `h=`), or pair
   manually from the app screen.
3. Battery: `adb shell dumpsys batterystats --reset`, unplug, study for 60 minutes
   with monitoring on (normal use), then `adb shell dumpsys batterystats
   dev.ankibully.spike` and note *Estimated power use* and wakeups.
4. Leave the phone locked for 30 minutes during a session and check the desktop
   log: `dormant` with no `link_lost`, or the time the link was lost.
5. Check the OEM battery settings (Samsung "Sleeping apps", Xiaomi "Autostart"/
   "Battery saver") with the default settings, and record whether monitoring survived.
