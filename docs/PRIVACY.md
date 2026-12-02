# Privacy guarantees

Anki Bully exists to help you focus, not to watch you. These guarantees apply
to every phase of the project. Changes that would weaken them will not be
accepted.

## Anki Bully will never

- Access your **webcam** or **microphone**.
- **Record or capture your screen**, or read the contents of other windows.
- **Log keystrokes** or track which other applications or websites you use.
  Focus detection asks only whether Anki itself has focus.
- **Store, log or transmit card or note content**, deck names, or other
  personal study material.
- Require an **account** or **cloud service**, or send **telemetry**.
- **Modify your Anki collection.** It only reads review timing data Anki
  already keeps.

## What Anki Bully may store (future phases)

All of this is stored locally in the add-on's `user_files/` folder, under your
control, and deletable at any time:

- Aggregate timing statistics, such as typical seconds per card, used for
  adaptive inactivity detection.
- Focus/distraction event counts and timestamps for local analytics.
- Your settings (stored by Anki in the add-on's `meta.json`).

## Mobile companion apps (future)

Optional companion apps will send only minimal events, such as "a distraction
happened at time T", to your desktop over your local network after you pair
them explicitly. They will not send app names, URLs, notification contents or
any other phone data.

## Current status (Phase 1)

The add-on observes Anki's review screen through official hooks and keeps the
current session's statistics **in memory only**. Nothing is written to disk
except Anki's own add-on log. That log, at
`~/Library/Application Support/Anki2/logs/addons/anki_bully/` on macOS,
records lines like:

```
Review session 3 started (inactivity threshold 60 s).
Inactivity detected in review session 3: no review activity for 60.4 s (threshold 60 s, phase=question).
Review session 3 ended (left_review): 42 review(s) in 12m 05s, avg 15.3 s/card, 1 inactivity event(s).
```

Log lines contain only session numbers, durations, counts and the review
phase (question/answer). They contain no card text, deck names, card or note
IDs, or grades. Card IDs are held in memory only, to recognise duplicate
events, and are discarded when the session ends. Grades are not stored. With
Anki's add-on debug logging enabled, one extra line per graded card records
its timings. When `enabled` is `false`, no hooks or timers are registered at
all.
