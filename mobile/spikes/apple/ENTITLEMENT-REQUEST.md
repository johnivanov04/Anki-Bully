# Family Controls (Distribution) entitlement: request draft

> **Superseded** by [`mobile/ios/ENTITLEMENT-REQUEST.md`](../../ios/ENTITLEMENT-REQUEST.md)
> (Phase 8A: the app as built, its permanent identifiers and the form answers). Kept
> as the 6B.1 record; the ShieldConfiguration and ShieldAction extensions below were
> never built.

Phase 6B.1 preparation. **Nothing has been submitted.** Submit only after reviewing
this page; Apple's form is at
<https://developer.apple.com/contact/request/family-controls-distribution> (Account
Holder of the developer team).

The development spikes use the *Development* variant of the capability, which Xcode
grants automatically and which works only for development-signed builds on registered
devices. TestFlight and the App Store need the *Distribution* variant, which Apple
approves by request.

## Identifiers to register first

Bundle identifiers are permanent once an app ships. Pick the reverse-DNS prefix before
requesting: it should be a domain the project controls, or failing that one tied to
the developer account. `<prefix>` below stands for that choice (for example
`io.github.<github user>`).

| Identifier | Type | Needs Family Controls | Why |
|---|---|---|---|
| `<prefix>.ankibully.companion` | App | Yes | Asks for individual authorization, shows the app picker, starts and stops schedules, applies shields in strict mode. |
| `<prefix>.ankibully.companion.monitor` | DeviceActivityMonitor extension | Yes | Receives the cumulative-usage thresholds and the schedule's end: reports to the desktop and clears shields. |
| `<prefix>.ankibully.companion.shield` | ShieldConfiguration extension | Yes | *Optional, planned for strict mode only:* replaces the generic "Restricted" screen with one that names the study session, says when it ends, and tells the user how to stop it. Not built or tested yet. |
| `<prefix>.ankibully.companion.shieldaction` | ShieldAction extension | Yes | *Optional, planned:* a button on that screen. Whether it can end the block itself is untested; until it is, the app's Stop button is the user's way out. |
| `group.<prefix>.ankibully.companion` | App Group | — | Non-secret shared state between the app and its extensions: schedule end time, session token, sequence counter, app selection (opaque tokens). |
| `$(AppIdentifierPrefix)<prefix>.ankibully.companion.shared` | Keychain access group | — | The paired device key, readable by the app and the monitor extension only. Never in the App Group's preferences. |

Not needed: a DeviceActivityReport extension (the app shows no usage reports), the
Network Extension or background-mode entitlements (the monitor connects briefly only
when iOS launches it), and the child/parent (`.child`) authorization mode.

**One request or one per identifier?** Apple's guidance has changed. Older Developer
Forums answers from Apple staff say each extension's bundle ID needs its own request;
newer reports say approval is now granted to the whole team. After approval, check in
Certificates, Identifiers & Profiles that **each** identifier above offers
"Family Controls (Distribution)". If an extension doesn't, submit the form again for
that identifier.

## Draft answers for the form

The form asks for the app's name, the bundle identifier(s), and a description of how
the app uses the Family Controls framework. Keep descriptions to what exists or is
explicitly planned, labelled as planned. The app is not released, and nothing below
claims otherwise.

**App name:** Anki Bully Companion

**Short description (what the app is):**
> Anki Bully is a free, open-source add-on for the Anki flashcard program (desktop)
> that helps students stay focused during their own review sessions. The planned
> iPhone companion app lets a student voluntarily connect their own iPhone to Anki Bully
> on their own computer, over their local Wi-Fi, during study sessions that they start.

**How the app uses Family Controls, ManagedSettings and DeviceActivity:**
> The app requests individual authorization (`AuthorizationCenter.requestAuthorization(for: .individual)`)
> for the person using the device; it is not a parental-control app and never manages
> another person's device.
>
> The user picks apps they find distracting with `FamilyActivityPicker`. The app stores
> only the opaque selection tokens; it never learns app names or bundle identifiers.
>
> When the user starts a study session on the iPhone, the app starts a
> `DeviceActivitySchedule` lasting the session (15 to 60 minutes, chosen by the user)
> with a few cumulative-usage threshold events on that selection (for example 10, 30,
> 60, 120 and 180 seconds). When a threshold is reached, the `DeviceActivityMonitor`
> extension sends one small message to Anki Bully on the user's own computer on the same
> local network: "selected apps reached N seconds of use in this session". The message
> contains no app identity, no usage history and no other data. Anki Bully then shows
> or speaks a reminder on the computer.
>
> Optional strict mode: the user can choose to block the selected apps with
> `ManagedSettingsStore` shields for the length of the session. The block always ends
> by itself when the schedule ends (the monitor extension clears it in
> `intervalDidEnd`), and the user can stop it at any time in the app.
>
> No data leaves the user's devices: there is no server, account, analytics or
> advertising. Communication is end-to-end encrypted (TLS 1.2 with a pre-shared key
> created when the user pairs the two devices).

**Privacy summary:** No data collection. The selection stays on the device as opaque
tokens; the only thing sent, to the user's own computer, is a number of seconds.

## Before submitting

1. Choose `<prefix>` and register the App ID(s) and App Group in Certificates,
   Identifiers & Profiles.
2. Decide whether the shield extensions are in the first version. If not, leave them
   out of the request and add them later (another request may be needed then).
3. Read the form's current questions; replace the drafts above with answers that match
   the app as it will be when the request is reviewed.
4. Keep a copy of what was submitted and the date. Approval reportedly takes from days
   to several weeks.
