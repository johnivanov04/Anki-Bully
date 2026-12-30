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

## What Anki Bully may store

Only what you turn on, only on this computer, and deletable at any time:

- **Your settings**, stored by Anki in the add-on's `meta.json` (as for every
  add-on), including your custom messages.
- **Focus analytics** (Phase 5, off by default): one record of totals per
  review session. Details below.
- **Remembered learned timings** (Phase 5, off by default): the adaptive
  history of bare question and answer durations.
- **A paired phone's key** (phone companion, off by default): see below.

These stores live in the add-on's `user_files/` folder, separately per
Anki profile. They're never written to your collection.

## Phone companion (Phase 6C, off by default)

The desktop side of an optional phone companion exists on the
`feature/mobile-companion` development branch (add-on 0.4.0b1), with an
iPhone app, **Card Bully**, in `mobile/ios/` (Phase 7; not released: prepared
for a limited TestFlight beta in Phase 8).
The public, plain-language privacy policy for both is `site/privacy/`
(not published yet). With the setting off (the default), the add-on opens
no network connection or listener and does no discovery of any kind; a
test checks this.

When you turn it on (Settings → Detection → Phone companion):

- **It only listens when it has to:** while a pairing window is open, or
  during a review session that isn't on a break. The listener closes on
  breaks, when the session ends, when you turn the setting off, on profile
  switch and when Anki quits.
- **Your own network only.** It listens on this computer's local-network
  address (never all interfaces, never through port forwarding or UPnP)
  and drops connections from anything that isn't a local or private
  address. That isn't treated as trust: every connection must prove it
  holds your phone's key.
- **Encrypted and authenticated.** TLS 1.2 with a pre-shared key and a
  fresh key exchange for every connection (ECDHE-PSK, ChaCha20-Poly1305),
  from Python's standard `ssl` module. It changes nothing about Anki's own
  networking or certificate checks. Events carry sequence numbers, so a
  recorded event can't be replayed; events from an earlier session or from
  a break are ignored.
- **Pairing is explicit.** The pairing window shows a QR code (or a typed
  code) that works once and expires after 2 minutes, and you confirm a
  six-digit code shown on both screens. Anyone who sees the QR code or the
  typed code while it's valid could try to pair, which is why it expires
  and needs your confirmation. One phone per Anki profile; pairing another
  replaces it.
- **What the phone sends:** whether one of the apps *you picked on the
  phone* is in front (Android), how many seconds those apps have been used
  this session (iPhone), and whether the phone can tell (monitoring, screen
  off, or unavailable with a fixed reason code). The message format can't
  carry app names, app identifiers, websites, notifications or free text;
  the desktop rejects anything else.
- **What the desktop sends:** whether you're studying, on a break or idle,
  a random session number, and how long the phone may keep monitoring
  without hearing from it (45 seconds). Nothing about your cards, decks or
  messages goes to the phone.
- **What's stored:** one small file per profile,
  `user_files/profiles/<key>/companion.json`, holding a random device
  identifier and the 32-byte key. Nothing in it identifies you or the
  phone. It's never put in Anki's config, the analytics database or the
  log, and the pairing window's code is never logged.
- **Unpair** deletes that file and closes any open connection at once; the
  phone's copy of the key stops working. Removing the add-on moves the file
  to the Trash with the rest of the add-on's folder. **Delete all focus
  data** doesn't touch the pairing; use Unpair.
- **What it records:** with focus analytics on, the phone's numbers are
  stored as separate totals per session ([ANALYTICS.md](ANALYTICS.md)), never
  a history of phone activity.

**Limits of the key file.** The operating systems don't give an add-on a
dependable, dependency-free keychain, so the key is a plain file:

- On macOS and Linux it's readable only by your user account (mode 0600),
  written atomically and never through a link. On Windows it relies on
  the per-user permissions of Anki's data folder.
- Any program running as you can read it, and so can your backups (for
  example Time Machine). Someone with that key could pretend to be your
  phone on your local network, which could make Anki Bully show you a
  message. It can't read anything from the add-on or the computer.
- If you think the key was copied, Unpair (or pair again), which replaces
  it.

**iPhone: monitoring may outlast the session.** Phase 6B tests on a real
iPhone showed that iOS doesn't let a suspended app receive the desktop's
"stop" reliably. The iPhone app's monitoring is therefore a local schedule
*you* start on the phone, and it may keep counting usage until that schedule
ends even if the desktop has gone away. The iPhone app (Phase 7) implements
these rules; their release is subject to the physical-device checks in
`mobile/ios/release/TESTFLIGHT.md`:

- you start it on the phone, for a duration you choose, and it shows when it
  ends;
- a Stop button ends it at once;
- it never runs without an end time, and the desktop can't extend it;
- the desktop ignores reports from an ended, paused or different session;
- the app explains this before the first use.

