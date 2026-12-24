# Mobile companion: Phase 6B feasibility spikes (results)

Status: **spikes only.** Nothing here is in the add-on; the code in
[`mobile/spikes/`](../mobile/spikes/) and [`mobile/prototype/`](../mobile/prototype/)
is development-only and never packaged. This records what was actually run
on 2026-12-23 (6B) and 2026-12-23/24 (6B.1, §9), so the Phase 6C decision rests on evidence. The design it
tests is [MOBILE.md](MOBILE.md).

Labels, as in MOBILE.md: **Measured** (run here, with the tool named),
**Documented** (official documentation), **Not performed** (needs a person or
hardware; exact steps in [mobile/spikes/README.md](../mobile/spikes/README.md)).

## 1. Summary

| Question | Answer |
|---|---|
| Does the TLS-PSK protocol work with real phone TLS stacks? | **Yes, measured.** Apple Network.framework (macOS 26.2 client; the same code runs on iOS) and Android's platform Conscrypt (Android 16 / API 36 emulator) both completed every check of the interop script against the prototype server: 14 of 14 each. |
| Which TLS? | **TLS 1.2 `TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256` on both phones.** Neither phone stack does TLS 1.3 with an external PSK. Forward secrecy confirmed on the wire: every handshake carries an X25519 ephemeral key. |
| Transport recommendation | **Keep TLS-PSK over local Wi-Fi.** No certificates, no new desktop dependency. Certificate pinning isn't needed. |
| Bugs the spikes found | Four, all fixed: the desktop accepted TLS session resumption (Apple's client resumes, and a resumed handshake hides which phone is connecting); on Linux a closed listener kept accepting for up to a second and couldn't be reopened at once; the Android app lost an open episode across a lease lapse; and the prototype phone simulator starved its own sender. |
| Android detection | **Works on an emulator** (§4): distraction reported within ~1 s after the 10 s grace, cleared in ~1 s, no false positives, screen-off → dormant, permission loss and link loss → unavailable, monitoring ends with the session or the lease. Physical-phone, OEM and battery-drain tests **not performed** (no Android phone here). |
| iPhone connectivity | **Yes, measured on an iPhone 17 Pro (iOS 26.6) over Wi-Fi:** 14/14 in three runs, each with fresh pairing credentials, after local-network access was allowed in Settings. Same TLS 1.2 ECDHE-PSK suite and X25519 key exchange as on macOS. |
| iPhone Screen Time | **Measured on the iPhone, with the user:** signing works after the agreement; thresholds as short as 10 s fire about 1–2 s late, also with the app closed; the extension reaches the desktop once the *app* holds local-network permission; shielding, revocation and deletion behave correctly (§3.2). No "stopped using it" signal exists. Distribution needs Apple's entitlement approval. |
| Desktop listener inside Anki | **Measured, 10/10 on macOS (Anki 25.7.5 and 26.9.4) and Linux (26.9.4)**, with the Swift client outside the process (§5), **and on Windows GitHub runners for both versions (6B.1, §9.5).** |
| 6B.1 additions | iPhone extension reports over full TLS-PSK (§9.1); cumulative thresholds 10/30/60/120/180 s and session safety, including strict-mode cleanup across a phone restart (§9.2–9.3); Android moved to Bouncy Castle's documented TLS-PSK API, 14/14 (§9.4). |
| QR library | Nayuki's `qrcodegen` 1.8.0: MIT, one 39 KB pure-Python file, stdlib only. The pairing URI is a version-5 code (37 × 37). |

**Go / no-go for 6C.** Go for desktop integration behind an off-by-default
setting, using TLS 1.2 ECDHE-PSK (plus TLS 1.3 psk_dhe_ke for completeness).
Before Phase 7 ships: an Android physical-device run (§4.3) and a decision
on the Android PSK hook (§2.4). On iPhone, Screen Time notifications and
blocking are both feasible (§3.3); the product choice is yours.

## 2. Interoperability (Measured)

### 2.1 Method
`mobile/spikes/interop_harness.py` starts `mobile/prototype/spike_server.py`
on the Mac's Wi-Fi address, creates a pairing offer and runs a client
through the same script on every platform. A relay between phone and
desktop records the plaintext handshake from the wire, can flip one bit in
an encrypted record (`--tamper`), and the server can run as a fake desktop
that knows no keys (`--impersonate`).

The script (14 checks): a wrong pairing key fails and doesn't use up the
offer; pairing; the confirmation code; device-key connection; welcome with
acknowledgements; study session with a lease; a distraction; the same
event replayed; an event with another session's token; reconnecting keeps
acknowledgements; 20 round trips; desktop revocation closes the live
connection; the revoked key fails; the used pairing code fails. The server
log is checked separately: exactly one distraction signal (the replay and
the wrong-session event are acknowledged but ignored).

### 2.2 Results

| | Apple Network.framework (macOS 26.2, Swift 6.2; iPhone: iOS 26.6) | Android platform TLS (Android 16, API 36, emulator) |
|---|---|---|
| Interop script | **14/14**, four runs on macOS; **14/14**, three runs on the iPhone | **14/14** |
| Negotiated | TLS 1.2, `TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256` | same |
| ClientHello offers | `ECDHE_PSK_CHACHA20` plus plain-PSK suites (`PSK_WITH_AES_128/256_GCM`, `PSK_WITH_AES_128/256_CBC`) | `ECDHE_PSK_CHACHA20` only |
| Forward secrecy (wire) | ServerKeyExchange with X25519, 32-byte ephemeral key, every connection | same |
| Handshake time (LAN / emulator NAT) | 1.2–2.9 ms | 46 ms (first ever: ~500 ms, class loading) |
| Round trip, median / max of 20 | 0.7–1.4 ms / 2.6 ms | 1.3 ms / 1.9 ms |
| Wrong pairing key | fails: `errSSLPeerBadRecordMac` (-9820) | fails: `SSLHandshakeException` |
| Revoked device / used code | fails: `errSSLUnknownPSKIdentity` (-9864) | fails: `SSLHandshakeException` |
| Desktop revocation of a live link | `bye(unpaired)` then closed, ~100 ms after the trigger | same |
| One bit flipped in the first encrypted record | connection killed (bad MAC), pairing never completes, nothing stored | same |
| Fake desktop without the keys | handshake fails; the phone sends no data | same |

**Apple, configurations probed** (one fresh offer each):
- Default PSK configuration: offers **only plain-PSK suites** (no forward
  secrecy); the server refuses them (handshake_failure). Apps **must**
  append `0xCCAC` explicitly. `tls_ciphersuite_t` has no named PSK cases,
  but `tls_ciphersuite_t(rawValue: 0xCCAC)` is accepted by the supported
  `sec_protocol_options_append_tls_ciphersuite` (measured).
- TLS 1.3 only: fails before sending a ClientHello (`errSSLHandshakeFail`):
  Network.framework doesn't do TLS 1.3 with an external PSK.
- Plain PSK: refused by the server, as designed.

**Android:** `android.net.PskKeyManager` (API 24, deprecated in API 29) is
**not in the public API-36 SDK** (compile error). The platform Conscrypt
still accepts any `KeyManager` with the six PSK methods ("duck-typed",
Conscrypt's `DuckTypedPSKKeyManager`), and that is what the measured run
uses. See §2.4.

### 2.3 Bugs found and fixed

1. **TLS session resumption (desktop, security-relevant).** Apple's client
   resumed the pairing session when it reconnected with the device key. A
   resumed TLS 1.2 handshake skips the PSK callback, so the server can't
   tell which phone is connecting; it hung up (fail-safe, but every
   reconnect would fail). Python has no way to turn resumption off without
   setting context properties, which recurse inside Anki (MOBILE.md §5.3).
   **Fix:** a fresh server `SSLContext` per connection (no session cache,
   no ticket keys to resume from). Regression test:
   `test_a_resumed_tls_session_still_identifies_the_phone` (fails on the old
   code). Note that OpenSSL reports `session_reused` as true for every TLS
   1.3 external-PSK handshake, so that flag can't be used as a check.
2. **Rate limit hit by the test client.** 21 frames in under a second closed
   the connection (`MAX_FRAMES_PER_SECOND = 20`): the limit worked. The
   clients now pace latency samples; real phones send far less.
3. **Simulator lock starvation (prototype only).** The simulated phone's
   read loop retook its lock immediately, delaying sends by up to 8 s.
   Fixed (pause outside the lock).

### 2.4 Android PSK hook (superseded in 6B.1: Bouncy Castle, §9.4)
The duck-typed key manager works on the current platform Conscrypt but is a
compatibility path rather than a documented Android API. Options:

| Option | Cost | Risk |
|---|---|---|
| Platform Conscrypt, duck-typed (measured) | none | Google could remove it; no public guarantee. |
| Bundle Conscrypt (`org.conscrypt:conscrypt-android`, Apache-2.0) | a few MB of native libraries per ABI | maintained by Google; exposes PSK directly. Not measured. |
| Bouncy Castle TLS (MIT-style licence) | ~several MB, pure Java | external PSK documented upstream. Not measured. |

Recommendation: ship with the platform path, and have Phase 7 add a
start-up self-test (like the desktop's) that reports *unsupported* instead
of failing silently; keep bundling Conscrypt as the fallback.

## 3. iPhone

### 3.1 Connectivity (measured on an iPhone)
- `mobile/spikes/apple/ios/`: the same `CompanionLink.swift` and interop
  script, in a SwiftUI shell, built with `swiftc`, signed with the team's
  wildcard development profile (no special capability) and installed on an
  iPhone 17 Pro (iOS 26.6) with `devicectl`.
- First attempt: iOS held the connection with `Network is down` (POSIX 50)
  while local-network permission was pending, and the prompt was then
  denied by accident. **After allowing it in Settings → Privacy & Security
  → Local Network, the app connected at once** (the local network was
  reported reachable within 0.1 s).
- **Results (Wi-Fi, iPhone to Mac through the recording relay):** 14/14 in
  three runs, each pairing afresh. TLS 1.2
  `TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256`; an X25519 ephemeral key in
  every handshake (6 of 6 on the wire); handshakes 36–186 ms; 20 round trips
  median 12–69 ms, max 82–153 ms (Wi-Fi, phone awake, app in front);
  desktop revocation closed the live link in 109–147 ms; the revoked key and
  the used pairing code fail with `errSSLUnknownPSKIdentity`; the wrong
  pairing key fails with `errSSLPeerBadRecordMac`; exactly one distraction
  signal per run (the replay and the wrong-session event were ignored).
- **Harness race found (test tooling only):** in one run the iPhone
  reconnected with its new key 60 ms after pairing, before the harness had
  started the study session, so the listener was closed and the connection
  was reset. That is the designed behaviour (the listener is open only
  while pairing or studying; a real phone retries). The harness now starts
  the session before pairing.
- **Denied permission:** iOS doesn't ask again; the app must explain that
  local-network access is off and send the user to Settings (Phase 8).
- **Not measured:** behaviour with the app in the background or the phone
  locked (mode 3 below).

### 3.2 Screen Time (measured on an iPhone, with the user)
`mobile/spikes/apple/screentime/`: an app (authorisation, the
`FamilyActivityPicker`, sessions with usage thresholds, shielding,
stop-and-clear, a one-off local-network check) and a `DeviceActivityMonitor`
extension that logs each callback and opens a TCP connection to the
desktop. Run on the iPhone 17 Pro (iOS 26.6) with the user doing the
taps; callback times from the shared log (iPhone and Mac clocks agreed to
within a second), connections confirmed by a listener on the Mac.

**Signing (measured):** after the Program License Agreement was accepted,
Xcode's automatic signing registered both bundle ids and the app group and
issued development profiles; both the app and the extension are signed with
`com.apple.developer.family-controls` (development). Distribution still
needs Apple's approval of the Family Controls entitlement (Documented,
MOBILE.md §4).

| Test | Result |
|---|---|
| Individual authorisation | Face ID / passcode sheet; `approved`. The app sees only opaque tokens for the 4 apps chosen in the picker. |
| Thresholds 1/2/3/5 min, continuous use | each fired once; spacing between callbacks matched the thresholds to ±0.1 s; ~2–7 s after the threshold (≤ 11.6 s) |
| Thresholds 10/20/30/45 s | all fired, ~1–2 s after the threshold (jitter ±2.5 s). **10 s works.** |
| Use spread across locks | use adds up across unlocks; locked time doesn't count (30 s of use over 73 s of wall time fired the 30 s threshold) |
| Main app swiped away | thresholds still fire on time |
| Extension network, app never granted local-network access | **fails:** `Network is down` (POSIX 50); the extension can't show the prompt |
| Extension network after the **app** connected once and the user tapped *Allow* | **works**, with the app closed: TCP to the Mac ready in 0.015–0.12 s after every callback (9 of 9) |
| Starting a new session | ends the previous one (`intervalDidEnd`, then `intervalDidStart`) |
| Shielding | "Restricted" system screen on a chosen app at once; *Unblock* restores it at once |
| Revoking access in Settings | shield removed at once; status `notDetermined`; the extension got `intervalDidEnd` immediately and no thresholds fired afterwards |
| Deleting the app while shielding | shield removed |

**What Screen Time can't tell us (Documented and consistent with the
runs):** there is no "stopped using it" event, so `cleared` is unavailable
on iPhone; each threshold fires once per session interval, so repeated
alerts need several thresholds or restarting the interval (not tested:
whether the extension may restart monitoring itself); a revocation looks
like an ordinary `intervalDidEnd` unless the extension checks the
authorisation status. The extension's TLS-PSK handshake (as opposed to
TCP) and its memory limit were not tested.

