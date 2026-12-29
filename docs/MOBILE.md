# Mobile companion: feasibility and architecture (Phases 6A–6C)

Status: **the desktop side is implemented (Phase 6C, §15), off by default,
on the `feature/mobile-companion` branch. No phone app exists yet**
(Phases 7–8). §1–§14 are the 6A–6B research and design, kept as written
where 6C followed them; §15 lists what was built and where it differs.
The research prototype lives in
[`mobile/prototype/`](../mobile/prototype/), the spikes in
[`mobile/spikes/`](../mobile/spikes/); neither is ever packaged.

**Phase 6B results are in [MOBILE-6B.md](MOBILE-6B.md)**: real Apple and
Android TLS stacks complete the protocol (TLS 1.2 ECDHE-PSK), Android
detection measured on an emulator, and the iPhone connection and Screen
Time APIs measured on a physical iPhone (§3.2 there answers the
uncertainties listed in §4 below). The
decisions approved for 6B are folded into §6 and §14 below.

Evidence labels used throughout:

- **Documented**: stated in official Android or Apple documentation (sources
  at the end).
- **Measured**: verified in this repository, on this Mac, with the tools
  named.
- **Reported**: developer-forum reports or general knowledge not confirmed
  from an official page in this phase. Treat as a hypothesis to test.
- **Unverified**: nobody has checked it yet.

## 1. Summary

| Question | Answer |
|---|---|
| Can Android detect phone distraction in the background and tell the desktop? | **Yes, with caveats.** Usage access plus a user-started foreground service can poll app-usage events and keep a local connection. Best-effort, not guaranteed: OEM battery management and Doze can still interfere. |
| Can iPhone do the same? | **No, not with real-time accuracy.** No public API reports the foreground app or unlocks. The only route is Screen Time (`DeviceActivity`): threshold events with minute granularity, delivered to a sandboxed extension, behind an entitlement Apple must approve for distribution. Getting such an event to the desktop within a minute is unverified and may not be possible. |
| Transport | **Local Wi-Fi (TCP) with TLS and a pre-shared key from a QR code.** Not Bluetooth LE. |
| Desktop crypto without new dependencies | **Possible, measured.** Anki's bundled Python 3.13.5 with OpenSSL 3.0.16 does TLS 1.3 PSK with forward secrecy and no certificate. Anki replaces `ssl.SSLContext` at start-up, so the add-on must build contexts as shown in §5.3. |
| Phone-side TLS-PSK interoperability | **Resolved in 6B (measured):** Apple Network.framework and Android's platform TLS both negotiate TLS 1.2 `ECDHE-PSK-CHACHA20-POLY1305` with this server, forward secret ([MOBILE-6B.md §2](MOBILE-6B.md)). Neither does TLS 1.3 with an external PSK. |
| Prototype | Desktop hub, server and simulated phone over real loopback TLS. **120 tests** (6B.1), passing on clean Python 3.13, in both Anki environments, and on Windows runners (MOBILE-6B §9.5) with Anki's `ssl` patching active. |

**Recommendation.**
1. **Interoperability spike (6B).** Prove a real phone can complete the TLS-PSK handshake with this desktop server before building anything else.
2. **Android first (Phase 7).**
3. **iOS decision after a device spike (6B).** Treat iPhone as best effort with an honest product description. An entirely different iPhone feature, blocking distracting apps during study (Screen Time shielding), may serve users better than detection.

## 2. What "phone distraction" means

Detected only on the phone, and only while the desktop says a study session
is active:

- **Android:** an app the user marked as distracting comes to the
  foreground and stays there for a grace period (default 10 s, configurable,
  so checking the time doesn't count). The user selects the distracting
  apps on the phone (6B decision; 6A proposed an allowlist), and that list
  never leaves the phone.
- **iOS:** cumulative use of user-selected apps or categories reaches a
  threshold within the session (see §4).

What the desktop learns is one bit of information with a time: "a phone-use
episode started" (and, on Android, "it ended"). Never which app, for how
long per app, or anything about content.

## 3. Android feasibility

### Documented capabilities
- **Usage access.** `UsageStatsManager` with the special permission
  `PACKAGE_USAGE_STATS`, granted by the user in Settings
  (`Settings.ACTION_USAGE_ACCESS_SETTINGS`).
  - `UsageEvents.Event` provides `ACTIVITY_RESUMED`/`ACTIVITY_PAUSED`
    (API 29), `SCREEN_INTERACTIVE`/`SCREEN_NON_INTERACTIVE` and
    `KEYGUARD_SHOWN`/`KEYGUARD_HIDDEN` (API 28).
  - There is no listener; the app polls `queryEvents`. The
    `(long, long)` overload is marked deprecated in the current preview SDK in
    favour of `queryEvents(UsageEventsQuery)` (API 35).
- **Only while unlocked.** From Android 11, queries return `null` while the
  user is locked (`isUserUnlocked()`). That is fine: a locked phone isn't in
  use.
- **Screen and unlock broadcasts.** `ACTION_SCREEN_ON`, `ACTION_SCREEN_OFF`
  and `ACTION_USER_PRESENT` are not on the manifest-receiver exception list.
  The app must register them at runtime, from the running foreground service.
  Delivery isn't guaranteed, and Android 14 defers them for cached apps.
- **Foreground service.** Background apps are stopped after a few minutes,
  so the session must run as a foreground service with a visible
  notification, started from the user's tap.
  - Best-fitting type: `connectedDevice` ("network connection" to an external
    device). It needs `FOREGROUND_SERVICE_CONNECTED_DEVICE` plus, for
    example, `CHANGE_NETWORK_STATE`.
  - `dataSync` is limited to 6 h per 24 h from Android 15. `shortService`
    lasts about 3 minutes and is unsuitable.
- **Doze.** Doze suspends network access and ignores wake locks. Whether a
  foreground service keeps network access during Doze wasn't stated on the
  page read. The battery-optimisation exemption is allowed only for listed
  use cases, and a study companion matches none of them.
- **Local network permission.** For apps targeting API 37 (Android 17), the
  local network is blocked by default and needs `ACCESS_LOCAL_NETWORK`
  (in the nearby-devices group). The exception: addresses chosen through the
  NSD picker (`DiscoveryRequest.FLAG_SHOW_PICKER`) need no permission, which
  favours advertising the desktop over mDNS.
- **Revocation.** Usage access is an app-op. The app checks it with
  `AppOpsManager.checkOpNoThrow(OPSTR_GET_USAGE_STATS, …)` on every session
  start and periodically, and reports `unavailable(permission_revoked)`.
  App hibernation resets *runtime* permissions after months of disuse;
  whether it affects usage access is **unverified**.

### Google Play
- **Disclosure:** the User Data policy requires an in-app prominent
  disclosure and affirmative consent immediately before the permission
  request, a privacy policy (even for local-only apps), and an accurate Data
  safety form.
- **Foreground service:** a Play Console declaration per type, with a
  description and a **video** of the feature in use.
- **Usage access** isn't named on the Play pages read (special permissions
  must be requested through system settings). Whether a further declaration
  is required is **unverified**; Play Console will say.
- **Monitoring-tool policy:** it targets monitoring *other people*;
  self-monitoring isn't addressed. Get a Play Console decision before
  submission.
- **Accessibility API:** not needed and not used. Play excludes monitoring
  apps from `isAccessibilityTool`, and usage access is the narrower API.

