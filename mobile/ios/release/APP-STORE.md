# App Store Connect: metadata and compliance answers

Drafts for the owner to paste into App Store Connect for **Card Bully 0.4.0**, the
initial beta (Phase 8B). **Nothing has been entered or submitted.** Character counts
are checked against App Store Connect's limits (name and subtitle 30, promotional text
170, keywords 100, description 4,000) by the snippet at the end of this file.

Describe only what the build under review does. In this build strict focus (app
blocking) is compiled out (`Shared/Core/Features.swift`), so nothing here offers or
mentions blocking. Don't claim anything the physical-device checks haven't shown
(see [TESTFLIGHT.md](TESTFLIGHT.md) §4).

## 1. Listing

| Field | Text |
|---|---|
| Name | `Card Bully` (10); see [NAMING.md](NAMING.md) |
| Subtitle | `Phone accountability for study` (30). No "Anki" in the name or subtitle: Ankitects hasn't been asked (NAMING.md §4) |
| Primary category | Education |
| Secondary category | Productivity |
| Price | Free; no in-app purchases |
| Support URL | `https://johnivanov04.github.io/Anki-Bully/support/` (after publishing `site/`) |
| Privacy policy URL | `https://johnivanov04.github.io/Anki-Bully/privacy/` |
| Marketing URL | optional: `https://johnivanov04.github.io/Anki-Bully/` |
| Copyright | `2026 <your name>` |

**Promotional text** (163):
> Pick up your phone during Anki reviews and your computer calls you out. A free, open-source companion for the Anki Bully add-on. No account, no cloud, no tracking.

**Keywords** (98; no "Anki": App Review rejects third-party trademarks in keywords):
```
flashcards,study,focus,accountability,screen time,distraction,procrastination,review,students,exam
```

**Description** (1,617 characters):
> Your phone is the easiest way out of a study session. Card Bully makes it a little harder to sneak away.
>
> It's the iPhone companion to Anki Bully, a free add-on for Anki on your computer that notices when you drift off during your flashcard reviews and nudges you back. Pair your iPhone with it once, then:
>
> • Pick the apps that distract you, with Apple's own app picker.
> • Start a session on your iPhone while you review in Anki: 15 minutes to 2 hours.
> • Use those apps for 10 seconds, 30 seconds, 1, 2 or 3 minutes in total, and Anki Bully reminds you on your computer, in whatever tone you chose there (from friendly to drill sergeant).
>
> PRIVATE BY DESIGN
> • No account, no cloud, no ads, no tracking, no analytics. Nothing is collected.
> • Your iPhone talks only to Anki on your own computer, directly over your Wi-Fi, encrypted.
> • Anki hears only that your chosen apps reached a number of seconds. Never which apps, never what you did. Your choice of apps never leaves the phone.
> • Sessions are started only by you, on the iPhone, and always end by themselves. Stop ends one at any moment.
>
> WHAT YOU NEED
> • Anki 25.07 or later on a Windows, macOS or Linux computer, with the free Anki Bully add-on (0.4.0b1 or later) and its phone companion turned on.
> • Your iPhone and computer on the same Wi-Fi.
> • It doesn't work with AnkiMobile, AnkiWeb or AnkiDroid alone.
>
> Free and open source: github.com/johnivanov04/Anki-Bully
>
> Card Bully is an independent, unofficial companion for the Anki Bully add-on. Not made by, affiliated with or endorsed by Anki, AnkiMobile or Ankitects. Anki is a trademark of Ankitects Pty Ltd.

