# Natural voice (Phase 5.2B)

**Status:** playback infrastructure and private development integration.
**No natural-voice recordings are distributed.** Redistribution of the
chosen voice is waiting on written permission from Resemble AI (see
[Licensing](#licensing-status)). Until then every public build has the
system voice only, and the natural voice reports "isn't installed".

## What it is

"Natural voice (AI-generated)" plays recordings of Anki Bully's built-in
messages that were made **in advance** with Chatterbox Turbo, an AI
text-to-speech model by Resemble AI, using the model's built-in default
voice. At runtime nothing is generated or downloaded: the add-on plays
local audio files with Qt Multimedia, which Anki already ships. There is no
AI model, network access, account or API key at runtime.

Settings discloses this in one line under the voice choice ("AI-generated
voice; …") with the full explanation in the tooltip, which screen readers
also get. Voice alerts stay off by default, and the default voice is the
system voice.

## Playback

`integration/voice.py`:

- **`VoiceChannel`**: the one voice channel, shared by live interventions
  and Settings previews (owned by `addon.py`, released only in
  `teardown()`). It wraps the system `QtSpeaker` and a recording player and
  keeps one busy state across both, so a recording and system speech never
  overlap and a new message never starts while either is busy (it's skipped
  and still shown as a notice, as before).
- **`QtClipPlayer`**: `QMediaPlayer` + `QAudioOutput` from
  `PyQt6.QtMultimedia`. `aqt.qt` doesn't re-export Qt Multimedia, so it's
  imported directly (the second documented exception, after
  `QtTextToSpeech`), lazily, the first time a recording is needed. On
  `ImportError` (for example Linux without `libpulse`) the natural voice is
  unavailable and the system voice is used.
- **Busy until** the player reports the end of the clip (`EndOfMedia`), an
  error, or a deadline passes: the clip's length plus 3 s. A clip whose end
  was never reported is stopped explicitly before anything else plays.
- **Signals are handled on the next event-loop turn**, never inside Qt's
  signal, and each carries the clip's generation so a late signal for an
  earlier clip is dropped. Stopping the player inside `errorOccurred`
  crashed Qt 6.11's FFmpeg backend (reproduced 6/6 before the change, 0/6
  after).
- **Volume** is the existing voice volume, applied to `QAudioOutput`.
- **Card audio first.** Anki's `av_player` is never used to play anything
  and its queue is never cleared or changed (a test enforces this: the only
  `av_player` attribute the add-on touches is `current_player`). Before
  speaking, the existing check skips the voice while card audio plays; if
  card audio starts while Anki Bully is speaking (`av_player_did_begin_playing`),
  the voice stops.
- **Cleanup.** Speech stops at session end, profile close, break start,
  disabling, and when settings are saved during a review (the dispatcher is
  replaced). Before an add-on update the player is released so no recording
  file is open (Windows can't replace open files); on removal and teardown
  everything is released.

### Fallback

| Situation | What's heard |
|---|---|
| System voice chosen | System voice, every message |
| A built-in message with a recording | The recording |
| The user's own message (custom), or a custom line mixed into a built-in personality | System voice |
| A built-in message without a recording yet | System voice for the whole message |
| Main message recorded, escalation line recorded | Both recordings, back to back |
| Main message recorded, escalation count above 9 | The recording, then the escalation line in the system voice (never dropped) |
| Recording missing, a symlink, over 2 MB, or failing its checksum | System voice; that line isn't tried again until Anki Bully reloads |
| Qt can't decode or play it (unsupported codec, corrupted audio) | System voice for the rest of the message; after 2 failures in a row, recordings are off until reload |
| No voice installed, invalid index, or no Qt Multimedia | System voice; Settings says why |

## Message mapping

`core/voice.py` (pure Python, tested without Qt):

- **Key** = the first 20 hex digits of `SHA-256(personality + "\0" + text)`.
  Messages have no IDs; the text is the identity. Keys survive reordering,
  differ per personality, and **change when a line is edited**, so an old
  recording can never play for new text: the edited line simply has no
  recording until it's re-recorded.
- **The library** (`library_lines()`) is every built-in line of Friendly,
  Strict and Ruthless (messages, generic messages, reminders, generic
  reminders) plus escalation lines with their counts filled in: level 2
  lines are only used for the second incident (count 2), level 3 lines for
  the third and later (counts 3 to 9 recorded). 156 + 72 = **228 lines**.
  A test pins that number, so a library change is noticed.
- **Spoken parts.** `MessagePicker` now returns each message's parts (the
  main line and any escalation line) with the personality whose line it is,
  or `None` for the user's own text. The text shown and the escalation count
  are unchanged.
- The Custom personality uses Friendly's lines where it has no custom ones,
  so those play Friendly's recordings.

## Asset format

```
anki_bully/voices/natural/
  index.json
  <key>.ogg            one file per recorded line
```

`index.json`:

```json
{
  "format": 1,
  "voice": "Chatterbox Turbo built-in voice (AI-generated)",
  "status": "private-prototype",
  "clips": [
    {"personality": "friendly", "text": "Still with me? …", "file": "05752efbca469bf8a9c9.ogg",
     "sha256": "…64 hex…", "seconds": 4.11}
  ]
}
```

- An entry is used only if its personality and text are a **current**
  library line, its file name is exactly `<key>` plus `.ogg`, `.mp3` or
  `.wav` (no paths), and its checksum and length are well-formed. Other
  entries are ignored and counted ("ignored N outdated or invalid entries"
  in the log).
- Files are read only by `core/storage.py` (the one module that touches
  files), which refuses symlinks and anything outside the voice folder, and
  checks the SHA-256 before each play.
- **Audio:** Ogg Opus, mono, 48 kHz, about 32 kbps; −18 LUFS integrated,
  true peak ≤ −1.5 dBTP; Resemble's Perth watermark intact (the model's
  default; never removed). Decoding was verified with Qt Multimedia on macOS
  in Anki 25.7.5 (Qt 6.9) and 26.9.4 (Qt 6.11); Qt's codec list omits Opus
  even though it decodes, so nothing gates on that list.
- **Size estimate** for the full library of one voice (228 clips), from the
  prototype's average clip sizes: about **3.1 MB** (plain reads) to
  **3.7 MB** (performed reads). Today's package is about 0.1 MB; the package
  size limit is 5 MB.

## Private prototype assets vs approved distributable assets

|  | Private prototype (now) | Approved (after permission) |
|---|---|---|
| Where | `anki_bully/voices/natural/`, installed by `tools/voices/install_private_voice.py` from the voice lab | Same folder, committed |
| `index.json` status | `private-prototype` | `approved` |
| Git | Ignored (`anki_bully/voices/` in `.gitignore`) | The ignore rule is removed |
| Package | Left out, with a notice | Included |
| CI artifacts | Never present (not in Git) | Built from Git |
| Settings tooltip | Says they're private development recordings | No such note |

**The release gate** (`tools/package_addon.py`) needs two keys before any
recording is packaged:

1. the voice folder is listed in `APPROVED_VOICES` (empty now; a test pins
   it), and
2. its `index.json` says `"status": "approved"`.

Then only the index and the clips it lists are packaged, each checked
against its SHA-256 (a mismatch fails the build). Audio anywhere else is
never packaged, and `--check` rejects an archive that contains audio or
`voices/` entries of a voice that isn't approved. The existing allowlist and
safeguards are unchanged.

## Licensing status

| Item | License / status |
|---|---|
| Chatterbox Turbo model and code | MIT (Resemble AI) |
| Perth watermarker | MIT; the watermark stays in every clip |
| Generated audio | Not restricted by the MIT license |
| The built-in default voice | **Provenance and speaker consent undocumented** (resemble-ai/chatterbox issue #603, open) |
| Redistribution in this add-on, including Ruthless profanity | **Permission requested from Resemble AI; not granted yet** |
| Qt Multimedia / FFmpeg | Part of Anki's PyQt6; the add-on ships no media libraries |

Nothing in this repository claims that redistribution permission has been
granted.

**When permission arrives** (in writing, covering redistribution in an
MIT-licensed add-on, speaker consent and the Ruthless lines):

1. Keep a copy of the permission with the release records.
2. Generate the full 228-line library offline (promote the voice lab to
   `tools/voices/`), transcript-check every clip, and set the index status
   to `approved`.
3. Add `natural` to `APPROVED_VOICES` and update the test that pins it.
4. Remove `anki_bully/voices/` from `.gitignore` and commit the recordings.
5. Add a third-party notice (model, voice, watermark) to the package and
   README, and update PRIVACY.md and the AnkiWeb listing.

## Local development

```bash
python tools/voices/install_private_voice.py           # from ./voice-lab
python tools/voices/install_private_voice.py --remove
```

This installs the prototype clips whose transcripts matched word for word
(14 of 228 lines today; one prototype line, an escalation recorded with the
count "three", isn't a library line and is skipped). With the add-on folder
symlinked into Anki, choose **Settings → Alerts → Voice type → Natural
voice**. Lines without a recording use the system voice.

Automated tests never use real or AI-generated speech: they use generated
sine tones and deliberately broken files (`tests/voice_fixtures.py`).

## Platform status

| | macOS | Windows | Linux |
|---|---|---|---|
| Qt Multimedia loads | Yes (both Anki versions) | Yes in CI (run 51175362935, both versions) | Needs `libpulse` (PulseAudio, or PipeWire's compatibility library); without it, system voice. Yes in CI with `libpulse0` |
| Audio output devices on the test machines | 2 (local and CI) | **0** on the CI runners | **0** on the CI runners and in the container |
| Ogg Opus and WAV decode fully (`QAudioDecoder`, no device needed) | Pass, Qt 6.9 and 6.11 | Added after run 51175362935; next CI run | Pass in a Linux container (arm64, Qt 6.11, no device) |
| The add-on's player opens a recording (length, audio stream) and rejects a damaged one | Pass | Rejection passed in CI; Opus loading in the next CI run | Pass in the container |
| End of clip, errors, cancellation, file release, repeated create/destroy | Pass with a real device | Pass in CI without a device | Pass in CI and the container without a device |
| Heard by a person | Yes (private recordings, by the user) | No | No |
| Card audio interaction | Hook verified headless; not yet by ear | Unverified | Unverified |

Without an output device, Qt Multimedia "plays" a valid recording silently
and reports its end on time (checked in the Linux container), just as
system speech is silent there. The tests on device-less runners therefore
prove decoding and playback state, never that anything is heard.

## Manual checks

See DEVELOPMENT.md, rows 94–104.