### Verdict: feasible, best-effort
Polling usage events every 2–5 s inside a foreground service, during a
user-started session only, gives near-real-time detection on a stock
device. The residual risks:
- **OEM battery killers** (aggressive vendor task managers, **reported**).
- **Doze** while the screen is off. Harmless for detection, since a
  screen-off phone isn't in use, but it can silence heartbeats; see §6.4.
- **Revoked usage access.** Detected and reported as unavailable.

## 4. iOS feasibility (critical assessment)

### Documented capabilities
- **Authorisation.** `FamilyControls` `AuthorizationCenter.requestAuthorization(for: .individual)`
  (iOS 16+) lets an adult authorise the app for their own device.
- **Opaque app selection.** `FamilyActivityPicker` returns opaque tokens:
  "To protect the user's privacy, the system uses opaque values to represent
  the selections." `ApplicationToken` does not reveal the app's identity.
  The app can't know which apps the user picked, let alone which one is in
  use.
- **Threshold events.** `DeviceActivityCenter.startMonitoring(_:during:events:)`
  runs a `DeviceActivitySchedule` (calendar-based) with `DeviceActivityEvent`s.
  Each event is a **cumulative usage threshold** for selected apps,
  categories or web domains. A `DeviceActivityMonitor` **app extension** gets
  `eventDidReachThreshold`, `intervalDidStart`/`intervalDidEnd` and warnings.
- **Errors.** Starting can fail with `intervalTooShort`, `intervalTooLong`,
  `excessiveActivities`, `invalidDateComponents` or `unauthorized`. Apple gives
  no numeric limits.
- **Report sandbox.** `DeviceActivityReport` extensions run in a sandbox that
  "prevents your extension from making network requests or moving sensitive
  content outside the extension's address space".
- **Shielding.** `ManagedSettings` can shield (block) selected apps during
  a schedule.
- **Distribution entitlement.** The app needs the Family Controls capability.
  Distribution needs Apple's approval through a request form, which
  redirected to a sign-in page; the process is **unverified**.
- **App Review.** The guidelines read (partially) didn't single out Screen
  Time APIs. Guideline 2.5.4 limits background modes to their intended
  purposes.

### Not available to an ordinary app (documented by absence, and reported)
- No public API reports the foreground app, app launches, or device unlocks.
  `protectedDataDidBecomeAvailable` and scene phases describe only the app's
  own state.
- No "phone use ended" signal. iOS can't send `cleared`.

### What remains uncertain, and why it decides the iOS product
*Answered on a physical iPhone in 6B ([MOBILE-6B.md §3.2](MOBILE-6B.md)):
1 (10-second thresholds fire, in a 15-minute schedule), 2 (about 1–2 s
late), 3 (the monitor reaches the desktop over TCP once the app holds
local-network permission; TLS untested). 4 and 5 remain open.*

1. **Minimum schedule length and threshold** (**reported**: 15-minute schedules,
   1-minute thresholds). A one-minute threshold means "at least a minute
   of cumulative use", not "picked up the phone".
2. **Delivery latency** of `eventDidReachThreshold`: undocumented;
   **reported** as late or occasionally missing.
3. **Networking from the `DeviceActivityMonitor` extension**: Apple
   documents the *report* extension's network ban, not the monitor's.
   Monitor extensions are **reported** to have tiny memory limits and
   unreliable networking. If the monitor can't connect to the desktop, the
   event can only reach the desktop when the user next opens the app, which
   is useless for interventions.
4. **Repeated detections** within one session need several events with
   increasing thresholds (1, 2, 3, … minutes); `excessiveActivities` caps how
   many, and the limit is unknown.
5. **Approval:** whether Apple grants the distribution entitlement to a
   study-focus app.

### Alternatives on iPhone
- **"Keep the companion open" mode.** A Forest-style mode: the user leaves
  the app open face down.
  - Leaving it is documented to the app (scene phase changes, and about 5 s
    of background time to send one message over an existing connection).
  - It needs no entitlement.
  - But locking the phone looks the same as switching apps. Telling them
    apart is **unverified** (the protected-data notifications only apply
    with a passcode and fire late, **reported**).
  - It's honest only as "you left the Anki Bully app".
- **Shielding instead of detecting.** Block the chosen apps for the study
  session (documented, reliable, same entitlement).
  - The desktop only needs "session started" and "session ended".
  - The phone tells the desktop whether shielding is active.

### Verdict
Reliable, near-real-time iPhone distraction detection **is not achievable**
for a third-party App Store app with documented APIs. The best case is a
best-effort signal like "at least N minutes in selected apps during this
session", with unknown latency, if the monitor extension can reach the
desktop at all. Phase 6B should measure this on a device before any iOS
commitment. The product copy must never claim iPhone detection works like
Android's.

## 5. Communication

### 5.1 Options compared

| | Local Wi-Fi (TCP) | Bluetooth LE | Cloud relay or push |
|---|---|---|---|
| Latency | Milliseconds | Tens to hundreds of ms | Seconds; needs internet |
| Desktop side, no new dependencies | **Yes:** stdlib `socket`/`ssl` (measured) | Python stdlib has none. PyQt6's `QtBluetooth` *is* bundled (measured), but see the macOS row. | Violates the privacy contract (no cloud) |
| macOS inside Anki | Listening may trigger the firewall and **local network privacy** (macOS 15+, documented). Anki.app has **no** `NSLocalNetworkUsageDescription` (measured); the prompt behaviour is **unverified**. | Anki.app has **no** `NSBluetoothAlwaysUsageDescription` (measured). Apple's privacy system (TCC) terminates apps that use Bluetooth without it (**reported**), so this is likely a hard blocker without changes to Anki itself. | — |
| Windows / Linux | The firewall may prompt on first listen (unverified per platform) | Varying stacks; BlueZ permissions | — |
| Phone background | Android: OK inside the foreground service. iOS: a suspended app's sockets may be reclaimed (TN2277). | iOS `bluetooth-central` mode wakes the app for about 10 s per event (documented), the best iOS background story. Android: runtime permissions. | — |
| Same network required | Yes (and some guest or office networks isolate clients) | No (about 10 m range) | No |
| Security | TLS (§5.3) | BLE pairing varies; you'd still want app-layer crypto | — |
| Complexity | Low | High (GATT on 2 phones + 3 desktops) | — |

**Recommendation: local Wi-Fi with TLS-PSK, desktop listening, phone
connecting.**
- **Why not BLE:** it's the better iOS background transport, but it likely
  can't run inside Anki on macOS, and it would need a GATT stack on five
  platforms.
- **When to reconsider BLE:** only if the iOS spike shows the monitor
  extension can't use Wi-Fi but could use BLE. Unlikely, because extensions
  can't use Core Bluetooth background modes either (**unverified**).

### 5.2 Discovery
- **v1: no discovery.** The QR code carries the desktop's address and port,
  and the phone remembers them.
- **If the address changes:** the desktop shows a "reconnect" QR code (an
  address only, no secret).
- **Later:** advertise over mDNS (Bonjour) so the Android 17 NSD picker can
  avoid the local-network permission. Python's stdlib has no mDNS, so this
  would be a small, self-contained responder: a separate decision.

### 5.3 TLS with an external PSK: what was measured
**Environment.** Anki's Python 3.13.5 with OpenSSL 3.0.16, from the
`aqt==25.7.5` and `aqt==26.9.4` dependency sets. `ssl.HAS_PSK` is `True`.
Neither environment bundles `cryptography`, PyNaCl, a Noise library or
zeroconf (measured), so TLS through `ssl` is the only stdlib-compatible
choice.