**Screenshots:** 6.9-inch (1320 × 2868), generated from the debug demo scenes by
`Tools/screenshots.sh` into `build/screenshots/{light,dark}/`. Use `welcome`,
`monitoring`, `pairing`, `settings` and `privacy`; **not** `blocking` or `both`, which
show a block left by an earlier test build (strict focus isn't in this version).
Demo scenes show the real screens with sample data (an address from the
documentation range, a fixed pairing code).

## 2. Age rating questionnaire

Answer for the iPhone app as built. The insulting "Ruthless" reminders exist only in
the desktop add-on, as an explicit choice there; the iPhone app shows none.

| Section | Answer |
|---|---|
| In-app controls: Parental Controls | **No.** Self-management by the device's own user (individual authorization); no tools for parents or guardians. |
| In-app controls: Age Assurance | No |
| Capabilities: Unrestricted Web Access, User-Generated Content, Social Media, Messaging and Chat, Shared Location, Advertising | No to each. Pairing connects only the user's own devices; no messages between people. |
| Mature themes: Profanity or Crude Humor | None |
| Mature themes: Horror/Fear, Alcohol/Tobacco/Drugs, Dating and Relationships | None |
| Medical or Wellness: Medical or Treatment Information, Health or Wellness Topics | None (study focus, not health advice) |
| Sexuality or Nudity (all three) | None |
| Violence (all four) | None |
| Chance-based activities (gambling, simulated gambling, contests) | None |

Expected result: the lowest age rating (4+). If App Review considers the word
"Bully" or the tone, they may ask; the answer is the paragraph above (the app
itself only shows neutral status text).

## 3. App Privacy ("nutrition label")

**Data Not Collected.** Answer "No, we do not collect data from this app."

Why, in Apple's terms: Apple defines "collect" as "transmitting data off the device
in a way that allows you and/or your third-party partners to access it for a period
longer than what is necessary to service the transmitted request in real time"
([App privacy details](https://developer.apple.com/app-store/app-privacy-details/)).
The app sends data only to the user's own computer; neither the developer nor any
third party receives anything. Checked in the code (Phase 8A, rechecked 8B):

- No network use except the paired computer's local address, over Wi-Fi only.
- No SDKs or third-party code at all; no analytics, crash reporting or advertising.
- The privacy manifest (`Resources/PrivacyInfo.xcprivacy`) declares no collected data
  types, no tracking, and one required-reason API: UserDefaults, reason `CA92.1`
  (the app's own settings). No other required-reason API is used (searched:
  file timestamps, system boot time, disk space, active keyboards).

## 4. Export compliance (encryption)

**What the app uses** (verified by reading every import and crypto call in `App/`,
`Shared/` and `Monitor/`; no third-party libraries):

| Use | API (all Apple) | Algorithms |
|---|---|---|
| Connection to the user's own computer | Network.framework with Security's `sec_protocol_options` | TLS 1.2, `TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256` (IETF RFC 7905) |
| Deriving the pairing key | CryptoKit `HKDF<SHA256>` | HKDF-SHA256 (RFC 5869) |
| Random pairing values | Security `SecRandomCopyBytes` | system RNG |
| Storing the key | Keychain (Security) | system |

No encryption is implemented in the app's own code; all of it is provided by the
operating system. It uses only standard, published algorithms.

**What Apple's documentation says** (read 29 December 2026):

- "Your app uses encryption limited to that within the Apple operating system":
  **no documentation required in App Store Connect**
  ([Export compliance documentation for encryption](https://developer.apple.com/help/app-store-connect/reference/app-information/export-compliance-documentation-for-encryption)).
- Set `ITSAppUsesNonExemptEncryption` to `NO` "if your app … only uses forms of
  encryption that are exempt from export compliance documentation requirements"
  ([Complying with Encryption Export Regulations](https://developer.apple.com/documentation/security/complying-with-encryption-export-regulations)).
- The French declaration applies to the other rows (an industry-standard algorithm
  *not* provided by the OS, or proprietary algorithms), so not to this app.
- Apple adds that apps using exempt encryption "might alternatively be required to
  submit a year-end self-classification report" to the US government. Since BIS's
  March 2021 rule, most finished mass-market apps using standard encryption no longer
  file it (the rule kept it for some components and toolkits); see, for example,
  [Arnold & Porter's summary](https://arnoldporter.com/en/perspectives/advisories/2021/04/doc-eliminates-mass-market-encryption-reporting).
- Apple also says it's the developer's responsibility to review the Export
  Administration Regulations and that misclassifying is the developer's liability
  ([Overview of export compliance](https://developer.apple.com/help/app-store-connect/manage-app-information/overview-of-export-compliance)).

**Conclusion:** the app falls in Apple's "encryption limited to that within the
Apple operating system" case. **Done in Phase 8B:** `ITSAppUsesNonExemptEncryption:
false` is in the app's Info.plist (`project.yml`), and `archive.sh` refuses an
archive without it. App Store Connect then doesn't ask per build. If it ever asks,
answer that the app uses encryption, that it is limited to the encryption in Apple's
operating system, and that no documentation is needed.

Evidence rechecked for 8B (`grep` over `App/`, `Shared/`, `Monitor/`; the app links
only Apple frameworks, no Swift packages, CocoaPods or binaries): imports are
Foundation, SwiftUI, UIKit, VisionKit (the QR scanner), Network, Security, CryptoKit,
FamilyControls, DeviceActivity, ManagedSettings and os. The extension
has no `Info.plist` key of its own for this; Apple reads it from the app.

**Remaining obligations (the owner's):** keep the key accurate if the app ever adds
non-Apple cryptography (for example a third-party TLS library), which would move it
to another row of Apple's table; and, if in doubt about the year-end
self-classification report, BIS's encryption FAQ or an export lawyer is the
authority. Not legal advice.

## 5. App Review notes

Paste into App Review Information → Notes. Add a contact phone number and email in
the fields above it (owner's).

> Thank you for reviewing Card Bully.
>
> WHAT IT IS: a free, open-source companion to Anki Bully, a desktop add-on for the
> Anki flashcard program (github.com/johnivanov04/Anki-Bully). It is not affiliated
> with Anki or Ankitects.
>
> FAMILY CONTROLS: the app uses individual Screen Time authorization for the
> device's own user (self-management, not parental control). Family Controls
> (Distribution) was granted for both the app and its DeviceActivityMonitor
> extension. [Confirm before submitting.]
>
> WHAT YOU CAN TEST WITHOUT A COMPUTER:
> 1. Launch, tap "Not now" on the welcome screen.
> 2. Tap "Allow Screen Time access" and approve.
> 3. Under Distracting apps, tap Choose and pick one or two apps.
> 4. Settings → How privacy works explains what is and isn't sent.
> This version doesn't block apps.
>
> WHAT NEEDS A COMPUTER: accountability sessions report to the Anki Bully add-on
> running in Anki on a computer on the same Wi-Fi (pairing by QR code, confirmed by
> a six-digit code on both screens). Without a paired computer that is reviewing, the
> app explains why a session can't start. Setup steps:
> https://johnivanov04.github.io/Anki-Bully/support/
> A screen recording of pairing and a reminder: [link, see TESTFLIGHT.md §6].
>
> LOCAL NETWORK: used only to talk to the user's own paired computer, directly,
> encrypted with TLS 1.2 (pre-shared key). No server, account, analytics or ads.
> Nothing is collected.

## 6. Beta App Review (TestFlight external testing)

**What to Test** (4,000 max):
> Thanks for testing! You need Anki 25.07+ on a computer with the Anki Bully add-on
> from the file you were sent (setup: https://johnivanov04.github.io/Anki-Bully/support/).
> Please try: pairing; a 15-minute session while reviewing, using one of your chosen
> apps for about 3 minutes (you should get reminders on the computer); Stop; and a
> break in Anki during a session (no reminders while on a break). Tell us if a
> reminder didn't arrive, arrived twice, or came at the wrong time. Please never send
> pairing codes or screenshots of the QR code.

**Beta app description:** the promotional text from §1.
**Feedback email:** owner's (required for external testing).

## 7. Checking the counts

```sh
python3 - <<'PY'
import re; s = open("mobile/ios/release/APP-STORE.md").read()
desc = "\n".join(l[2:] if l.startswith("> ") else "" for l in
                 s.split("**Description**")[1].split("**Screenshots")[0].strip().split("\n")[1:])
print(len(desc.strip()))
PY
```