App blocking on the phone (optional "strict focus") is **compiled out of the
Card Bully 0.4.0 beta**; the app only clears a block an earlier development
build left behind. If it returns, it is started, timed and stopped only on the
phone: the desktop can't turn it on, extend it or promise to lift it, and the
public policy is updated first. On the iPhone, the chosen apps are kept only as
Apple's unreadable tokens; the key and the computer's address are in the
Keychain (this device only, not synced). iOS may keep that Keychain item
after the app is deleted; unpairing makes it useless. See [MOBILE.md](MOBILE.md) and
[MOBILE-6B.md](MOBILE-6B.md).

## Current status (Phase 5)

During review sessions the add-on observes the following, and nothing else:

- **Anki's review screen**, through official hooks: when a question,
  answer or grade happens, and how long it took.
- **Whether Anki is the active application**, through Qt's standard
  `applicationState`. It does **not** learn which application you switched
  to, window titles, URLs, or anything typed.
- **Whether one of Anki's own windows** (Browse, Edit, ...) is in front, and
  **whether card audio is playing**. Both are used only to avoid false
  alarms (and to avoid talking over card audio).

What is kept **in memory** (and only there, unless you turn on one of the
stores described below):

- The current session's counters and per-card timings, discarded when the
  session ends.
- The adaptive **timing history**: up to 100 recent question durations and
  100 answer durations, as bare numbers in seconds. They have no card,
  deck, date or grade attached. The in-memory copy is cleared when the
  profile closes (switching profiles or quitting Anki) and when the add-on
  is disabled. It's written to disk only if you turn on **Remember learned
  timings** (see below).
- Intervention state: when the last message was shown (for the cooldown),
  how many distractions and messages this review session has had (for
  escalation and reminders), whether the current distraction has had its
  message yet, and at most one message waiting to be shown when you return
  to Anki. These are timestamps, counts and incident numbers only. They
  survive saving the config, and are cleared on profile close and when the
  add-on or its interventions are disabled.
- Break state: when the current break ends. Cancelled on profile close.
- Card IDs, only to recognise duplicate events, discarded with the session.

### Focus analytics (off by default)

Turn on **Save focus analytics on this computer** (Tools → Anki Bully →
Settings… → Your data, or `analytics_enabled`). Then, for each review
session, Anki Bully saves one record with:

- the **local date** the session started (no time of day);
- durations: total, estimated focus, detected distraction (in total and per
  detector), breaks, time in other Anki windows, time Anki was busy, and the
  longest estimated focus streak;
- counts: review attempts (grades), distraction incidents, detector episodes
  per detector, messages attempted and delivered, reminders;
- for each distraction that got a message: which detector, how it ended
  (resumed, a break, left review, another distraction), whether Anki was in
  the background, and the seconds until you returned to Anki and resumed
  reviewing;
- whether the record is complete, and why the session ended (`left_review`,
  `profile_closed`, `reconfigured`).

It never contains card or note IDs, card content, deck names, grades or
answers, message text (built-in or yours), application names, websites,
times of day, your profile name or any identifier that could link you
across devices. The definitions are in [ANALYTICS.md](ANALYTICS.md).

While a session runs, its record is saved about once a minute so an
unexpected quit loses at most a minute. Records left unfinished are marked
incomplete; missing time is never filled in.

**Turning it off** stops recording immediately: nothing more is written. The
records already saved **stay until you delete them** (Your data → **Delete
focus data…**), and the Focus Report keeps showing them, marked as saved
data. **Export CSV…** writes a copy to a file you choose; that copy is yours
to manage.

### Remembered learned timings (off by default)

Turn on **Remember learned timings between sessions** (Your data tab, or
`persist_adaptive_history`). The adaptive history described above (bare
durations, up to 100 per side, nothing else) is then saved for this profile
when it changes (at most once a minute), when a session ends and when the
profile closes, and restored when the profile opens. It's independent of
analytics: either can be on without the other.

**Turning it off** deletes the saved copy at once; learning continues in
memory. **Reset learned timings…** forgets them in memory and on disk.

### Where it's stored, and for how long

```
<Anki add-ons folder>/<add-on>/user_files/
  profile-key.salt                   random, created on first use
  profiles/<key>/analytics.sqlite3   focus analytics
  profiles/<key>/timings.sqlite3     remembered learned timings
  profiles/<key>/companion.json      paired phone's key (phone companion)
```

- **One folder per profile.** `<key>` is a hash of the profile name with a
  random per-installation salt, so the folder doesn't reveal the profile
  name, and the same profile name on another computer gets a different key.
  The settings window shows the exact folder (Your data → Where it's
  stored).
- **Never in your collection, never synced.** Anki's sync covers your
  collection and media, not add-on folders. Each computer keeps its own
  data.
