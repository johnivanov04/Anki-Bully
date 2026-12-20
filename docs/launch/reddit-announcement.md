# r/Anki announcement (draft)

Check the subreddit's rules on self-promotion before posting, and use the
flair it asks for (for example "Add-ons" or "Resources").

**Title:** I made a free add-on that roasts you (politely, or not) when you
drift off mid-review

---

Hi r/Anki! I kept noticing I'd sit on a card for two minutes, or "quickly"
check another tab and come back ten minutes later. So I built **Anki Bully**,
a small, free, open-source add-on that calls you out when that happens.

**What it does**
- Notices when you've stopped answering for longer than *your* usual pace.
  It learns separate timings for questions and answers.
- Notices when you switch to another app mid-review. It only checks whether
  Anki is in front, never which app you opened.
- Pops up a short message over Anki in the personality you pick:
  - **Friendly:** gentle nudges
  - **Strict:** firm, no insults
  - **Ruthless:** opt-in, swears at you, all in good fun; no slurs or threats
  - **Custom:** your own lines
- Optional: reads messages aloud with your computer's built-in voices, and
  OS notifications (experimental).
- Breaks of 1, 5 or 10 minutes that pause everything.
- An opt-in **Focus Report** with estimated focus time, detected
  distractions and trends.

**What it doesn't do**
- No webcam, mic, screen recording, or tracking of what apps or sites you
  use.
- No account, no subscription, nothing sent anywhere. It's local-only.
- It doesn't detect your phone (maybe a companion app one day, no promises).
- It can't know whether you were really paying attention: a hard card can
  look like "inactivity". The numbers are estimates, and it's meant as a
  nudge, not a judge.

It's a **beta** (v0.3.0) for Anki 25.07+. I've used it on macOS. Windows and
Linux pass the automated tests, but nobody has checked the voice,
notifications or general feel on them by hand yet, so reports from those
platforms would really help.

Install it from AnkiWeb *or* from GitHub, not both: two copies would both
run and you'd get every message twice.

- AnkiWeb: https://ankiweb.net/shared/info/‹ANKIWEB_CODE› (code `‹ANKIWEB_CODE›`)
- Source, docs and bug reports: https://github.com/johnivanov04/Anki-Bully

I'd love feedback, especially on the messages. Which personality would you
actually use?

---

Notes for whoever posts it:
- Don't add usage numbers or quotes you don't have.
- Mention that Ruthless contains profanity before anyone screenshots it.
