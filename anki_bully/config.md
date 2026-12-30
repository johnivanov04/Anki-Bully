**Anki Bully settings**

Most people should use the settings window instead of editing this JSON:
**Tools → Anki Bully → Settings…**, or the **Config** button in Tools →
Add-ons. To get this JSON editor from the Add-ons screen, hold **Shift**
while clicking **Config**. Both edit the same settings, and changes made
here are picked up by an open settings window.

*Detection*

- `enabled` (`true`/`false`, default `true`): master switch for the add-on.
  When `false`, no review hooks, signals or timers are registered (only the
  menu stays, so you can turn it back on), nothing is recorded, the
  in-memory timing history is discarded (a remembered copy is kept) and any
  break is cancelled.
- `inactivity_threshold_seconds` (number from 5 to 3600, default `60`): how
  long a review may go without activity (a new question, an answer reveal or
  a grade) before it counts as inactive. With adaptive detection on, this
  fixed value is used until there's enough history (20 clean question or
  answer phases).
- `adaptive_inactivity` (`true`/`false`, default `true`): learn separate
  question and answer thresholds from your own recent review times
  (median + 3 × scaled MAD of the last 100, kept between 25 and 180 seconds).
  Set to `false` to always use `inactivity_threshold_seconds`.
- `focus_loss_detection` (`true`/`false`, default `true`): report when you
  switch away from Anki to another application during a review. Anki's own
  windows (Browse, Edit, ...) never count. Only whether Anki is the active
  application is checked; nothing about other applications is read.
- `focus_loss_grace_seconds` (number from 1 to 300, default `5`): how long
  you can be away from Anki before it counts.

*Interventions*

- `interventions_enabled` (`true`/`false`, default `true`): react to
  distractions. When `false`, distractions are only written to the add-on's
  log.
- `personality` (default `"friendly"`): `"friendly"` (encouraging),
  `"strict"` (firm), `"ruthless"` (insults and **profanity**; only used if
  you choose it here) or `"custom"` (only your own messages).
- `intervention_cooldown_seconds` (number from 0 to 3600, default `30`):
  after a message, no other message is shown for this long. A distraction
  that starts during the cooldown gets its message when the cooldown ends,
  but only if you're still distracted then.
- `escalation` (`true`/`false`, default `false`): from the second
  distraction in a review session, add a line saying how many there have
  been. The count restarts with each session. The personality never changes.
- `persistent_reminders` (`true`/`false`, default `false`): while you stay
  distracted (still away from Anki, or still not reviewing), repeat a short
  "still..." reminder. Reminders stop as soon as you come back or review, and
  during breaks.
- `reminder_interval_seconds` (number from 10 to 3600, default `30`): time
  between reminders. The cooldown still applies.
- `visual_notifications` (`true`/`false`, default `true`): show a small
  notice over Anki's window. It never takes keyboard focus; click it to
  dismiss it. If Anki is in the background, the notice waits until you come
  back.
- `system_notifications` (`true`/`false`, default `false`, experimental):
  while Anki is in the background, try an operating-system notification
  instead (shows an Anki Bully icon in the menu bar/system tray during
  reviews). Falls back to the in-Anki notice where unsupported.
- `voice_interventions` (`true`/`false`, default `false`): also read the
  message aloud with your computer's built-in, offline text-to-speech. Skipped
  while card audio plays or another message is still being spoken.
- `voice_volume` (number from 0 to 1, default `0.8`): speech volume.
- `voice_type` (`"system"` or `"natural"`, default `"system"`): `"system"`
  uses your computer's built-in voice for every message. `"natural"` plays
  AI-generated recordings of the built-in messages where they're installed,
  and uses the system voice for your own messages and anything without a
  recording. Recordings are played locally; nothing is generated or downloaded.
  Released versions don't include any recordings yet, so for now `"natural"`
  uses the system voice too.
- `custom_messages`: your own messages, as lists of text (up to 50 per list,
  200 characters each): `"inactivity"` for inactivity, `"focus_loss"` for
  switching away, `"phone"` for the phone companion, `"any"` for all of them.
  They're mixed into the chosen personality's messages, or used alone with
  `"personality": "custom"`. A `"phone"` message is also used, word for word,
  when an iPhone reports app use this session.
  Example: `{"inactivity": ["Eyes on the card."], "focus_loss": [], "any": [], "phone": []}`

*Phone companion (off by default; beta, for the Card Bully iPhone app)*

- `mobile_companion` (`true`/`false`, default `false`): let one paired iPhone
  with the Card Bully app report distracting app use during reviews, over your
  local network only (no cloud, no account). The iPhone reports only when the
  apps you picked on it reach a total time this session (the add-on also
  understands an Android phone's reports, but there's no Android app). No app
  names, websites or content are
  sent. While it's on, Anki listens for the phone only while you review or
  pair; when it's `false`, nothing listens. Pair in Settings → Detection.
- `mobile_companion_port` (whole number from 1024 to 65535, default `47800`):
  the local network port Anki listens on while you review or pair. Change it
  only if another program uses it.

The pairing key is saved in this profile's folder under `user_files`
(readable only by your user account where the system supports it), never in
this config; unpairing deletes it.

*Your data (both off by default, independent of each other)*

- `analytics_enabled` (`true`/`false`, default `false`): save focus analytics
  for this profile on this computer: per-session totals of study time,
  estimated focus, detected distractions, review attempts, messages and how
  soon you resumed after one. Never card content, deck names, card IDs or
  message text. Shown in **Tools → Anki Bully → Focus Report…**. Setting it
  to `false` stops recording at once; saved data stays until you delete it
  (Settings → Your data).
- `persist_adaptive_history` (`true`/`false`, default `false`): remember the
  learned question and answer timings (bare durations) when Anki restarts.
  When `false`, they're kept in memory only, and any saved copy is deleted.

Analytics and remembered timings are stored in the add-on's `user_files` folder, one folder per profile.
Anki doesn't sync that folder, and removes it with the add-on.

*Breaks:* **Tools → Anki Bully** starts a 1-, 5- or 10-minute break, during
which nothing is detected or said, or ends a break early.

Coming back to Anki after being away ends that distraction: leaving again
counts as a new one, even if you haven't reviewed a card in between.

Changes take effect as soon as you save. If only personality, alert or
message settings changed, a review in progress just continues. If detection
settings changed (or `enabled`), the review session in progress ends and a
new one starts. Either way, the learned timing history, any break, the
cooldown, this session's distraction count and its analytics record are
kept. Turning analytics or remembered timings on or off never restarts a
review. Keys this version
doesn't know are kept when the settings window saves. Invalid values fall back to their defaults and are reported in the
add-on's log (without the text of your custom messages). Anki Bully never
stores card content or personal data.