### 3.3 The three iPhone modes, as far as evidence goes

| Mode | What 6B established | Open |
|---|---|---|
| 1. Screen Time notifications | **Feasible:** cumulative-use thresholds down to 10 s, callbacks ~1–2 s late, and the extension can reach the desktop with the app closed once the app holds local-network permission | TLS from the extension (memory limit); re-arming after a threshold; no `cleared`; App Store approval of the entitlement |
| 2. Block chosen apps during a session (shielding) | **Works:** applies and lifts at once; revocation and deletion remove it | Ending it when the desktop disappears (a schedule end time acts as the lease: the session interval ends on its own) |
| 3. Foreground companion | TLS-PSK works on the iPhone itself (§3.1), once local-network access is allowed | What iOS does to the connection when the app is backgrounded or the phone locks |

Locking the phone, losing the connection and suspension are never treated
as distraction in any mode: the protocol has no way to say so (they map to
`dormant` or `unavailable`).

## 4. Android detection (Measured on an emulator)

### 4.1 Method
`mobile/spikes/android/detection_run.py` drives the spike app on an Android
16 (API 36, Google APIs, arm64) emulator over adb, against the spike server
on the Mac, and times each signal on the Mac's clock. Settings is the one
selected app; the grace period is 10 s. Usage access is granted with
`appops` (standing in for the user's switch in Settings), and Doze, screen,
network and process death are forced with `dumpsys deviceidle`, key events,
`svc` and `am force-stop`. The app logs no app names: it compares each
foreground package with the selection and keeps one boolean.

An emulator is realistic for the app's logic and for Android's own
policies (permissions, foreground-service rules, Doze), **not** for radio
behaviour, OEM battery managers or battery drain.

### 4.2 Results (two runs: all steps, then the outage and lease steps again after a fix)

| Step | Result |
|---|---|
| Usage access at install | not granted (`appops` default) |
| Before the user arms monitoring | desktop says "studying", the phone stays silent and starts no service: the desktop **can't** start monitoring |
| User arms it in the app | foreground service (`connectedDevice`) starts; `active` reported |
| Selected app ≥ 10 s | `distraction` 0.05–1.05 s after the grace period (3 of 3), dated from the start of phone use |
| Leaving it | `cleared` in 1.0 s (3 of 3) |
| Selected app 6 s (under grace) | nothing |
| Other app 20 s | nothing (no false positive) |
| Screen off during use | `cleared` (`screen_off`) and `dormant` in 0.6 s |
| Screen on | `active` within the wake-up |
| Usage access withdrawn | `unavailable` (`permission_revoked`) in 0.8 s; restored → `active` |
| CPU while armed, idle, 60 s | 0.17 % of one core (1 s loop) |
| Doze (forced deep idle, 151 s) | no signals, connection kept (heartbeats got through), `active` after waking |
| Wi-Fi and data off for 70 s, selected app used offline | desktop: `unavailable` (`link_lost`) after 43–45 s; never "focused" |
| Network back | reconnect in 1–3 s; the offline distraction arrives (43 s old, under the 60 s staleness limit), then `cleared` |
| App force-stopped | desktop: `link_lost` after 38–39 s; the service is **not** restarted (`START_NOT_STICKY`) |
| Desktop ends the session | the phone stops monitoring and its service at once |
| Desktop killed without a word | the phone stops monitoring when its lease runs out: 45.3 s |

**Bug found and fixed (spike app):** in the first run, a distraction that
began offline stayed open on the desktop after the reconnect. The phone's
lease had lapsed during the outage, and "monitoring off" forgot the open
episode, so `cleared` was never sent. Now a lease lapse inside a session
keeps the open episode and the usage-query position; when the lease
returns, the first query catches up and closes it. The rerun confirmed
`cleared` right after the reconnect. The query covers the lapse only to
learn what's in front now; nothing from that time is reported except the
closing `cleared`.

**Lock state (measured):** `UserManager.isUserUnlocked` stayed true through
every screen-off: it means "unlocked once since boot", not "screen on".
Screen state comes from `PowerManager.isInteractive` and the
`SCREEN_OFF`/`SCREEN_ON`/`USER_PRESENT` broadcasts. The emulator has no
lock-screen PIN, so `isKeyguardLocked` stayed false; keyguard behaviour
needs a physical phone.

**Foreground service (measured on API 36):** the `connectedDevice` type
started from the visible activity with `FOREGROUND_SERVICE_CONNECTED_DEVICE`
and `CHANGE_NETWORK_STATE` as its prerequisite. It can't be started from
the background, which is why the user arms each session on the phone
(§7.9). Whether Google Play accepts this type for a Wi-Fi link to the
user's own computer is a policy review question (Documented, MOBILE.md §2),
not something a spike can settle.

### 4.3 Not performed (needs a physical phone)
Battery drain (`batterystats` over a 30-minute session), real Wi-Fi drops
and roaming, OEM battery managers (Samsung, Xiaomi), a locked keyguard, and
Doze entered naturally rather than forced. Steps: README §C.

## 5. Desktop listener

Measured with `mobile/spikes/desktop/run_listener_in_anki.py`: the
prototype listener inside a real, headless Anki started through the
isolation guard (throwaway data folder, no messaging), with the Swift
client connecting from outside the process.

| | macOS 26.2, Anki 25.7.5 | macOS 26.2, Anki 26.9.4 | Linux (Ubuntu 24.04 container, arm64), Anki 26.9.4 |
|---|---|---|---|
| Anki's `ssl` patch present | yes (pip's vendored truststore) | yes (truststore) | yes (truststore) |
| Listener closed until pairing or study | yes | yes | yes |
| Outside client: pairing, device link, signals (14/14) | yes, over the Wi-Fi address | yes | yes, through Docker's port mapping |
| Negotiated | TLS 1.2 ECDHE-PSK-CHACHA20 | same | same |
| Break closes the listener; study reopens it on the same port | yes | yes | yes, **after a fix** (below) |
| Port already in use | reported as `ListenerError`, nothing raised into Anki | same | same |
| Stop closes the port | yes | yes | yes |
| IPv6 (`::1`) pairing | yes (TLS 1.3 psk_dhe_ke with the Python phone) | yes | yes |
| Worst Qt timer delay while serving | 4 ms | 27 ms | 9 ms |
| Listener checks | 10/10 | 10/10 | 10/10 |

