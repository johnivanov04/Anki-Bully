# Anki Bully 0.3.0 (public beta)

Anki Bully is an Anki add-on that keeps you honest during reviews. When you
stop answering for a while, or switch to another app mid-review, it calls you
out with a short message in the personality you choose. It runs entirely on
your computer: no webcam, no account, no subscription, no network.

This is the first public release. It's a **beta**: please report anything odd
(see "Feedback" below).

## Highlights

- **Adaptive inactivity detection:** separate thresholds for questions and
  answers, learned from your own review times.
- **Switching-away detection:** only asks whether Anki is the active app, never
  which app you switched to.
- **Four personalities:** Friendly (default), Strict, Ruthless (opt-in, with
  profanity) and Custom (your own lines).
- **Optional extras:** spoken messages using your computer's own offline
  voices, OS notifications (experimental), repeat reminders, escalation.
- **Breaks:** 1, 5 or 10 minutes with detection paused.
- **Focus Report (opt-in):** estimated focus time, detected distractions,
  review attempts and trends for today, 7 days, 30 days and all time. Export
  as CSV or delete at any time. The numbers are estimates based on review
  activity, not a measure of attention; see [docs/ANALYTICS.md](https://github.com/johnivanov04/Anki-Bully/blob/main/docs/ANALYTICS.md).
- **Settings window** with previews (Tools → Anki Bully → Settings…).

## Privacy

Nothing leaves your computer: no camera, microphone, screen capture,
keystroke logging, app or website tracking, network requests or telemetry.
Card content, deck names and card IDs are never stored. Focus analytics and
remembered timings are **off by default**. When turned on, they're stored
per profile in the add-on's folder, aren't synced, and can be deleted from
Settings → Your data. Details: [docs/PRIVACY.md](https://github.com/johnivanov04/Anki-Bully/blob/main/docs/PRIVACY.md).

## Install

- **AnkiWeb:** Tools → Add-ons → Get Add-ons… → code `‹ANKIWEB_CODE›`.
- **From this release:** download `anki_bully-0.3.0.ankiaddon`, then Tools →
  Add-ons → Install from file… and restart Anki.

Requires **Anki 25.07 or newer**. Upgrading from 0.2.0 keeps your settings and
custom messages.

SHA-256 (`anki_bully-0.3.0.ankiaddon`): `‹SHA256›` (also in the attached
`.sha256` file). The package is reproducible from the `v0.3.0` tag with
`python tools/package_addon.py`.

## Tested on

‹From docs/RELEASE.md step 3, for example:›
- macOS ‹version›, Anki ‹version›: checked by hand (notices, voice,
  notifications, Focus Report, export).
- Windows ‹version›, Anki ‹version›: ‹checked by hand / automated tests only›.
- Linux ‹distribution, desktop, X11/Wayland›, Anki ‹version›: ‹checked by
  hand / automated tests only›.

Automated tests run on Linux, macOS and Windows against Anki 25.7.5 and 26.9.4.
They can't hear speech or see notifications, so a platform without a manual
check above is less certain for those two features.

## Known limitations

- Detected distractions are estimates: a hard card can look like
  inactivity, and looking something up counts as switching away.
- Any Anki window in front (Browse, Edit) pauses detection.
- OS notifications are experimental and need a system tray. On Linux, speech
  needs speech-dispatcher.
- Phone detection isn't part of Anki Bully; a companion app is a future idea.

Full list: [README → Known limitations](https://github.com/johnivanov04/Anki-Bully/blob/main/README.md#known-limitations).

## Feedback

Bug reports and ideas: [GitHub issues](https://github.com/johnivanov04/Anki-Bully/issues).
Security problems: [SECURITY.md](https://github.com/johnivanov04/Anki-Bully/blob/main/SECURITY.md).

Full changelog: [CHANGELOG.md](https://github.com/johnivanov04/Anki-Bully/blob/main/CHANGELOG.md).
