**Anki Bully settings**

- `enabled` (`true`/`false`, default `true`): master switch for the add-on.
  When `false`, no review hooks, signals or timers are registered, and the
  in-memory timing history is discarded.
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

Changes take effect as soon as you save. A review session in progress is
ended and a new one starts. The learned timing history is kept. Invalid
values fall back to their defaults and are reported in the add-on's log.
Anki Bully never stores card content or personal data.
