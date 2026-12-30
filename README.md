# Anki Bully

**Humorous accountability for your Anki reviews.** Anki Bully notices when you
drift off mid-review (no answer for a while, or switching to another app) and
calls you out with a short message in the personality you choose: friendly,
strict, or, if you ask for it, ruthless. Everything runs on your computer: no
webcam, no account, no subscription.

> **Status:** v0.3.0, the first public beta. Checked by hand on macOS;
> Windows and Linux are covered by automated tests only (see
> [Platform compatibility](#platform-compatibility)). See the
> [changelog](CHANGELOG.md) and the [roadmap](docs/ROADMAP.md).
> 0.4.0b1 (branch `feature/mobile-companion`, not published) adds the
> phone companion for **Card Bully**, the iPhone app, for a limited
> TestFlight beta.

## Features

- **Inactivity detection that learns your pace.** Questions and answers get
  separate thresholds learned from your own review times. Until it has enough
  data, a fixed threshold (60 s by default) applies.
- **Switching-away detection.** Leaving Anki for another app during a review
  counts after a short grace period (5 s). Anki Bully only asks whether *Anki*
  is the active app, never which other app you switched to.
- **Four personalities:** Friendly, Strict, Ruthless and Custom (below).
- **Gentle delivery.** A small notice over Anki that never takes keyboard
  focus, at most one every 30 s by default. Optional: OS notifications, spoken
  messages in your computer's own voice, repeat reminders, escalation.
- **Breaks.** Tools → Anki Bully → Take a 1-, 5- or 10-minute break, and
  nothing is detected until it's over.
- **Focus Report (opt-in).** Your estimated focus time, detected
  distractions, review attempts and trends for today, 7 days, 30 days or all
  time.
- **Settings window** with previews (Tools → Anki Bully → Settings…). No JSON
  editing needed.

What it doesn't do: it doesn't watch you, doesn't detect your phone on its
own (an optional phone companion, off by default, works with the Card Bully
iPhone app, in limited beta from 0.4.0b1), and can't tell whether
you were really paying attention. See [Known limitations](#known-limitations).

## Installation

Requires **Anki 25.07 or newer** on Windows, macOS or Linux. Nothing else to
install: Anki provides everything the add-on uses.

**From AnkiWeb** (once published): in Anki, Tools → Add-ons → Get Add-ons…,
enter the add-on's code from its AnkiWeb page, then restart Anki.

**From a file:** download `anki_bully-<version>.ankiaddon` from the
[GitHub releases](https://github.com/johnivanov04/Anki-Bully/releases), check
its SHA-256 checksum if you like (listed with the release), then Tools →
Add-ons → Install from file… and restart Anki.

> **⚠️ Install only one copy.** The AnkiWeb version and the file version
> install into different folders, and Anki doesn't stop you from having
> both. If you do, **two copies run at once**: you get every message twice,
> and each copy has its own settings and saved data. Pick one way and stick
> with it. If you switch, remove the other copy first (Tools → Add-ons,
> select it, Delete), and note that the new copy starts with default settings
> and no saved data.

## Getting started

1. Start reviewing as usual. If you stop answering for a while, or switch to
   another app, a short message appears over Anki.
2. Open **Tools → Anki Bully → Settings…** to choose a personality, see
   example messages, test the voice and notifications, and adjust timing.
3. Need a pause? **Tools → Anki Bully → Take a 5-minute break.**
4. Want numbers? Turn on **Save focus analytics** in Settings → Your data,
   then open **Tools → Anki Bully → Focus Report…** after a few sessions.

**Tools → Anki Bully → Enabled** switches the whole add-on off and on.

## Personalities

| | |
|---|---|
| **Friendly** (default) | Encouraging, gentle reminders. |
| **Strict** | Direct, firm accountability. No insults. |
| **Ruthless** | Humorous insults and aggressive reminders, **with profanity**. Never used unless you pick it. No slurs, threats or self-harm references. |
| **Custom** | Only your own messages (Settings → Personality → Your messages). Friendly ones fill in where you have none. |

You can also add your own lines to any personality. Messages are always about
the kind of distraction that happened (inactivity or switching away).

## Voice and notifications

Both are off by default (Settings → Alerts):

- **Read messages aloud** uses your operating system's built-in, offline
  voices through Qt's text-to-speech. It never talks over card audio or
  itself. Use **Test voice** to check it works on your computer. On Linux it
  needs speech-dispatcher; if no voice is available, Anki Bully says so and
  carries on without speech.
- **OS notifications when Anki is in the background** (experimental) use
  Qt's system-tray notifications, and show an Anki Bully icon in the menu bar
  or tray during reviews. Use **Test notification**. If your desktop has no
  tray (for example GNOME without an extension), the message is shown in Anki
  when you come back instead. Your system's notification settings for Anki
  apply.

## Focus analytics

Off by default. Turn on **Save focus analytics on this computer** in Settings
→ Your data. The Focus Report then shows, per period:

- study time, **estimated** focus time and focus rate
- **detected** distraction incidents, and distractions per study hour
- the longest estimated focus streak
- review attempts (cards graded) and messages delivered
- a trend chart, distractions by type, and how soon you resumed after a message
- comparisons with the previous period, once both have enough data

"Estimated focus" means study time in which no distraction was *detected*. It
isn't measured attention, and a hard card can look like inactivity. Every
number is defined in [docs/ANALYTICS.md](docs/ANALYTICS.md). From the same tab
you can export everything as CSV or delete it.

**Remember learned timings between sessions** (also off by default, and
independent of analytics) keeps the adaptive inactivity timings when Anki
restarts. Otherwise they're kept in memory and start over.

## Privacy

Anki Bully runs entirely on your computer.

- **Never:** camera, microphone, screen capture, keystroke logging, or
  tracking which apps or websites you use.
- **No network** requests, no cloud services, no telemetry, no account.
  The one exception is the optional phone companion (off by default; for
  the Card Bully iPhone app, in limited beta): when you turn it on, it
  accepts connections only from your paired phone on your local network,
  and only while you review or pair.
- **No flashcard content:** card and note content, deck names and card IDs
  are never stored or logged. Only review timing is used.
- **Opt-in storage only.** By default nothing is saved except your settings
  (by Anki) and Anki's add-on log (timings and counts, never message text).
  Focus analytics and remembered timings are stored only if you turn them
  on: per profile, in the add-on's own folder, never synced, never in your
  collection. Turning them off stops saving at once; delete them any time.
- **Removal:** removing the add-on moves its folder, including any saved
  data, to your system's Trash.

Details: [docs/PRIVACY.md](docs/PRIVACY.md).

## Platform compatibility

| Platform | Automated tests (CI) | Checked by hand |
|---|---|---|
| **macOS** | Pass on Anki 25.7.5 and 26.9.4 | Yes, on Anki 26.9.4: detection, notices, OS notifications, speech, settings, Focus Report and export |
| **Windows** | Pass on Anki 25.7.5 and 26.9.4 | **Not yet.** Speech, OS notifications and native look and behavior are unverified |
| **Linux** | Pass on Anki 25.7.5 and 26.9.4 | **Not yet.** Speech (needs speech-dispatcher), OS notifications (need a system tray) and native look and behavior are unverified |
| **Anki versions** | 25.07 and newer; tests cover 25.7.5 (Qt 6.9) and 26.9.4 (Qt 6.11) | |

The automated tests run real Qt offscreen on all three systems: detection,
settings, the Focus Report, storage, export and window layout. They can't
hear speech, see notifications or judge how the windows look, so "not yet"
above means nobody has confirmed those on that platform. Reports are very
welcome.

## Known limitations

- **Estimates, not measurements.** A detected distraction isn't proof of
  one, and the Focus Report can't measure attention or learning.
- **Detection checks about once a second.** A switch away counts after its
  grace period.
- **Minimizing Anki without switching apps** isn't a switch away (inactivity
  still applies). **Any Anki window in front** (Browse, Edit, …) pauses
  detection.
- **OS notifications are experimental**, and each one stays in your
  system's notification history.
- **Anki's own short notices** (for example "Card buried") replace Anki
  Bully's notice, and vice versa.
- **Saving settings that change detection** restarts the tracker. The card
  on screen at that moment isn't counted in analytics.
- **Sessions over midnight** count for the day they started.
- **Adaptive parameters are provisional** engineering defaults.

The full list is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#known-limitations-phase-2).

## Troubleshooting

- **No messages at all:** check Tools → Anki Bully → Enabled, then Settings
  → Alerts → "Intervene when I get distracted". Detection pauses while
  another Anki window (Browse, Edit) is in front and during a break.
- **No voice:** Settings → Alerts → Test voice says why (for example "Voice is
  unavailable: …"). On Linux, install `speech-dispatcher` and a voice
  (`espeak-ng`), then restart Anki.
- **No OS notification:** use Test notification. Allow notifications for
  Anki in your system settings. Without a system tray, messages appear in
  Anki when you return.
- **Focus Report empty:** analytics are off by default (Settings → Your
  data), and sessions shorter than 10 seconds aren't saved.
- **The add-on log:** Anki keeps it in its data folder, under
  `logs/addons/<add-on folder>/`. It holds timings and counts only, never
  message text or card content, so it's safe to attach to a bug report.
  - macOS: `~/Library/Application Support/Anki2`
  - Windows: `%APPDATA%\Anki2`
  - Linux: `~/.local/share/Anki2`

## Feedback and bug reports

Please use [GitHub issues](https://github.com/johnivanov04/Anki-Bully/issues).
The bug report form asks for your Anki version, operating system and the
add-on log. Feature ideas are welcome too. For security problems, see
[SECURITY.md](SECURITY.md). To contribute code, see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Development

```bash
python3.12 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip && python -m pip install --group dev
ruff check . && ruff format --check . && mypy && pytest
python tools/package_addon.py          # builds dist/anki_bully-<version>.ankiaddon
```

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) (setup, real-Qt tests, isolated
headless Anki runs, manual checklist), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
[docs/RELEASE.md](docs/RELEASE.md) and [CLAUDE.md](CLAUDE.md) (rules for AI
coding agents).

## License

[MIT](LICENSE). Anki Bully ships no third-party code: it runs inside Anki
(AGPL-3.0) and uses the Qt/PyQt6 libraries Anki already includes. Development
tools (pytest, Ruff, mypy) are MIT-licensed and aren't part of the add-on.