**Anki patches `ssl`.**
- Importing `aqt` replaces `ssl.SSLContext` with truststore's class: in
  25.7.5 through `pip_system_certs`, in 26.9.4 by calling
  `truststore.inject_into_ssl()` (both measured in `aqt/__init__.py`).
- With the replaced class, a PSK server fails every handshake
  (`UNSUPPORTED_PROTOCOL`).
- Worse, the stdlib class's own property setters (`minimum_version`,
  `maximum_version`, `options`, `verify_mode`) then **recurse forever**,
  because `ssl.py` refers to the module-level name.

**The working recipe (measured in both environments, with the patch active):**
1. Take the original `ssl.SSLContext` from the replaced class's MRO; no
   private attributes are needed.
2. Never set properties; only call methods (`set_ciphers`,
   `set_psk_server_callback`).
3. Never undo the patch, since Anki's sync depends on it.

**What the server accepts:**
- **Accepted:**
  - TLS 1.3 PSK with `psk_dhe_ke`, forward secret. OpenSSL's client offers
    only this mode (ClientHello parsed in a test).
  - TLS 1.2 `ECDHE-PSK-CHACHA20-POLY1305` (RFC 7905), forward secret.
- **Refused:** plain PSK suites (no forward secrecy) and all certificate
  suites. The server has no certificate at all.
- **Self-test:** an in-memory handshake runs whenever the feature starts;
  if it fails, the feature reports itself unavailable instead of failing
  later.

**Phone side, the open risk:**
- **Android** platform TLS (Conscrypt) lists PSK suites only for TLS 1.2,
  including `TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256` (API 24+),
  "enabled by default only if the SSLContext … has been initialized with a
  PSKKeyManager". `PSKKeyManager`'s current status is unverified; its
  reference page returned 404.
- **Apple** documents `sec_protocol_options_add_pre_shared_key` (iOS 12+)
  and PSK selection blocks (iOS 13+), citing RFC 4279 (TLS 1.2 PSK).
  `tls_ciphersuite_t` lists no PSK suites, and TLS 1.3 PSK isn't mentioned.
- **6B gate:** both phones must complete a handshake with this exact server,
  checked by packet capture for a forward-secret mode.
- **If one can't:**
  1. A maintained TLS library in the app (Bouncy Castle's TLS on Android
     supports external PSKs, **reported**). This is an app dependency, not
     the add-on's.
  2. Otherwise, reconsider certificate pinning with a desktop-generated
     key. That needs X.509 generation, which the stdlib can't do: a real
     cost.

## 6. Pairing, authentication and protocol

### 6.1 Pairing (implemented in the prototype)
1. **Offer.** The user turns on "Phone companion" and clicks *Pair a phone*.
   - The desktop starts its listener and creates a **single-use offer**:
     a **160-bit** secret (6B; RFC 9257 asks for at least 128) and a
     **2-minute** expiry. The `offer_id` is derived from the secret,
     `"p." ‖ HKDF(secret, "offer id")[:16]`, so the secret alone is enough.
   - It shows a QR code, `ankibully://pair?v=1&k=<secret>&h=<host>&p=<port>`,
     and, for phones without a usable camera, the same secret as a typed
     code (8 groups of 4 base32 characters) with the address.
2. **Handshake.** The phone scans it and connects with TLS, using
   PSK identity `offer_id` and key `HKDF-SHA256(secret, "tls psk")`. The
   secret itself never goes on the wire.
3. **Nonce.** The phone sends `pair{nonce}` with a 128-bit random nonce.
4. **Confirmation.** Both screens show a 6-digit code,
   `HKDF(secret, "confirm" ‖ offer_id ‖ nonce) mod 10⁶`. The user confirms
   on the desktop that it matches the phone.
   - Someone who photographed the QR code and raced in first would produce
     a different code, and the real phone's attempt would fail.
   - The offer is consumed only *after* a successful handshake. The PSK
     identity is sent in clear text, so a failed handshake by an observer
     must not use it up (a bug caught while building the prototype).
5. **Device key.** On confirmation the desktop creates a random
   **device credential**: an identifier `d.…` (128 bits) and a 256-bit key.
   - The credential is sent inside the encrypted connection.
   - The phone stores it in the Android Keystore or iOS Keychain.
   - The desktop stores it per profile (§8).
6. **Later connections** use the device identifier and
   `HKDF(key, "tls psk")`. The PSK construction follows RFC 9257: at least
   128 bits of entropy, and each key shared by exactly two parties.
7. **Revocation.**
   - From the desktop: deleting the credential makes the next handshake
     fail, and any live connection gets `bye(unpaired)` and is closed.
   - From the phone: `unpair` makes the desktop delete it.

A short numeric code typed by hand would need a PAKE (low entropy). The
typed code instead carries the full 160-bit secret (32 characters), so no
PAKE is needed (6B).

**One phone per profile (6B decision):** pairing a new phone revokes the
previous one and closes its connection.

### 6.2 Wire format (protocol version 1)
Frames are a 2-byte length followed by UTF-8 JSON of at most **1 KiB**.
Every message type has an exact key set; values are bounded integers,
fixed words or fixed-format random tokens. **The schema cannot carry app
names, URLs or free text**, and a test proves that an `app` or `url` key is
rejected.

| Direction | Message | Fields |
|---|---|---|
| Phone → desktop | `hello` | `v`, `epoch` (random per app process), `caps` (`phone_use`, `cleared`) |
| | `status` | `seq`, `monitoring` (`active` or `unavailable`), `reason` (`permission_revoked`, `not_authorized`, `unsupported`, `paused_by_user`, `system`) |
| | `distraction` / `cleared` | `seq`, `age_ms`, `session` |
| | `hb` | — (every 15 s while connected) |
| | `unpair` | `seq` |
| | `pair` | `v`, `nonce` (pairing connection only) |
| Desktop → phone | `welcome` | `v`, `acked` (highest sequence number seen for this epoch) |
| | `study` | `state` (`idle`, `studying` or `break`), `session` (a random token per study session) |
| | `ack` | `seq` |
| | `bye` | `reason` |
| | `paired` | `device`, `key` (pairing connection only) |

### 6.3 Robustness rules
- **The desktop decides when to monitor.**
  - It sends the study state level-triggered: on every connection and every
    change.
  - Phones monitor only while `studying`. They drop unsent events on
    `break` or `idle`.
  - Events carry the session token; events for another session are
    ignored, so a late event can't leak into a later session.
- **Delivered at most once:**
  - Every phone message except heartbeats has a sequence number per
    `epoch`. The phone keeps unacknowledged messages and resends them after
    reconnecting, starting after `welcome.acked`.
  - The desktop acknowledges duplicates again but ignores them.
  - A restarted app has a new epoch, so the numbering restarts, and the
    desktop knows anything unsent was lost.
- **No clock agreement needed.** Times travel as `age_ms` on the phone's
  monotonic clock. The desktop computes `its_monotonic_now − age`.
  - Events older than **60 s** on arrival are logged as stale, never acted
    on.
  - Events dated before the session started are ignored.
- **Silence isn't absence.** No frame for **45 s** (three missed
  heartbeats) means monitoring is *unavailable (link lost)*. This is never
  reported as "no phone use".
  - A brief disconnect doesn't flap the status.
  - Hearing the phone again restores it.
  - An open phone episode ends as **unknown**, not "cleared".
