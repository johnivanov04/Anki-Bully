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

## Current status (Phase 2)

During review sessions the add-on observes the following, and nothing else:

- **Anki's review screen**, through official hooks: when a question,
  answer or grade happens, and how long it took.
- **Whether Anki is the active application**, through Qt's standard
  `applicationState`. It does **not** learn which application you switched
  to, window titles, URLs, or anything typed.
- **Whether one of Anki's own windows** (Browse, Edit, ...) is in front, and
  **whether card audio is playing**. Both are used only to avoid false
  alarms.

What is kept, **in memory only**:

- The current session's counters and per-card timings, discarded when the
  session ends.
- The adaptive **timing history**: up to 100 recent question durations and
  100 answer durations, as bare numbers in seconds. They have no card,
  deck, date or grade attached. The history is cleared when the profile
  closes (switching profiles or quitting Anki) and when the add-on is
  disabled. It is never written to disk.
- Card IDs, only to recognise duplicate events, discarded with the session.

Nothing is written to disk except Anki's own add-on log, at
`~/Library/Application Support/Anki2/logs/addons/anki_bully/` on macOS. It
records lines like:

```
Review session 3 started (fixed inactivity threshold 60 s, adaptive=True, focus-loss grace 5 s).
Question-phase inactivity threshold is now adaptive: 31.2 s (from 20 observations).
Distraction incident 1 in review session 3: focus loss: Anki not active for 5.4 s (grace 5 s, phase=question).
Distraction incident 1 in review session 3 (continued): inactivity: no review activity for 31.5 s (adaptive threshold 31.2 s, phase=question).
Returned to Anki after 95.0 s away.
Review session 3 ended (left_review): 42 review(s) in 12m 05s, avg 15.3 s/card, 1 distraction incident(s) (inactivity signals 1, focus-loss signals 1), timing observations 80 recorded / 3 excluded.
```

Log lines contain only session and incident numbers, durations, counts,
thresholds and the review phase. They contain no card text, deck names, card
or note IDs, grades, or application names. With Anki's add-on debug logging
enabled, extra lines record each phase's duration and whether it was used
for learning. When `enabled` is `false`, no hooks, signals or timers are
registered at all.
