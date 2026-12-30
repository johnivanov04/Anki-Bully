# Family Controls (Distribution) entitlement: request package

Final for **Card Bully 0.4.0** (Phase 8B), matching the app as built in `mobile/ios/`
with its permanent identifiers. Updates the Phase 8A version, the Phase 7 draft and
the 6B.1 draft (`mobile/spikes/apple/ENTITLEMENT-REQUEST.md`). **Nothing has been
submitted.**
Submit only after the owner confirms, from the developer team's **Account Holder**
account: <https://developer.apple.com/contact/request/family-controls-distribution>.

Development builds use **Family Controls (Development)**, which Xcode adds by itself
when it signs for a registered device; that's what Phase 7.1 used. TestFlight and the
App Store need **Family Controls (Distribution)**, which Apple grants on request.
Without it on **both** identifiers, a distribution build either fails to sign or, as
developers report on Apple's forums, the extension doesn't receive its callbacks
outside Xcode, so reminders would silently stop working.

## 1. Identifiers (registered during Phase 7.1)

| Identifier | Type | Family Controls | Why |
|---|---|---|---|
| `com.johnivanov.ankibully.companion` | App | **Yes** | Asks for individual authorization (`AuthorizationCenter.requestAuthorization(for: .individual)`), shows `FamilyActivityPicker`, starts and stops `DeviceActivity` schedules. In 0.4.0 its only `ManagedSettingsStore` call clears its own named store (clean-up); strict focus is compiled out. |
| `com.johnivanov.ankibully.companion.monitor` | DeviceActivityMonitor extension | **Yes** | Receives the cumulative-usage threshold events and reports them to the user's own computer; at a schedule's end, clears the app's own named store if anything is left in it. |
| `group.com.johnivanov.ankibully.companion` | App Group | — | One small state file shared by the app and the extension. |
| `<team>.com.johnivanov.ankibully.companion.shared` | Keychain access group | — | The pairing key and the computer's local address. |

There are no other extensions: no ShieldConfiguration, ShieldAction or
DeviceActivityReport extension (the 6B.1 draft listed two as "planned"; they were
not built). If any is added later, it needs its own request.

## 2. How to submit (owner's steps, about 15 minutes)

Apple's form has changed over time. Older forms took one bundle ID per submission
(submit once for the app, once for the extension, same App Apple ID); developers
report a 2026 account-level form without a bundle ID field. Follow whichever you see:

1. Sign in at <https://developer.apple.com/account> as the **Account Holder**.
2. **If the form asks for an App Apple ID** (a number App Store Connect assigns),
   create the app record first: App Store Connect → Apps → + → New App → iOS, name
   **Card Bully**, primary language English (U.S.), bundle ID
   `com.johnivanov.ankibully.companion`, SKU `ankibully-companion-ios`. Copy the
   Apple ID from App Information. Creating the record reserves the name; it
   doesn't submit or publish anything.
3. Open <https://developer.apple.com/contact/request/family-controls-distribution>.
4. Paste the answers from §3, adapting each to the exact questions shown. Describe
   only what exists.
5. If the form has a bundle ID field: submit once with
   `com.johnivanov.ankibully.companion`, then **again** with
   `com.johnivanov.ankibully.companion.monitor` (same answers, plus the paragraph for
   the extension in §3).
6. Keep a PDF or screenshot of what you submitted, with the date, somewhere private
   (not in this repository).
7. **Check the result.** Apple usually answers by email; reported waits range from
   days to several weeks. Certificates, Identifiers & Profiles → Identifiers → open
   **each** identifier → Capabilities: "Family Controls (Distribution)" must be
   available on both. If only the app has it, submit again for the extension, or ask
   Developer Support, giving the team ID and both bundle IDs. §4 has the automatic
   check on a real export.

## 3. Form answers

Final text: paste as is. Replace only `<privacy policy URL>` with
`https://johnivanov04.github.io/Anki-Bully/privacy/` once `site/` is published (or
publish first; see `release/TESTFLIGHT.md` §7).

**App name:** `Card Bully`

**Bundle IDs:** `com.johnivanov.ankibully.companion` (app);
`com.johnivanov.ankibully.companion.monitor` (DeviceActivityMonitor extension)

**Short description of the app:**
> Card Bully is a free, open-source iPhone companion for Anki Bully, a desktop add-on
> for the Anki flashcard program that helps students stay focused during their own
> review sessions. A student voluntarily pairs their own iPhone with Anki Bully on
> their own computer, over their local Wi-Fi, and starts a time-limited study session
> on the iPhone. It is an independent project, not affiliated with Anki or Ankitects.

**How the app uses Family Controls, Device Activity and Managed Settings:**
> The app requests individual authorization for the person using the device
> (`AuthorizationCenter.requestAuthorization(for: .individual)`). It is a
> self-management tool, not a parental-control app, and never manages another
> person's device.
>
> The user picks apps they find distracting with `FamilyActivityPicker`. The app keeps
> only the opaque selection tokens, on the device. It never learns app names or
> identifiers.
>
> While Anki on the user's computer is in a review session, the user starts a session
> on the iPhone for 15, 30, 60 or 120 minutes. The app starts a
> `DeviceActivitySchedule` for exactly that time, with cumulative-usage events at 10,
> 30, 60, 120 and 180 seconds of use of the selection (`includesPastActivity` false,
> so earlier use doesn't count). When one is reached, the `DeviceActivityMonitor`
> extension sends one small encrypted message directly to Anki Bully on the user's own
> computer on the same local network: "the chosen apps reached N seconds of use in
> this session". It contains no app identity and no usage history. Anki Bully then
> shows or speaks a reminder on the computer. The session ends at its end time or when
> the user taps Stop; the computer cannot start or extend it.
>
> The current version does not block apps. The app uses Managed Settings only to
> clear its own named `ManagedSettingsStore`, so that nothing set by a development
> build stays behind. A later version may offer optional blocking of the selected
> apps, started only by the user on the iPhone for a time they choose and lifted at
> its end or by Stop; the computer would never be able to start or extend it.

**Why the extension needs it** (for the extension's own submission, if separate):
> `com.johnivanov.ankibully.companion.monitor` is the app's `DeviceActivityMonitor`
> extension. It receives `eventDidReachThreshold` for the usage thresholds described
> above and reports them to the user's own computer; this is the app's main feature
> and runs while the app isn't open. At the end of a schedule (`intervalDidEnd`) it
> clears the app's own named `ManagedSettingsStore` if anything is left in it.

**Data and privacy:**
> No data is collected by the developer or any third party: no server, account,
> analytics, advertising or tracking. The phone and the user's own computer talk
> directly over the local network, encrypted (TLS 1.2 with a pre-shared key created
> when the user pairs them by QR code). The only thing sent is a number of seconds and
> whether the phone's session is running. Privacy policy: `<privacy policy URL>`.

**Who uses it:** students and other learners who use Anki on a computer and want to
be held accountable for phone use while they review.

**Distribution:** free on the App Store, TestFlight beta first. No in-app purchases,
no ads.

## 4. After approval

- Xcode picks up the Distribution capability for automatic signing. Verify both
  identifiers with a real export: `ANKIBULLY_TEAM_ID=<team> mobile/ios/archive.sh <n>
  --export` opens the exported `.ipa` and fails unless **both** embedded distribution
  profiles (the app's and `PlugIns/AnkiBullyMonitor.appex`'s) grant
  `com.apple.developer.family-controls`. It uploads nothing.
- Keep this page in step with the app: a new extension, or a new use of these
  frameworks, may need a new request.
