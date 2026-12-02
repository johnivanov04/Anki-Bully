**Anki Bully settings**

- `enabled` (`true`/`false`, default `true`): master switch for the add-on.
  When `false`, no review hooks or timers are registered.
- `inactivity_threshold_seconds` (number from 5 to 3600, default `60`): how
  long a review session may go without review activity (a new question, an
  answer reveal or a grade) before it counts as inactive.

Changes take effect as soon as you save. A review session in progress is
ended and a new one starts. Invalid values fall back to their defaults and are
reported in the add-on's log. Anki Bully never stores card content or personal
data in its configuration.