**Bug found and fixed (Linux):** closing a listening socket while its accept
thread waits on it doesn't stop it listening on Linux until that wait ends
(up to the 1 s poll). For that moment a "closed" listener still accepted
connections, and reopening the same port failed with "address in use",
which stopped the first Linux run silently. The server now calls
`shutdown()` before `close()`, which stops listening at once on Linux
(macOS refuses `shutdown()` on a listening socket, but its `close()` is
already immediate). Regression test: `test_a_closed_listener_stops_listening_at_once`
(fails 6 of 6 on Linux with the old code; the full prototype suite then
passed 10 runs in a row on Linux). The driver now also reports an
exception as a failure instead of losing it in Anki's error handler.

**Not performed:**
- **Windows:** no Windows machine here. Steps in the README; the Linux bug
  above is the kind of difference that needs a real run.
- **Firewall prompts:** the Mac's application firewall is off, so no prompt
  appeared; on Windows the first listen normally raises a Defender dialog.
  Both need a person.
- **macOS local-network permission for Anki:** not observed. A process
  listening isn't covered by it; whether macOS asks when the phone connects
  needs a person with the firewall on.
- **Real network changes:** IP address changes, sleep and wake, guest or
  university Wi-Fi with client isolation (expected to block phone-to-desktop
  traffic entirely; it must show as `unavailable`).
