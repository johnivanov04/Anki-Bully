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

## Current status (Phase 0)

The add-on reads its own configuration and writes one line to Anki's add-on
log on startup (`Anki Bully loaded (enabled=True).`). It stores nothing else.
