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

> **⚠️ Install only one copy.** The AnkiWeb version and the file from this
> release install into different folders, and Anki doesn't stop you from
> having both. Two copies would both run: every message twice, and two
> separate sets of settings and data. If you switch, delete the other copy
> first (Tools → Add-ons).

SHA-256 (`anki_bully-0.3.0.ankiaddon`):
`7eacf29d410bb78d6d0d4d9167bb25ea761d09da65950278f96ac1617e9b5c7d` (also in
the attached `.sha256` file). The package is reproducible from the `v0.3.0` tag with
`python tools/package_addon.py`.

## Tested on

| Platform | Automated tests | Checked by hand |
|---|---|---|
| macOS | Pass (Anki 25.7.5 and 26.9.4) | Yes, macOS 26 with Anki 26.9.4: notices, voice, notifications, settings, Focus Report, export |
| Windows | Pass (Anki 25.7.5 and 26.9.4) | **Not yet** |
| Linux | Pass (Anki 25.7.5 and 26.9.4) | **Not yet** |

The automated tests run real Qt offscreen on all three systems
([CI run](https://github.com/johnivanov04/Anki-Bully/actions/runs/50653129494)):
detection, settings, the Focus Report, storage, export and window layout,
plus an install → upgrade → removal test in a real Anki. They can't hear
speech, see notifications or judge how things look. **On Windows and Linux,
spoken messages, OS notifications and the native look and behavior haven't
been checked by a person yet.** If you try it there, a short report (works /
doesn't) in the issues is a big help.

## Known limitations

- Detected distractions are estimates: a hard card can look like
  inactivity, and looking something up counts as switching away.
- Any Anki window in front (Browse, Edit) pauses detection.
- OS notifications are experimental and need a system tray. On Linux, speech
  needs speech-dispatcher.
- Windows and Linux haven't been checked by hand yet (see "Tested on").
- Phone detection isn't part of Anki Bully; a companion app is a future idea.

Full list: [README → Known limitations](https://github.com/johnivanov04/Anki-Bully/blob/main/README.md#known-limitations).

## Feedback

Bug reports and ideas: [GitHub issues](https://github.com/johnivanov04/Anki-Bully/issues).
Security problems: [SECURITY.md](https://github.com/johnivanov04/Anki-Bully/blob/main/SECURITY.md).

Full changelog: [CHANGELOG.md](https://github.com/johnivanov04/Anki-Bully/blob/main/CHANGELOG.md).
