# Installation and usage (for the AnkiWeb page)

Paste below the description, or link to it.

---

**Install**
1. In Anki: Tools → Add-ons → Get Add-ons…
2. Enter the code `‹ANKIWEB_CODE›`, then OK.
3. Restart Anki.

Requires Anki 25.07 or newer.

**Install only one copy.** If you installed Anki Bully from a file before
(for example from GitHub), delete that copy first (Tools → Add-ons, select
it, Delete). Anki keeps the two in different folders and would run both:
every message twice, and two separate sets of settings and data.

**Use**
- Just review. If you stop answering for longer than usual, or switch to
  another app for more than a few seconds, a short message appears over
  Anki. It never takes keyboard focus; click it to dismiss it.
- **Tools → Anki Bully → Settings…**
  - **Personality:** Friendly, Strict, Ruthless (profanity), Custom; example
    messages; your own messages.
  - **Detection:** learn your pace automatically, the fixed threshold, the
    switching-away grace period.
  - **Alerts:** in-app notice, OS notifications (experimental), read
    messages aloud with Test voice and Test notification, cooldown,
    reminders, escalation.
  - **Your data:** opt-in focus analytics and remembered timings, Focus
    Report, CSV export, delete, reset.
  - **Privacy:** what is and isn't stored.
- **Tools → Anki Bully → Take a 1-/5-/10-minute break** pauses detection.
- **Tools → Anki Bully → Enabled** turns everything off and on.
- **Tools → Anki Bully → Focus Report…** (after turning on analytics in
  Settings → Your data).

**Troubleshooting**
- No voice: use Test voice; it says why. On Linux, install `speech-dispatcher`
  and `espeak-ng`, then restart Anki.
- No OS notification: allow notifications for Anki in your system settings.
  Desktops without a system tray show the message in Anki instead.
- Report problems on GitHub, with your Anki version, OS and the add-on log
  (it contains no card content):
  https://github.com/johnivanov04/Anki-Bully/issues

---