- **Kept across add-on updates** (Anki preserves `user_files`).
- **Removing the add-on** moves its whole folder, including this data, to
  your system's Trash (Anki uses the Trash for add-on removal). Empty the
  Trash to remove it for good. Anki Bully stops the moment you remove it,
  so it can't write anything afterwards. An add-on update keeps the data
  (Anki preserves `user_files`); Anki moves the old program files to the
  Trash.
- **Reading never writes.** Opening the Focus Report or the Your data tab
  opens the data read-only. With analytics off, nothing on disk changes,
  even if a file turns out to be damaged.
- **Deleting** removes the database file and every file SQLite keeps next
  to it (`-journal`, `-wal`, `-shm`), plus any copy set aside because it was
  unreadable. Saves still queued from before the deletion are dropped, so
  nothing from before it comes back. Deletion applies to the current
  profile only.
- **Turning a store off** stops it at once. Saves still queued from before
  are dropped, a save already running is rolled back, and turning Anki
  Bully off in the same step makes no final save.
- **Exports** are written only to the file you choose in the save dialog.
  A failed export never destroys a file it was replacing.
- **Release packages never contain local data.** `tools/package_addon.py`
  includes only an allowlist of the add-on's own files, and Git ignores the
  data files.
- **Limits.** Deleting can't reach copies outside the add-on: your
  computer's own backups (for example Time Machine) may contain earlier
  versions of the folder, a renamed or deleted Anki profile leaves its
  folder behind until you remove the add-on, and exported CSV files are
  yours to delete.
- **Anki's add-on log** (below) is separate. It holds the same kind of
  content-free lines it always did, never message text, and deleting focus
  data doesn't clear it.

### Interventions

- **Messages** are chosen from the built-in library or your
  `custom_messages`. Your custom messages are stored by Anki with your other
  add-on settings (`meta.json` in the add-on folder). Anki Bully never writes
  them to its log, not even in configuration warnings.
- **In-app notices** use Anki's own tooltip, inside Anki's window.
- **OS notifications** (off by default) are handed to your operating
  system's notification service, which may keep them in its notification
  history (for example, macOS Notification Center) until you clear them.
- **Settings window** (Tools → Anki Bully → Settings…): edits the same
  settings Anki stores for the add-on, and nothing else. Its **Privacy** tab
  summarizes this page, and a test checks the code against it: no network
  APIs except the phone companion's listener (`integration/companion_link.py`,
  which may only listen locally), no camera, microphone or screen-capture
  APIs and no subprocesses anywhere,
  and file access only in the storage module (`core/storage.py`, which only
  writes the stores above and a CSV export you ask for). **Test voice** and **Test notification**
  speak or show a sample locally. They don't count as distractions and
  aren't recorded anywhere.
- **Speech** (off by default) uses Qt's text-to-speech with your operating
  system's built-in, local voices. The add-on never sends text to an online
  speech service, and never passes message text to a shell or another program.
- **Natural voice** (Phase 5.2B, a choice under Speech; the system voice is
  the default). These are **AI-generated recordings** made in advance with
  Chatterbox Turbo (Resemble AI) and played from the add-on's own folder
  with Qt Multimedia. Nothing is generated, downloaded or sent anywhere while
  you use Anki, and no AI model runs on your computer. The add-on uses only
  Qt Multimedia's playback classes; a test forbids its recording and capture
  classes. Which message was spoken isn't recorded or logged. Your own
  messages always use the system voice. Recordings are verified against
  their checksums before playing; the add-on only reads them. Released
  packages don't contain any recordings yet (see [VOICE.md](VOICE.md)).
- How soon you resume after a message is recorded only with focus
  analytics on, as described above. Persistent reminders (off by default)
  only check whether the same distraction is still going (Anki still in the
  background, or still no review activity), and use nothing beyond the
  signals listed above.

With both Phase 5 stores off, nothing is written to disk except Anki's own
add-on log, at
`~/Library/Application Support/Anki2/logs/addons/anki_bully/` on macOS. It
records lines like:

```
Review session 3 started (fixed inactivity threshold 60 s, adaptive=True, focus-loss grace 5 s).
Distraction incident 1 in review session 3: focus loss: Anki not active for 5.4 s (grace 5 s, phase=question).
Intervention for distraction incident 1 in review session 3 (focus_loss, friendly, custom message, escalation level 1): held until Anki is active.
Returned to Anki after 95.0 s away.
Break started (5 minutes). Distraction detection paused.
Review session 3 ended (left_review): 42 review(s) in 12m 05s, avg 15.3 s/card, 1 distraction incident(s) (inactivity signals 1, focus-loss signals 1), timing observations 80 recorded / 3 excluded.
```

Log lines contain only session and incident numbers, durations, counts,
thresholds, the review phase, the personality, and which delivery channels
were used. They contain no message text, card text, deck names, card or
note IDs, grades, or application names. With Anki's add-on debug logging
enabled, extra lines record each phase's duration and whether it was used
for learning. When `enabled` is `false`, no hooks, signals, timers or menu
are registered at all.