- Unrelated to the listener: the fresh Linux profile's own Anki update check
  left a harmless `QMessageBox` error at exit.

## 6. Security and privacy findings
- **Authentication before parsing:** unknown or revoked identities, wrong
  keys and tampered records all fail inside TLS; no frame is parsed
  (measured on both phone stacks, §2.2).
- **Man in the middle:** an attacker without the PSK can neither complete
  a handshake as the desktop (impersonation) nor alter a record
  (tampering). Downgrade: Apple offers plain-PSK suites, but the server
  never selects them and the handshake transcript is authenticated by the
  PSK, so an attacker can't force them.
- **Forward secrecy:** X25519 ephemeral keys on every connection (wire).
- **Resumption:** turned off by construction (§2.3).
- **Listener lifetime:** open only while pairing or studying, and closing it
  now really stops it listening at once on Linux too (§5).
- **No monitoring outside a session:** the desktop can't start the phone's
  monitoring (§4.2); a vanished desktop ends it by lease expiry (45 s), and
  ending the session stops the service at once.
- **Bounds:** connections (4), frame size (1 KiB), frames per second (20),
  handshake timeout (5 s), PSK identity length (64), silence (90 s), lease
  (45 s, renewed every 15 s, at most 600 s).
- **Unknown is never "focused":** permission loss, dormant, link loss and
  lease expiry each produce a distinct status; none produces `cleared`
  except the confirmed screen-off.