- **One signal per episode:** repeated `distraction` messages within one
  episode produce one desktop signal.
- **Replay protection:**
  - TLS gives fresh keys per connection, and OpenSSL's Python server never
    enables 0-RTT.
  - Inside a connection, TLS sequence numbers stop replays; across
    connections, the application sequence numbers do.
- **Resource limits:** 5 s handshake timeout, at most 4 connections, at most
  20 frames per second and 1 KiB per frame, and a 90 s idle hang-up.
  Violations close the connection.

### 6.4 The screen-off ("dormant") state (approved in 6B, implemented)
In Android Doze, or an iOS app suspended while the phone is locked,
heartbeats stop although nothing is wrong, and the phone can't be in use.

The proposal is a `status: dormant` that the phone sends when the screen
turns off:
- The desktop stops expecting heartbeats.
- It shows "Phone: idle (screen off)".
- It resumes on the next message.

The cost: a phone that crashes while dormant goes unnoticed until its
connection drops. Implemented in 6B: `dormant` is only for a *confirmed*
screen-off; while the connection is up, the desktop doesn't time it out;
once the connection closes, the usual 45 s link-loss rule applies. A
confirmed screen-off also ends a running phone episode (`cleared`, reason
`screen_off`).

### 6.5 Listener lifetime and leases (6B)
- The listening socket exists only while a pairing offer is live or a study
  session is active. It closes on breaks, at session end, when the feature
  is turned off, on profile change and on shutdown, and reopens on the same
  port so the paired phone finds it again.
- Every `study` frame carries `lease` (seconds; 45 while studying or on a
  break, 0 when idle, at most 600). The desktop renews it every 15 s. The
  phone stops monitoring when the lease runs out, so a desktop that vanishes
  without a word can't leave the phone monitoring.
- Every connection is a full TLS handshake: the server uses a fresh context
  per connection, because a resumed session would hide which phone is
  connecting ([MOBILE-6B.md §2.3](MOBILE-6B.md)).

## 7. Threat model

| Threat | Mitigation | Residual risk |
|---|---|---|
| Unauthorised pairing (someone on the network) | Pairing needs the 256-bit secret, which only exists on screen. The offer is single-use, valid for 2 minutes, and confirmed on the desktop with a code that depends on the phone's nonce. | Someone who photographs the QR code *and* gets the user to approve the wrong code. Mitigated by the confirmation wording. |
| Nearby malicious device / network attacker | TLS with a PSK, forward secret. Unknown identities fail inside the handshake, so no application data is parsed before authentication. | Traffic analysis: an observer sees the PSK identity in clear text (RFC 9257) and the timing of small frames, which may hint "this device is in a study session". Identifiers are random per pairing. |
| Forged distraction events | Only authenticated devices are heard. The schema is strict, and events need the current session token. | A *paired* phone can lie. It's the user's own device, by design. |
| Replay | TLS, plus sequence numbers per epoch, plus session tokens, plus a 60 s staleness limit. | None identified. |
| Credential theft (desktop) | The key is stored per profile under `user_files`, protected by OS file permissions, and the user can unpair it. | **Plain file:** the stdlib has no OS keychain access, so malware running as the user can read it. A stolen key lets an attacker on the same network send fake phone events: annoyance only, no data exposure. Document this. |
| Credential theft (phone) | Keystore or Keychain, non-exportable where the platform allows. | A rooted or jailbroken phone. |
| Network flooding | Bounded connections, handshake timeout, rate and frame limits, listener only while pairing or studying (6B). | A local DoS can make the phone link unavailable. The desktop's own detection is unaffected. |
| Monitoring outside a session | Phones monitor only on `studying` with a valid token. The desktop is the source of truth; no listener exists when the feature is off. | A buggy or malicious phone app could monitor anyway; that's an app-quality issue. Phone copy and code review must enforce it. |
| Unexpected disconnects | Heartbeat timeout leads to "unavailable", never "fine". The outbox and resend recover events. | Events lost if the app is killed while offline (new epoch, logged). |
| Lost or compromised phone | Unpair from the desktop (deletes the key, closes the live connection). | Until unpaired, the phone can send fake events on the same LAN only. |
| Exposed port on public Wi-Fi | The listener binds only while enabled and authenticates everything. | Its existence is visible to port scans. Recommend turning the companion off on untrusted networks; consider auto-off outside sessions. |

## 8. Privacy contract (for the mobile feature)

The user's Phase 6A requirements, made concrete:

1. **Off by default.** No listener, no advertisement and no socket exist
   unless *Phone companion* is turned on; it's off by default.
2. **Local only.** Desktop and phone talk directly on the local network.
   No server, account, subscription, telemetry or push service.
3. **Only during sessions.** The phone monitors only while the desktop says
   `studying`, and stops on breaks and session end.
4. **Minimal events.** The desktop receives only "a phone-use episode
   started/ended" with a relative time, and monitoring status reasons from a
   fixed list. The schema can't carry app names, bundle or package
   identifiers, URLs, notification or message content, or keystrokes.
5. **Nothing to the phone.** The phone receives only the study state, a
   random session token, acknowledgements and pairing credentials. Never
   card, deck or note content.
6. **No raw history.** The phone keeps no usage history beyond the current
   episode. Android reads the last few seconds of usage events, and iOS
   gets threshold callbacks only. The desktop analytics store aggregates
   per session (§9.7), as today.
7. **No sensors.** No microphone, camera, screen capture, accessibility
   services or location.
8. **Your own device only.** Pairing requires physical access to the
   desktop screen and an explicit confirmation on the phone. Copy says
   plainly that it's for monitoring your own phone.
9. **Deletable.** Unpairing deletes the device key on both sides; *Delete
   data* in the add-on covers credentials too.

## 9. Desktop integration architecture (design; built in 6C, see §15)

```
 phone ──TLS──▶ companion listener (worker threads, integration/companion.py)
                    │ validated messages
                    ▼
               CompanionHub (core/companion.py, pure: protocol, dedup, timing, status)
                    │ PhoneSignal
                    ▼ mw.taskman.run_on_main
             ReviewSessionController ──▶ ReviewSessionTracker.record_distraction(PHONE)
                                              │ (joins or opens the incident)
                                              ▼
                     InterventionEngine (unchanged) ─▶ dispatcher / VoiceChannel (unchanged)
```

1. **`core/companion.py`** (pure; the roadmap already says the protocol is
   "parsed in `core/`"): `protocol` + `hub` from the prototype. It never
   imports `socket`/`ssl`; the clock is injected (`FakeClock` in tests).
2. **`integration/companion.py`**: the TLS listener from the prototype,
   started only when enabled and a profile is open.
   - Stopped in `teardown()`, on profile close, when disabled, and in the
     add-on manager's will-install hook.
   - Signals are posted to the main thread.
   - The privacy test (`tests/test_settings_model.py`) gets **one narrow
     exception**, like Qt Multimedia's: this module alone may import
     `socket`/`ssl`. A test checks that it only listens: no `connect`,
     `create_connection` or `urllib`.
