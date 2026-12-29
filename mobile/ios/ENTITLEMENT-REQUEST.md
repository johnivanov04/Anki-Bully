# Family Controls (Distribution) entitlement: request draft

Phase 7 update of the 6B.1 draft (`mobile/spikes/apple/ENTITLEMENT-REQUEST.md`),
matching the app as built in `mobile/ios/`. **Nothing has been submitted.** Submit
only after review, from the developer team's Account Holder account:
<https://developer.apple.com/contact/request/family-controls-distribution>.

Development builds use **Family Controls (Development)**, which Xcode adds by itself
when it signs for a registered device. TestFlight and the App Store need
**Family Controls (Distribution)**, which Apple grants on request (Phase 8).

## Identifiers

`<prefix>` is the permanent reverse-DNS prefix (still to be chosen: a domain the
project controls, or one tied to the developer account). Development builds use the
placeholder `dev.ankibully`; set `ANKIBULLY_BUNDLE_PREFIX` to switch every identifier
below at once.

| Identifier | Type | Family Controls | Why |
|---|---|---|---|
| `<prefix>.companion` | App | Yes | Asks for individual authorization, shows the app picker, starts and stops schedules, raises shields in strict focus. |
| `<prefix>.companion.monitor` | DeviceActivityMonitor extension | Yes | Receives the cumulative-usage thresholds and the schedules' ends: reports to Anki on the user's computer, lifts shields at the end of a block. |
| `group.<prefix>.companion` | App Group | — | One small file shared by the app and the extension: message numbering, the running schedule's end and session token, the block's end. No key, address, app selection or history. |
| `$(AppIdentifierPrefix)<prefix>.companion.shared` | Keychain access group | — | The paired device key and the computer's local address, readable by the app and the extension only, on this device only. |

Not in Phase 7 (would need adding to a request later): ShieldConfiguration and
ShieldAction extensions (a custom "Restricted" screen), a DeviceActivityReport
extension. Not needed: Network Extension, background modes, `.child` authorization.

After approval, check in Certificates, Identifiers & Profiles that **both** the app
and the extension identifier offer "Family Controls (Distribution)". Apple's guidance
on whether each extension needs its own request has varied; if the extension's
identifier doesn't offer it, submit the form again for that identifier.

## Draft answers

Describe only what exists. The app is not released.

**App name:** Anki Bully Companion

**What the app is:**
> Anki Bully is a free, open-source add-on for the Anki flashcard program on the
> desktop that helps students stay focused during their own review sessions. Its
> iPhone companion app lets a student voluntarily connect their own iPhone to Anki
> Bully on their own computer, over their local Wi-Fi, for study sessions they start
> on the iPhone.

**How it uses Family Controls, DeviceActivity and ManagedSettings:**
> The app requests individual authorization
> (`AuthorizationCenter.requestAuthorization(for: .individual)`) for the person
> using the device. It is not a parental-control app and never manages another
> person's device.
>
> The user picks apps they find distracting with `FamilyActivityPicker`. The app
> keeps only the opaque selection tokens, on the device; it never learns app names or
> identifiers.
>
> Accountability (the default): the user starts a session on the iPhone for 15, 30,
> 60 or 120 minutes. The app starts a `DeviceActivitySchedule` for exactly that
> time, with cumulative-usage events at 10, 30, 60, 120 and 180 seconds of use of the
> selection. When one is reached, the `DeviceActivityMonitor` extension sends one
> small message to Anki Bully on the user's own computer on the same local network:
> "the chosen apps reached N seconds of use in this session". It contains no app
> identity and no usage history. Anki Bully then shows or speaks a reminder on the
> computer. The session ends at its end time or when the user taps Stop; the
> computer cannot extend it.
>
> Strict focus (optional): the user can block the selected apps with a
> `ManagedSettingsStore` for a time they choose (at least 15 minutes). The block ends
> by itself at that time (the monitor extension clears it in `intervalDidEnd`), and
> the user can stop it at any moment in the app. The computer cannot start, extend or
> end a block.
>
> No data leaves the user's devices: no server, account, analytics or advertising.
> The phone and computer talk directly, encrypted (TLS 1.2 with a pre-shared key
> created when the user pairs them by QR code).

**Privacy summary:** No data collection. The selection stays on the device as opaque
tokens; the only thing sent, to the user's own computer, is a number of seconds.

## Before submitting (your steps)

1. Choose `<prefix>`. Register the two App IDs and the App Group in Certificates,
   Identifiers & Profiles (or let Xcode register them when you first sign a build).
2. Read the form's current questions and adjust the drafts above to the app as it
   will be when Apple reviews it.
3. Keep a copy of what you submitted and the date. Approval reportedly takes from
   days to several weeks.