- **Privacy:** the Android app compares package names with the user's
  selection in memory and keeps one boolean; it logs no app names. The
  pairing code (QR or typed) and credentials never appear in logs. Spike
  credentials are stored in app-private preferences; production must wrap
  them with the Android Keystore / iOS Keychain.
- **Desktop credential storage:** unchanged from MOBILE.md §7: a per-profile
  file (the stdlib has no OS keychain). Acceptable for a key whose theft
  allows only fake "phone in use" events on the same network.

## 7. Updated architecture decisions
1. **Transport:** TLS 1.2 ECDHE-PSK-CHACHA20-POLY1305 for phones (both
   stacks), TLS 1.3 psk_dhe_ke also accepted. No certificates.
2. **Fresh server context per connection** (no resumption).
3. **Pairing secret 160 bits**, offer id derived from it, so the same
   secret works as a QR code or a typed code (8 groups of 4 base32
   characters) plus the desktop's address: the manual alternative to the
   camera. No PAKE needed: the typed code has full entropy.
4. **Listener only while pairing or studying** (approved decision 6),
   reopened on the same port; closed on break, session end, disable,
   profile change and shutdown.
5. **Leases:** every `study` frame carries a lease (45 s, renewed every
   15 s). A phone stops monitoring when the lease runs out, so a vanished
   desktop can't leave it monitoring, and an event from an old session is
   ignored by the session token.