3. **Tracker.**
   - Add `DistractionKind.PHONE`.
   - Today `record_distraction` makes an external kind active *until the
     incident closes*. A phone needs **`end_external(kind)`** for `cleared`
     and `unavailable`.
   - When the phone episode ends and no other episode is active, the
     incident closes, mirroring "returning to Anki" (Phase 3.1).
   - `elapsed_seconds` = now − the signal's `at`;
     `threshold_source = COMPANION` (the phone's grace period).
4. **No duplicate interventions.** Phone use and desktop inactivity overlap
   into **one incident** (existing overlap rule), so there's one first
   intervention and the cooldown is shared. The engine needs no per-kind
   logic.
   - **Message priority:** phone > focus loss > inactivity (most specific
     first), extending today's "focus loss over inactivity".
5. **Messages.**
   - Each personality gets a new phone message pool, following the content
     rules: never guess the app, phase-neutral, profanity only in
     Ruthless. `custom_messages` gets a `phone` key, which a test requires.
   - The natural voice needs new recordings for the new lines (blocked by
     the same licence question). Until then those lines use the system
     voice, as for any text without a clip.
6. **Breaks:** the hub sends `break` (phones stop monitoring). The tracker
   already suspends detection and closes incidents.
7. **Analytics:** a schema migration with new, explicit metrics; existing
   definitions are unchanged.
   - Phone episodes (count) and phone distraction time. While several
     detectors are active, attribution precedence becomes phone > focus
     loss > inactivity; sessions without a phone are unaffected.
   - **Phone monitoring coverage:** eligible time with the companion
     `active` ÷ eligible time. This is a separate measure, not a sixth time
     category, so the five categories still reconcile.
   - The report must say "phone use not detected *while monitored*",
     never "no phone use".
8. **Settings:** a *Phone companion* section, off by default:
   - enable
   - pair a phone (non-modal QR window plus a confirmation prompt)
   - the paired phone with *Unpair*
   - a status line: off / waiting / monitoring / unavailable (reason)

   It goes in `TRACKING_FIELDS` only if it changes detection; listener
   start/stop belongs with `apply_config`.
9. **Storage:** credentials in `user_files/profiles/<salted key>/` through
   `core/storage.py` (the only file-touching module). *Delete data* and
   profile removal delete them.
10. **QR code rendering:** neither the stdlib, Qt nor Anki's environment
    includes a QR encoder (measured). Options: write a small encoder in
    `core/` (QR is fully specified), or vendor one, which conflicts with
    "no third-party runtime dependencies". A decision is needed (§13).

### 9.1 Platform event model (6B.1; built in 6C)

The two phones report different kinds of evidence, so the desktop must not
treat them alike. Measurements behind this are in
[MOBILE-6B.md](MOBILE-6B.md) §3.4–3.5.

| | Android | iPhone |
|---|---|---|
| What the phone observes | A selected app in the foreground, continuously | Cumulative use of the selected apps, at fixed thresholds |
| Events | `distraction` (start, after the grace period), `cleared` | `usage` {`used_s`} once per threshold (10/30/60/120/180 s, experimental) |
| Monitoring status | `active`, `dormant` (screen confirmed off), `unavailable` (reason) | `unconfirmed` (no heartbeat: iOS runs no code between callbacks); `unavailable` only when reported |
| Continuous duration | Yes: start to `cleared` | **No**: nothing reports when an app is left |
| "Cleared" | Confirmed | **Never** |
| Link loss | `unavailable: link_lost` after the lease | Not observable (no connection between callbacks) |
| Desktop tracker | `DistractionKind.PHONE` episode, joins the incident model | **Point event**, not an episode (below) |

**Android → existing incident model.** As in §9 item 3: `distraction`
opens or joins an incident, and `cleared` or `unavailable` ends the phone
episode. Phone time counts in the analytics' distraction category.

**iPhone → point nudges, never episodes.**
- A threshold is a request to remind, passed to the intervention engine
  through the **same cooldown** and the **same `VoiceChannel`**. If an incident
  is already active, or the cooldown is running, the nudge is dropped:
  phone use and desktop inactivity never produce two messages.
- It opens **no incident** and has **no duration**. It doesn't change
  focused, distraction, break or excluded time, the focus rate, focus
  streaks, or intervention-to-resumption latency. Those stay
  desktop-measured, exactly as defined in ANALYTICS.md.
- Its analytics are a separate count: "phone usage thresholds reached",
  with the largest `used_s` per session. The report says "selected apps
  reached N minutes of use during this session", never "on the phone for N
  minutes now" or "distracted for N minutes".
- Messages use cumulative wording ("you've spent 2 minutes in the apps you
  picked this session"), never "put the phone down", which would claim it
  is in use right now.
- Deduplication: once per (session, `used_s`) (prototype hub). A
  phone-side restart of the schedule within one desktop session resets
  iOS's count, and the hub would drop the repeated thresholds. That is
  intended: at most one nudge per threshold per desktop session.

## 10. Prototype results (`mobile/prototype/`)

- **Contents:**
  - `companion_link/protocol.py`, `pairing.py`, `tls.py`, `hub.py` (pure),
    `server.py` (sockets and threads)
  - `phone_sim.py` (synthetic events, no phone APIs)
  - `simulate.py` (scripted demo)
- **Tests:** 63, deterministic where it matters. The hub uses a fake clock;
  socket tests use queues with timeouts, never sleeps.
  - **Protocol:** strict schemas, rejection of app/URL fields, NaN,
    oversized frames, split frames.
  - **Pairing:** the RFC 5869 HKDF test vector, URI parsing, single use,
    expiry, a failed handshake not consuming the offer, the
    nonce-dependent code.
  - **Hub:** one signal per episode, duplicates and replays, epochs and
    resend, desktop-clock timing, staleness, session-token gating, breaks,
    unavailable versus cleared, heartbeat loss and recovery, brief
    disconnects, unpairing, version mismatch.
  - **TLS:** 1.3 PSK, 1.2 ECDHE-PSK, refusal of plain PSK and certificate
    suites, wrong keys and unknown identities, ClientHello offering
    `psk_dhe_ke` only, and the server inside **Anki's real truststore
    patching**.
  - **End to end:** pairing, a declined pairing, offer reuse, resend after a
    drop counting once, revocation, unpairing, replacement, garbage and
    floods, plain-TCP probes.
- **Runs:**
  - 63 passed on Python 3.13 (uv) and in the Anki 25.7.5 and 26.9.4
    environments.
  - The suite was repeated 20 times in each Anki environment through
    `tools/repeat_tests.py`, keeping every log.
  - The end-to-end file ran 25 more times.
  - The demo meets every scripted expectation.
- **Bugs the prototype caught (fixed):**
  - An offer consumed by a failed handshake.
  - Socket hang-ups that didn't wake blocked readers on macOS.
  - Cross-thread use of one TLS connection. Now each connection is owned by
    one thread with an outbox.
  - A duplicate "restored" signal.
- **Not shown by the prototype:** real phones, real phone APIs, other
  networks, firewalls, or the code inside a running Anki.

## 11. Permissions and distribution restrictions

| Platform | Needs |
|---|---|
| Android | `PACKAGE_USAGE_STATS` (special, granted in Settings, with an in-app prominent disclosure first) · `FOREGROUND_SERVICE` + `FOREGROUND_SERVICE_CONNECTED_DEVICE` + `CHANGE_NETWORK_STATE` · `POST_NOTIFICATIONS` (API 33+, for the foreground-service notification) · `INTERNET` · `ACCESS_LOCAL_NETWORK` when targeting API 37, unless the NSD picker is used · `CAMERA` only for scanning the QR code, through the system scanner or an intent, to avoid even that if possible. Play: foreground-service declaration and video, Data safety form, privacy policy, possibly a monitoring-tool or usage-access review. |
| iOS | Family Controls capability, plus Apple's **distribution approval** (if using `DeviceActivity`) · `NSLocalNetworkUsageDescription` (+ `NSBonjourServices` if Bonjour is used) · camera for QR scanning (`NSCameraUsageDescription`, or the system's code scanner) · no background modes for the Wi-Fi design. App Review: 2.5.4 (background modes), 5.1.1/5.1.2 (data). |
| Desktop | No new OS permissions requested by the add-on. macOS may show local network and firewall prompts for **Anki** (unverified); Windows Defender Firewall may prompt on first listen (unverified). |

## 12. Recommended stack

- **Desktop:**
  - Python stdlib only: `socket`, `ssl` (used as in §5.3), `threading`,
    `hmac`/`hashlib`/`secrets`, `json`.
  - Qt for the UI.
  - No new runtime dependencies.
- **Android:**
  - Kotlin.
  - A foreground service holding a plain socket with Bouncy Castle's
    documented TLS-PSK client (decided in 6B.1: the platform Conscrypt route
    is undocumented; MOBILE-6B §9.4).
  - Keystore for the device key.
  - CameraX/ML Kit, or the system code scanner, for QR codes.
- **iOS:**
  - Swift with Network.framework (`NWConnection` + PSK).
  - Keychain.
  - FamilyControls/DeviceActivity only if the 6B spike justifies them.
- **Shared:** this document's protocol, with conformance vectors taken from
  the prototype's tests.

## 13. Phased roadmap (proposal)

| Phase | Content | Exit criteria |
|---|---|---|
| **6B: spikes** (throwaway code) | (a) Android TLS-PSK client against the prototype server; (b) iOS Network.framework PSK client; (c) the listener inside real Anki on macOS, Windows and Linux (firewall and local-network prompts), headless and isolated where possible; (d) an iOS `DeviceActivity` latency and extension-networking test on a device with the development entitlement; (e) Android usage-event latency and Doze behaviour on 2–3 devices, including one with aggressive OEM battery management. | Measured answers to §5.3's risk and §4's uncertainties. Go/no-go per platform. |
| **6C: desktop integration**, off by default | `core/companion.py`, `integration/companion.py`, `DistractionKind.PHONE` + `end_external`, analytics migration, settings section, credential storage, the privacy-test exception, docs; tests with the simulator; a headless real-Anki driver through the isolation guard. | Phase 0–5 behaviour unchanged; full CI green; nothing listens when off. |
| **7: Android app** | Pairing, session-gated monitoring, outbox, status reasons, disclosure screens, Play submission materials. | Manual verification on devices; Play review. |
| **8: iOS app** | Scope chosen from 6B(d): threshold signals, "keep the app open" mode, or shielding only. | App Review; honest feature copy. |

## 14. Decisions (6A questions; answered before 6B)

Answered: iPhone Screen Time monitoring *and* shielding are investigated
alongside Android, which comes first; Android users select *distracting*
apps, grace 10 s, configurable; a small licensed QR library (Nayuki's
`qrcodegen`, MIT); `dormant` accepted, distinguished from unavailable; one
phone per profile; the listener runs only while pairing or studying. New
open decisions are in [MOBILE-6B.md §8](MOBILE-6B.md). The original
questions, for the record:

1. **iPhone product:** best-effort Screen Time threshold signals (if 6B
   proves delivery works), a "keep the app open" mode, shielding only, or
   Android-only at first?
2. **What counts as phone distraction on Android:** a user-chosen list of
   allowed apps ("everything else is distraction") or a list of
   distracting apps? And the grace period (proposed 10 s)?
3. **QR rendering:** write a small QR encoder in the add-on, or allow one
   vendored, licence-compatible file as an exception to "no third-party
   runtime dependencies"?
4. **The `dormant` state** (§6.4): accept the trade-off?
5. **Phones per profile:** allow more than one paired phone (the prototype
   supports several), or exactly one to keep the UI simple?
6. **Untrusted networks:** turn the listener off automatically outside
   study sessions, or leave it to the user?

## 15. Phase 6C: the desktop integration as built

The prototype was reviewed and consolidated, not copied: the pure parts
(protocol, pairing, hub) moved to `core/` with their tests, and the
listener was rewritten for the add-on's lifecycle.

**Modules** (transport, protocol, credentials and Anki kept apart):

| Module | Role |
|---|---|
| `core/companion_protocol.py` | Versioned message schemas (v1), strict parsing, bounds (1 KiB frames). No I/O. |
| `core/companion_pairing.py` | Pairing offers (single use, 2 min), HKDF key derivation, the six-digit confirmation code, `CredentialStore` (one phone per profile: pairing replaces). |
| `core/companion_hub.py` | Pure state machine: authentication results, replay and duplicate rejection, session isolation, leases, heartbeat expiry, monitoring status, and `PhoneSignal`s. Injected clock. |
| `integration/companion_link.py` | The **only** module that may import `socket`/`ssl` (a test enforces it, and that it only listens locally). TLS 1.2 ECDHE-PSK-CHACHA20 server on worker threads; ≤ 4 connections, ≤ 20 frames/s, 5 s handshake deadline, throttling after repeated failed handshakes, `SO_REUSEADDR`, revocation closes the live connection. |
| `integration/companion.py` | `CompanionService`: starts and stops the link with the add-on's lifecycle, opens it only while pairing or studying, stores the credential through `core/storage.py`, and passes signals to the main thread through a bounded queue (64) via `mw.taskman.run_on_main`. A generation number drops signals that were queued before a study-state change. |
| `integration/pairing_window.py` | Non-modal pairing window: QR code (vendored `qrcodegen`), typed code and address, countdown, and the code comparison. |
| `vendor/qrcodegen.py` | Nayuki's QR Code generator 1.8.0 (MIT), byte-identical to PyPI; the packager checks its SHA-256. |

**Lifecycle.** The listener runs only while (setting on) ∧ (a profile is
open) ∧ (pairing window open, or a review session not on a break). It
closes on breaks, session end, turning the setting off, profile close,
`teardown()`, and before an add-on update. A settings save that restarts
detection holds the session open (`begin_reconfigure`/`end_reconfigure`),
so the phone keeps its session token and an open Android episode is
carried into the new tracker instead of being counted twice.

**Android.** `distraction` → `ReviewSessionController.phone_distraction` →
`tracker.record_distraction(PHONE, …, COMPANION)`, which opens or joins an
incident like the other detectors. `cleared`, a confirmed screen-off and
`unavailable` (including an expired lease) call `phone_episode_ended()`.
"Unavailable" ends the episode as unknown: it never becomes focus or
distraction. Message precedence: phone, then switching away, then
inactivity. Returning to Anki doesn't end a phone episode or its incident;
only the phone does. A settings restart hands an open episode to the new
tracker as the same incident (`InterventionEngine.continue_incident`): no
new first message or escalation step, and analytics count it once.

**iPhone.** `usage` → `phone_usage(used_s)` → `InterventionEngine.nudge`:
one reminder through the shared cooldown, dispatcher and voice channel, or
dropped (no session, break, open incident, cooldown). It's never queued.
It opens no incident and changes no duration, streak or response metric.
Lines say "your picked phone apps have reached 2 minutes this session",
never "put your phone down".

**Messages and voice.** New `PHONE_MESSAGES`, `PHONE_REMINDERS` and
`PHONE_USAGE_LINES` for Friendly, Strict and Ruthless; `custom_messages`
gains a `phone` list. Existing message text, and so every existing clip key
in the 228-line catalog, is unchanged (tested). The new lines have no
recordings, so they use the system voice; the approval gates are untouched.

**Analytics.** Schema 2 adds the phone columns with zero defaults; v1
databases are migrated on the next write and remain readable without
writing. Definitions are in [ANALYTICS.md](ANALYTICS.md) ("Phone companion").

**Where 6C differs from the design above:**

- **§8 item 3, iPhone:** a suspended iPhone can't reliably receive "stop"
  (6B.1). Monitoring on iPhone will be a bounded schedule the user starts
  on the phone; see [PRIVACY.md](PRIVACY.md), "iPhone: monitoring may
  outlast the session". Accepted as the development contract for the iPhone app
  (Phase 7; explicit start on the phone, a visible end time, 15, 30, 60 or 120
  minutes, an immediate Stop, no extension by the desktop, and the
  disclosure that monitoring may continue until it ends after the desktop
  disconnects). It **isn't approved for release**: it needs physical-device
  and privacy review before the iPhone app ships.
- **§8 item 9:** *Delete all focus data* doesn't remove the pairing;
  **Unpair** does. They're separate controls, as analytics and learned
  timings are.
- **§9 item 1:** three `core/companion_*.py` modules instead of one.
- **§9 item 7:** monitored *time* is stored, not a coverage ratio; the
  report shows it next to eligible time.
- **Credential storage:** a 0600 JSON file per profile, not an OS keychain
  (no keychain is reachable from Anki's Python without a dependency on all
  three systems). Residual risks are in [PRIVACY.md](PRIVACY.md).
- **Strict focus mode** is phone-only: the protocol has no message that
  could start, extend or end blocking.

### 15.1 Manual acceptance (December 2026)

Run on macOS with an isolated GUI Anki 26.9.4 (separate data folder,
scratch deck, the add-on copied in), the simulated phones from
`tools/companion_phone_sim.py`, and terminal checks (`lsof`, the add-on's
log, the analytics database read-only). Rows are DEVELOPMENT.md's.

| Row | Result |
|---|---|
| 113 Off by default | Passed. Buttons disabled; only Anki's own `127.0.0.1` media server listening. |
| 114 Turn on | Passed. "No phone paired yet"; nothing listens outside pairing and reviews. |
| 115 Pairing window | Passed. Listener on the local address only; a real iPhone camera read the QR code. |
| 116 Pair | Passed. Matching codes; key file `0600`; listener closed after pairing. |
| 117 Don't match, expiry | Passed. Nothing paired either way; an existing pairing survives a refused attempt. |
| 118 Connect | Passed. Shows "waiting for the phone" until the phone reports monitoring active (row text corrected). |
| 119 Android message | Passed. One message, in-app and system voice; `drop` ends the episode. |
| 120 Phone + inactivity | Passed, in three orders: one message each time. |
| 121 Connection lost | Passed. Unavailable after the 45 s lease; reconnects by itself. |
| 122 Break | Passed. Listener closed; events refused; reconnects after the break. |
| 123 Settings during monitoring | **Failed, fixed, passed on retest.** See below. |
| 124 iPhone thresholds | Passed. One reminder; the repeat ignored; 60 s in the cooldown dropped, not shown later. |
| 125 Leave review, quit | Passed. Disconnects; nothing listens; no process left. |
| 126 Unpair | Passed. Disconnects at once; the old key is refused; the key file is gone. |
| 127 Profiles | Passed. A new profile isn't paired; switching back finds the pairing. |
| 128 Log | Passed. 235 lines: no message text, device ID, key, phone address, code or card ID. |
| 129 Windows, Linux | **Not performed** (no one available on those systems). CI covers them automatically, not their firewalls or speech. |

Focus Report and CSV: passed. The phone line and columns are separate,
iPhone usage appears only as counts, and the totals reconcile with the
database.

**Defects found and fixed:**

1. *A phone episode handed across a settings restart became a new
   incident* (second message, extra escalation step, counted twice). The
   engine now continues the carried incident.
2. *Returning to Anki ended the incident and dropped an open phone episode*
   (its time counted as focus). The tracker now keeps the incident while the
   phone reports a picked app.
3. *The settings window kept "Phone unpaired." after a new pairing.* The
   note is cleared when pairing starts.
4. *The simulated phone could show a stale confirmation code* (test tool
   only).

Each has a regression test that fails without the fix.

**Other observations:** the 6B AB Link Spike app on a real iPhone paired
with the production desktop by scanning the QR code (informal, unplanned).
For up to 45 s after a phone drops off, the status can read "not
connected, monitoring" (the lease); clearer wording is a possible
improvement.

## 16. Phase 7: the iPhone app as built

`mobile/ios/` (SwiftUI app + DeviceActivity monitor extension, iOS 17.4+), on
`feature/mobile-companion`. Build, install and the 7.1 checklist:
[mobile/ios/README.md](../mobile/ios/README.md). Nothing here is part of
the add-on or its package, and the desktop is unchanged from 6C (`530fa7e`).

**Reused, not copied:** the 6B spikes' measurements and Network.framework
TLS setup; the code was rewritten around protocol v1 as the desktop parses
it (`Shared/Core/Wire.swift` mirrors `core/companion_protocol.py`, with the
desktop's reference vectors in the unit tests).

**Layers** (`Shared/` is compiled into both the app and the extension):

| Part | Role |
|---|---|
| `Shared/Core/Wire.swift`, `Pairing.swift` | Exact-key schemas for the messages an iPhone may send (hello, status, usage, hb, unpair, pair) and receive; HKDF, offer IDs, the six-digit code, QR-link and typed-code parsing (literal IP addresses only). |
| `Shared/Core/Link.swift` | Network.framework TLS 1.2, ECDHE-PSK-CHACHA20 only, 5 s deadlines, Wi-Fi only (cellular prohibited). Errors map to refused, unreachable, local network denied, not accepted, timeout. |
| `Shared/Core/Credential.swift` | The device key and the desktop's address: one Keychain item, `AfterFirstUnlockThisDeviceOnly`, not synchronised, shared with the extension through a Keychain access group. Never printed. |
| `Shared/Core/SharedState.swift` | The App Group file the extension also uses (`flock`-locked): message numbering, the running schedule's binding and end, the block's end, and two status notes. No key, address, selection or history. |
| `Shared/Core/Monitoring.swift` | The rules: thresholds, durations, the end tolerance, what a threshold does, and launch-time clean-up (`Reconciliation`). Pure. |
| `Shared/ScreenTime/` | FamilyControls, DeviceActivity and ManagedSettings behind small protocols; `CompanionController` (start, stop, unpair, reconcile) and `MonitorHandler` (the extension's callbacks). |
| `Shared/Core/Log.swift` | The only logging API: a fixed event plus at most a number. No strings, so no codes, keys, IDs, addresses or app choices can be logged. |
| `App/` | SwiftUI: Welcome, Home, the app picker, Pairing (camera only while the scanner is open; typed code as the alternative), Settings, Privacy, Troubleshooting. |
| `Monitor/StudyMonitor.swift` | The DeviceActivityMonitor subclass: forwards callbacks to `MonitorHandler`. |

**Event and lifecycle contract (as implemented):**

1. The user starts accountability **on the iPhone**, for 15, 30, 60 or 120
   minutes. The app first asks the desktop for its state: it must be
   reviewing (not idle, not on a break). The schedule is bound to that
   review session's token and records its end **before** iOS schedules it;
   if iOS refuses, the record is removed and nothing is claimed.
2. iOS reports cumulative use of the chosen apps at 10, 30, 60, 120 and
   180 s (`includesPastActivity: false`, so earlier use doesn't count;
   hence iOS 17.4 as the minimum). Each report is a point event: `usage{used_s}` with the
   callback's age. Never a duration, a "stopped" signal or a response time.
3. At each threshold the extension connects, reads the study state and:
   - same session, reviewing → sends it and waits for the acknowledgement;
   - same session, on a break → drops it;
   - another session, or idle → **stops the schedule** (its count belongs
     to the old session);
   - unreachable, refused, local network denied → drops it.
   Nothing is queued or retried; each threshold is reported at most once.
   The desktop independently rejects wrong-session, stale (> 60 s),
   duplicate and break-time events (6C).
4. The schedule always ends at its end time; the desktop can't extend it.
   **Stop** ends it at once (and tells the desktop if it's reachable).
   Late "interval ended" callbacks from a replaced schedule are ignored
   (30 s tolerance), and an old schedule's stop never stops a newer one.
5. Strict focus is phone-only: the user picks a duration (≥ 15 min), the
   schedule is created first and shields go up only once it exists; the
   extension lifts them at the planned end, Stop lifts them at once.
   Revoking Screen Time access or deleting the app lifts them too (6B.1).
   The desktop has no message that touches a block.
6. At launch and on return to the foreground the app reconciles: anything
   past its end, without a schedule, or without Screen Time access is
   cleared; shields with no block behind them are lifted (only Anki
   Bully's own named store is ever cleared).

**Delivery limits (iOS, not worked around):** the extension runs only when
iOS calls it, so the desktop can't reach the phone: a "session ended" on
the desktop is seen at the next threshold, or not at all. Until then the
schedule runs to its end, reporting nothing (the desktop's listener is
closed when it isn't reviewing). The app discloses this on Home and in
Privacy. There's no background socket, heartbeat or timer.

**Not yet verified (Phase 7.1):** everything that needs a physical iPhone
and signing: Screen Time authorization, the picker, real threshold
callbacks, delivery from the extension with the app closed, shields,
clean-up after restarts, long sessions. The Simulator runs the unit tests
and the screens with demo data, not Screen Time.

## Sources

Official documentation read in this phase (Apple pages through their JSON
documentation endpoints):

- Android: [UsageStatsManager](https://developer.android.com/reference/android/app/usage/UsageStatsManager),
  [UsageEvents.Event](https://developer.android.com/reference/android/app/usage/UsageEvents.Event),
  [Broadcasts](https://developer.android.com/develop/background-work/background-tasks/broadcasts),
  [Broadcast exceptions](https://developer.android.com/develop/background-work/background-tasks/broadcasts/broadcast-exceptions),
  [App hibernation](https://developer.android.com/topic/performance/app-hibernation),
  [AppOpsManager](https://developer.android.com/reference/android/app/AppOpsManager),
  [Background limits](https://developer.android.com/about/versions/oreo/background),
  [Background tasks](https://developer.android.com/develop/background-work/background-tasks),
  [Foreground services](https://developer.android.com/develop/background-work/services/fgs),
  [FGS types](https://developer.android.com/develop/background-work/services/fgs/service-types),
  [FGS background start](https://developer.android.com/develop/background-work/services/fgs/restrictions-bg-start),
  [FGS timeouts](https://developer.android.com/develop/background-work/services/fgs/timeout),
  [Doze and App Standby](https://developer.android.com/training/monitoring-device-state/doze-standby),
  [Local network permission](https://developer.android.com/privacy-and-security/local-network-permission),
  [NSD](https://developer.android.com/develop/connectivity/wifi/use-nsd),
  [Bluetooth permissions](https://developer.android.com/develop/connectivity/bluetooth/bt-permissions),
  [SSLSocket (cipher-suite table)](https://developer.android.com/reference/javax/net/ssl/SSLSocket).
- Google Play: [Sensitive permissions](https://support.google.com/googleplay/android-developer/answer/16558241),
  [Foreground service requirements](https://support.google.com/googleplay/android-developer/answer/13392821),
  [Accessibility API](https://support.google.com/googleplay/android-developer/answer/10964491),
  [User Data](https://support.google.com/googleplay/android-developer/answer/10144311),
  [isMonitoringTool](https://support.google.com/googleplay/android-developer/answer/12955211),
  [Spyware](https://support.google.com/googleplay/android-developer/answer/14745000).
- Apple: [Family Controls](https://developer.apple.com/documentation/familycontrols),
  [requestAuthorization(for:)](https://developer.apple.com/documentation/familycontrols/authorizationcenter/requestauthorization(for:)),
  [FamilyActivityPicker](https://developer.apple.com/documentation/familycontrols/familyactivitypicker),
  [ApplicationToken](https://developer.apple.com/documentation/managedsettings/applicationtoken),
  [DeviceActivity](https://developer.apple.com/documentation/deviceactivity),
  [DeviceActivityMonitor](https://developer.apple.com/documentation/deviceactivity/deviceactivitymonitor),
  [DeviceActivityEvent](https://developer.apple.com/documentation/deviceactivity/deviceactivityevent),
  [DeviceActivityCenter](https://developer.apple.com/documentation/deviceactivity/deviceactivitycenter),
  [MonitoringError](https://developer.apple.com/documentation/deviceactivity/deviceactivitycenter/monitoringerror),
  [DeviceActivityReport](https://developer.apple.com/documentation/deviceactivity/deviceactivityreport),
  [TN3179 Local network privacy](https://developer.apple.com/documentation/technotes/tn3179-understanding-local-network-privacy),
  [sec_protocol_options_add_pre_shared_key](https://developer.apple.com/documentation/security/sec_protocol_options_add_pre_shared_key(_:_:_:)),
  [tls_ciphersuite_t](https://developer.apple.com/documentation/security/tls_ciphersuite_t),
  [Background execution time](https://developer.apple.com/documentation/uikit/extending-your-app-s-background-execution-time),
  [UIBackgroundModes](https://developer.apple.com/documentation/bundleresources/information-property-list/uibackgroundmodes),
  [TN2277 Networking and Multitasking](https://developer.apple.com/library/archive/technotes/tn2277/_index.html),
  [Core Bluetooth background processing](https://developer.apple.com/library/archive/documentation/NetworkingInternetWeb/Conceptual/CoreBluetooth_concepts/CoreBluetoothBackgroundProcessingForIOSApps/PerformingTasksWhileYourAppIsInTheBackground.html),
  [App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/).
- Standards: [RFC 8446](https://www.rfc-editor.org/rfc/rfc8446) (TLS 1.3),
  [RFC 9257](https://www.rfc-editor.org/rfc/rfc9257) (external PSK guidance),
  [RFC 9258](https://www.rfc-editor.org/rfc/rfc9258),
  [RFC 9382](https://www.rfc-editor.org/rfc/rfc9382) (SPAKE2),
  [RFC 5869](https://www.rfc-editor.org/rfc/rfc5869) (HKDF),
  [RFC 7905](https://www.rfc-editor.org/rfc/rfc7905) (ChaCha20-Poly1305 for TLS),
  [Python `ssl`](https://docs.python.org/3.13/library/ssl.html).

Couldn't be read: Apple's Family Controls distribution request page
(sign-in), Apple Developer Forums (rate-limited), Android's `PskKeyManager`
page (404), and the Bouncy Castle TLS documentation (404). Claims that
depend on them are marked **reported** or **unverified** above.