6. **Dormant** (approved decision 4): confirmed screen-off ends a phone
   episode (`cleared`, reason `screen_off`) and is shown as idle, not
   unavailable, while the connection stays up.
7. **One phone per profile** (approved decision 5): pairing a new phone
   revokes the old one and closes its connection.
8. **Android selection:** the user selects *distracting* apps (approved
   decision 2), grace 10 s, configurable 1–30 s (capped below the 60 s
   staleness limit, since events are dated from the start of phone use).
9. **Monitoring is started on the phone by the user** each session (Android
   forbids starting a foreground service from the background); the desktop
   can only end it.
10. **QR:** vendor `qrcodegen.py` (MIT) in 6C, with its licence notice,
    rendered with Qt painting; record it as the one runtime exception.
11. **iPhone local network:** the iPhone app must connect to the desktop
    itself once (during pairing) so iOS asks for local-network access; its
    Screen Time extension can't ask and fails without it. A denied
    permission isn't asked again, so the app must detect it and point to
    Settings.
12. **iPhone sessions are Screen Time schedules** whose end time acts as the
    lease: if the desktop disappears, monitoring and any blocking still end
    on their own.

## 8. Blockers before Phase 6C (6B; superseded by §9.8)
1. **Decision (iPhone scope):** Screen Time notifications, blocking, or
   both (§3.3). Then: apply for the Family Controls distribution
   entitlement early (Apple reviews it), and test TLS from the extension
   and re-arming thresholds.
2. **Android hardware:** one Pixel and one Samsung or Xiaomi run (README §C)
   for battery, OEM background limits and real Wi-Fi; required before
   Phase 7, not before 6C.
3. **Windows listener run** (not performed at all) and the firewall and
   local-network prompts on all three systems, by a person (§5).
4. **Decision:** Android PSK hook (§2.4).
5. Phase 6C itself needs a narrow exception to the privacy test that bans
   `socket` and `ssl` in the add-on (MOBILE.md §9).

## 9. Phase 6B.1 results (transport hardening, session safety)

Run 2026-12-23/24. Same labels as above. iPhone tests were guided step by step
with the user on the iPhone 17 Pro (iOS 26.6), using the rebuilt Screen Time
spike (`mobile/spikes/apple/screentime/`), against `spike_server.py` on the Mac.

### 9.1 TLS from the DeviceActivity extension (measured)

The extension now pairs credentials through the **Keychain** (shared access group
`$(AppIdentifierPrefix)dev.ankibully.spike.shared`, `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`)
and opens the full device link per threshold: TLS, `hello`, `welcome`, `study`,
`usage`, `ack`, close. App-Group preferences hold only non-secret state (session
token, sequence counter, schedule end).

| | Result |
|---|---|
| Reports from the extension | 13 of 13 delivered when the desktop was listening; every one TLS 1.2 `TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256` |
| Handshake | 42–463 ms (median ≈ 60 ms) |
| Callback → acknowledged | 75–155 ms in the first session; 336–839 ms in the re-arm run |
| Extension memory | 2.1–3.4 MB resident, including the TLS connection |
| Run time after a callback | kept running ≥ 125 s with the phone locked (P3 probe; the probe's last line is missing, so iOS may have ended it at ≈ 126 s). A report needs < 1 s |
| Connection deadline | 5 s: with Wi-Fi off the attempt ended at 5011 ms, then the extension returned |
| Desktop closed (break, idle) | refused within 25–27 ms; the threshold is dropped, monitoring continues |
| Replay / wrong session | covered by the hub's per-(session, threshold) deduplication; re-armed repeats were acknowledged and dropped (§9.2) |
| Revocation from the desktop | the revoked key is refused at the handshake (as in §3.1); not repeated from the extension |

**Finding: authorization isn't readable in the extension.**
`AuthorizationCenter.shared.authorizationStatus` read `notDetermined` in every
extension callback while the app was authorized. The first build used it to report
"permission revoked" from `intervalDidEnd` and did so falsely. The extension no longer
reports revocation: iOS lifts shields itself on revocation (§3.2), and an iPhone's
monitoring is shown as `unconfirmed` anyway.

**Bug found and fixed (spike): a replaced schedule's late end wiped the new
session.** Starting a session while another is scheduled makes iOS send
`intervalDidEnd` for the old one *after* the app has stored the new session token;
the extension cleared the token (and, in strict mode, would have cleared the new
block). Now the app writes the schedule's end time before `startMonitoring`, and
`intervalDidEnd` acts only within 30 s of that time; ends caused by the app (new
schedule, Stop) are the app's to clean up. Measured afterwards: "1800 s before the
scheduled end … left alone", and the new session kept its token.

### 9.2 Cumulative thresholds (measured)

Session thresholds 10/30/60/120/180 s on three selected apps.

| Check | Result |
|---|---|
| Five thresholds, continuous use | All fired once, in order, at 32.7/52.6/79.8/142.6/201.5 s after the start; gaps 19.9/27.2/62.7/59.0 s for nominal 20/30/60/60 s, so ±3 s jitter. No premature callback relative to the use observed (the earliest, 10 s, came after a 15 s idle wait plus ≈ 10 s of use) |
| Use before the session | 40 s of use just before starting did **not** count: the 10 s threshold fired only after new use |
| Duplicates | none from iOS; the hub drops repeats per (session, `used_s`) anyway |
| Break | the desktop stops listening; the threshold reached during the break was refused and lost; after resuming, the next thresholds (30 s, 60 s) were reported. Defined behaviour: thresholds during a break are dropped, never delivered later |
| Desktop restart (new session token) | at the next threshold the extension connected, saw a different session and **stopped monitoring and cleared shields itself** (93 ms); no signal reached the new session |
| Desktop session ended (idle) | the listener is closed, so the extension can't learn it; monitoring continues harmlessly until the schedule ends (reports go nowhere). In strict mode this is why the schedule end is the real lease (§9.3) |
| Time on the shield screen | counts as use: 15 s looking at "Restricted" fired the 10 s threshold |
| Maximum thresholds | 1,000 events per schedule accepted at registration (whether all would fire: not measured) |
| Minimum schedule | 15 min; 1, 5, 10 and 14 min are refused with `intervalTooShort` |
| Re-arming from the extension | works 3 of 3: `startMonitoring` from the extension restarts the interval and iOS's count starts again from zero. Each re-arm also starts a new 15-min schedule, so it would stretch a block past the chosen session. Not recommended: the bounded five-threshold schedule covers 3 minutes of cumulative use per session |
| 30–60 min sessions | **Not performed** in full: sessions were started for 30 min but observed for ≈ 4 min |

### 9.3 Session end and blocking cleanup (measured)

| Situation | What happened |
|---|---|
| Scheduled end, strict mode, app swiped away, **phone restarted**, phone locked | Block survived the restart (correctly); at the planned end `intervalDidEnd` arrived 3 s late, the extension cleared the shields, Snapchat opened normally |
| Manual stop in the app | shields and monitoring cleared at once |
| Phone-local block (no desktop, 15 min) | applied at once; Stop lifted it |
| Desktop ends the session or disappears | **the phone isn't told** (no listener, no background code); the schedule end lifts the block |
| Revocation in Settings | (6B) shields lifted and monitoring ended at once |
| App deleted | (6B) shields removed |
| Wi-Fi loss | same as unreachable: 5 s deadline, monitoring continues until the schedule ends |

**Conclusion: desktop-controlled unblocking can't be guaranteed on iPhone.** The
desktop can't reach the phone between callbacks, and a blocked app produces no new
callbacks except through time on the shield screen. What *is* guaranteed (measured)
is that every block ends at the schedule's end, survives nothing longer than that, and
can be stopped by hand. So strict focus mode should be **started on the phone, with a
duration the user picks (≥ 15 min), lifted automatically at its end or by Stop**, and
never extended or renewed by the desktop. The desktop's session may end it earlier
only if the phone happens to call in (a threshold after the session changed).

### 9.4 Android: Bouncy Castle TLS-PSK (measured on the emulator)

The spike now uses Bouncy Castle's documented low-level TLS API
(`org.bouncycastle.tls`: `TlsClientProtocol`, `PSKTlsClient`, `BasicTlsPSKIdentity`,
`BcTlsCrypto`) instead of the platform Conscrypt's undocumented duck-typed key
manager. It offers exactly TLS 1.2 and `TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256`,
uses nothing of the platform TLS stack, no reflection and no hidden API.

| | Result (Android 16 / API 36 emulator) |
|---|---|
| Interop script | **14/14**: wrong key refused, pairing, device link, events, replay and wrong-session ignored, reconnect, 20 round trips (median 7.8 ms), revocation closes the live link (106 ms), revoked key and used code refused |
| Negotiated | TLS 1.2 ECDHE-PSK-CHACHA20-POLY1305; X25519 ephemeral key on 6 of 6 handshakes (relay capture) |
| Tampering | one flipped bit in the first application record → `bad_record_mac`, connection aborted |
| Fake desktop (knows no keys) | refused: `bad_record_mac` in the handshake |
| Service lifecycle (`detection_run.py`, ONLY=network) | 9/9: link lost at 43.0 s, reconnect 3.0 s with the offline episode delivered and closed, force-stop 37.8 s, session end stops the service, lease expiry 45.8 s |
| Version | `org.bouncycastle:bctls-jdk18on:1.87` (released 2026-11; pulls `bcprov` and `bcutil` 1.87) |
| Licence | Bouncy Castle Licence (MIT-style); one copy of `META-INF/LICENSE.md` kept in the APK; credit it in the app's notices |
| Size | debug APK 2.5 → 12.5 MB (unminified). Release with R8: 863 KB APK, of which Bouncy Castle is 616 KB of 693 KB dex; 444 KB download. **R8 is required** |
| Android versions | pure Java; runs on the spike's minimum (API 29) |
| Maintenance | frequent releases; it has had several security advisories a year recently, so Phase 7 needs Dependabot (or equivalent) on it and a rule to ship fixes promptly |

Recommendation: adopt Bouncy Castle for Phase 7. The duck-typed route is retired.

### 9.5 Windows listener (measured on GitHub Actions, not by a person)

Workflow `.github/workflows/mobile-spike.yml` (feature branch only): Python 3.13 with
`aqt[qt6]` pinned to each supported version, the prototype tests, then
`run_listener_ci.py`: the listener inside isolated, headless Anki, and
`python_client.py`, an outside phone client in a separate process pinned to the
phones' suite.

| Run 51534746894 (commit on `feature/mobile-companion`) | Anki 25.7.5 | Anki 26.9.4 |
|---|---|---|
| Prototype tests | 120/120 | 120/120 |
| Anki's `ssl` patch | pip's vendored truststore (via `pip_system_certs`) | truststore |
| Listener checks inside Anki | 10/10 | 10/10 |
| Outside client | 12/12 | 12/12 |
| Negotiated | TLS 1.2 ECDHE-PSK-CHACHA20-POLY1305 | same |
| Replay and wrong-session events | ignored (exactly one distraction signal) | same |
| Break closes / study reopens the same port at once | yes | yes |
| Port in use | `ListenerError`, nothing raised into Anki | same |
| Stop closes the port | `ConnectionRefusedError` | same |
| Connection limit (4) | surplus connection closed at once | same |
| Revocation closes the live connection | 31 ms and 60 ms (one per job) | |
| Worst Qt timer delay | 16 ms and 17 ms (one per job) | |

The first run (51534362136) failed 5 of 120 prototype tests on both versions: Windows
retries a refused TCP connect for about 2 s before reporting it, so a 2 s client
timeout ended as `TimeoutError`. That is client-side Windows behaviour, not a listener
defect (a phone connecting to a closed Windows listener is refused at once by the
phone's own stack); the tests now allow 10 s and still require "refused".

**Also found:** aqt 25.7.5 depends on `pip_system_certs`, whose `.pth` file replaces
`ssl.SSLContext` in *every* Python process of that environment, not only inside Anki.
Setting a context property the usual way then recurses (the MOBILE.md §5.3 problem);
the outside client sets `maximum_version` through `_ssl._SSLContext`'s own descriptor.
The desktop listener sets no properties, as before.

**Not performed (needs a person on Windows):** the Defender firewall prompt, a real
phone connecting over Wi-Fi, sleep and wake, network changes.

### 9.6 Platform event model

Recorded in [MOBILE.md §9.1](MOBILE.md): Android reports episodes (`distraction`,
`cleared`, `dormant`, `unavailable`); iPhone reports **point events** ("selected apps
reached N seconds of use this session") that share the cooldown and voice channel but
open no incident, carry no duration, never mean "cleared", and stay out of focus-time
and resumption analytics.

### 9.7 Apple entitlement

Draft request and exact steps: [mobile/spikes/apple/ENTITLEMENT-REQUEST.md](../mobile/spikes/apple/ENTITLEMENT-REQUEST.md).
Not submitted.

### 9.8 Remaining before Phase 6C, and before the apps

1. **Your review** of the iPhone conclusion (§9.3): strict focus as a phone-started,
   fixed-length block; accountability thresholds as point nudges.
2. **Entitlement:** pick the permanent bundle-ID prefix, then submit the request
   (approval time is outside our control; it gates TestFlight, not 6C).
3. **Android hardware** (README §C): battery, OEM limits, Doze, real Wi-Fi. Needed
   before Phase 7 ships, not before 6C.
4. **By a person:** Windows firewall prompt and a phone on Windows; macOS with the
   firewall on; guest or university Wi-Fi.
5. **Not measured:** a full 30–60 min iPhone session; a ShieldConfiguration /
   ShieldAction extension.
6. Phase 6C needs the narrow privacy-test exception for the listener (MOBILE.md §9).

