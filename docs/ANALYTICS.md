# Focus analytics: measurement contract

This document defines every number the Focus Report shows and the CSV export
contains. The code follows it (`anki_bully/core/analytics.py` records,
`anki_bully/core/report.py` aggregates), and the tests in
`tests/test_analytics.py` and `tests/test_report.py` check it. Change this
document first when a definition changes.

Analytics are **off by default** (`analytics_enabled`). Nothing below is
recorded until you turn them on.

## What the numbers can and can't say

Anki Bully sees four things during a review session: review events (a
question shown, an answer revealed, a card graded), whether Anki is the
active application, whether one of Anki's own windows is in front, and
whether card audio is playing. Everything here is derived from those.

- **"Estimated focus" is not measured attention.** It is review-session time
  in which no distraction was *detected*. You may have been daydreaming with
  the card on screen, or thinking hard about it while away from the keyboard.
- **A detected distraction is not proven distraction or wasted time.**
  Inactivity means "no review action for longer than the threshold". A hard
  card, a phone call or a conversation look the same. Switching away from
  Anki may have been to look something up.
- **Nothing here measures learning or mastery.** Review attempts count
  grading actions, not cards learned.
- **Intervention responses show timing, not causation.** The time between a
  message and your next review action doesn't show that the message caused
  it.

The report uses "estimated" and "detected" wherever these limits apply.

## Clocks and calendar days

- **All durations use the monotonic clock** (`time.monotonic`), the same one
  detection uses. Changing the system clock, the time zone or daylight saving
  time never changes a measured duration, and durations are never negative.
- **The wall clock is read once per session**, when it starts, only to give
  the session a **local calendar date** (in the time zone in effect at that
  moment). No time of day is stored.
- **A session belongs entirely to the day it started.** A session from
  23:30 to 00:30 counts towards the first day. Sessions are never split, so
  nothing is counted twice.
- Consequences: travelling across time zones or a DST change affects only
  which date later sessions get. A wall clock that is wrong when a session
  starts gives that session the wrong date; its durations are still right.

## Sessions and records

A **review session** is one uninterrupted stretch in Anki's review screen,
as the detection engine defines it (Phase 1). Analytics keep one **session
record** per review session, with these exceptions:

- **Configuration restarts don't create new records.** Saving detection
  settings mid-review ends the tracker's session as `reconfigured` and starts
  a new one immediately. The record simply continues, so a settings change
  never adds a session, an incident or an episode. If no new session starts
  (for example, Anki Bully was switched off), the record ends there.
- **Empty sessions aren't saved:** shorter than 10 s, with no review attempt,
  no incident and no intervention (for example, opening review and leaving
  straight away).
- **Turning analytics on mid-session** starts the record at that moment.
  **Turning them off** stops recording immediately: the current session's
  last saved state stays as it was and is shown as incomplete.

### Status

| Status | Meaning |
|---|---|
| `complete` | The session ended normally and its final totals were saved. |
| `in_progress` | The session is still running (saved every 60 s). |
| `incomplete` | Anki closed unexpectedly, or analytics were turned off, before the final save. Totals are as of the last save (at most about 60 s missing). Missing time is **never estimated or filled in**. |

On the next start, any `in_progress` record left from an earlier run is
marked `incomplete`. The report counts incomplete records and says so.

## Time accounting

Each instant of a session is put in **exactly one** category. The sum of the
five categories equals the session's total duration, by construction, so
nothing overlaps and nothing is negative.

The record samples the session's state about once a second (on the same
timer that runs detection) and at each review event, focus change and break
change. Each interval between two samples gets the category observed at its
**start**, which puts state changes at most about a second late.

Categories, in order of precedence (the first that applies wins):

| Category | When |
|---|---|
| **Break** | An intentional break (Tools → Anki Bully) is in progress. |
| **Unobservable** | Anki didn't run the add-on's timer for longer than 3 s (a progress dialog, a busy or frozen UI), unless a break or a switch away from Anki was already in progress. Nothing can be said about that time. |
| **Detected distraction** | At least one detector episode of an open incident is active (see below). |
| **Excluded** | One of Anki's own windows (Browse, Edit, Deck Options, …) is in front. That's legitimate Anki work, but not reviewing. |
| **Estimated focus** | Everything else: the review screen is in front (or was left less than the grace period ago), and no distraction has been detected. Card audio playback is study time and counts here. |

### Metrics

| Metric | Definition |
|---|---|
| **Total session duration** | From the session's start to its end (or last save), monotonic. = break + unobservable + detected distraction + excluded + estimated focus. |
| **Eligible study duration** | Total − break − excluded − unobservable = estimated focus + detected distraction. The denominator for rates. |
| **Estimated focused duration** | Time in the *estimated focus* category. |
| **Detected distraction duration** | Time in the *detected distraction* category. |
| **Intentional break duration** | Time in the *break* category. Breaks taken outside a review session aren't part of any session. |
| **Excluded duration** | Time in the *excluded* category. |
| **Unobservable duration** | Time in the *unobservable* category. |
| **Focus rate** | Estimated focus ÷ eligible study duration. Undefined (shown as "—") when eligible time is zero. The report only shows rates for at least 5 minutes of eligible time. |

**When a distraction starts counting.** Distraction time starts at
**detection**, not at the start of the underlying episode: when inactivity
passes its threshold, or when the time away passes the focus-loss grace
period. The time before detection (the threshold or grace period itself)
counts as estimated focus. This is deliberate:

- The time before a threshold is normal study by definition. A card that
  takes 50 s of thought shouldn't be partly counted as distraction just
  because the 60th second never came.
- Time already counted is never reclassified, which keeps saved checkpoints
  consistent.

As a result, estimated focus is generous: it includes up to one threshold or
grace period at the start of each detected distraction.

**When it stops.** A detected distraction ends when its episodes end:
- inactivity ends with review activity
- a focus loss ends when Anki is active again
- either ends when a break starts or the session ends

While card audio plays or an Anki window is in front, an inactivity episode
is paused, as in detection.

## Incidents, detector episodes and interventions

These are kept apart, as in the rest of the add-on:

- A **detector episode** is one uninterrupted condition seen by one detector:
  one inactivity period or one absence from Anki. It's counted once, when
  it's detected.
- An **incident** groups episodes that overlap in time into one distraction
  period. Switching away and then also being inactive is one incident with
  two episodes.
- An **intervention** is a message the add-on tried to deliver: an
  incident's first message or a reminder.

| Metric | Definition |
|---|---|
| **Distraction incidents** | Incidents opened in the session. |
| **Detector episodes by type** | Episodes detected, per detector (inactivity, switching away). Their sum can exceed the incident count, because one incident can contain both. |
| **Distraction time by type** | Detected distraction time, attributed to one detector at each instant, so the parts add up to the total exactly. While both are active, the time goes to *switching away*, the more specific signal (as for choosing the message). |
| **Distractions per eligible study hour** | Incidents ÷ (eligible study duration in hours). Undefined when eligible time is zero; the report needs 5 minutes. |
| **Longest estimated focus streak** | The longest unbroken stretch of *estimated focus* within one session. Any other category ends a streak (a break, an Anki window, unobservable time, a detected distraction). In a period: the longest across its sessions. Streaks never span sessions. |
| **Completed review attempts** | Cards graded (Again, Hard, Good or Easy). A card graded twice (for example, relearning) counts twice. Unique cards aren't measured, since card IDs are never stored. This is not a count of cards learned and says nothing about mastery. |
| **Intervention count** | Interventions attempted: first messages plus reminders. Previews from the settings window never count. |
| **Interventions delivered** | Attempts where at least one channel confirmed delivery when it was attempted: the in-app notice was shown, the OS accepted the notification, or speech started. A notice held while Anki was in the background counts when it's shown on your return, unless another channel already delivered that message. The OS accepting a notification doesn't prove it was displayed; that's as far as it can be confirmed. |

**Configuration restarts.** After a settings change restarts detection
mid-distraction, the same distraction is detected again in the continuing
record. It isn't counted as a new incident or episode until you either
review or return to Anki. The card on screen when the restart happens is
unknown to the restarted tracker, so its grade isn't counted as an attempt
or a resumption. The next card is counted normally.

## Intervention responses

How soon review activity followed a message.

- **Unit.** One **sample per incident**, starting at that incident's first
  intervention with confirmed delivery. Reminders and later messages for the
  same incident don't start new samples, so one resumption is never counted
  for several messages.
- **Resumption** is the next **answer reveal or grade** in the same record.
  A question being shown doesn't count, because Anki shows questions on its
  own (after grading, after an edit, when review opens).
- **Returning to Anki** is measured separately: if Anki wasn't the active
  application when the message was delivered, *time back to Anki* is
  measured until Anki is active again. Returning isn't resuming. Many people
  come back and still don't review for a while.

Each sample ends with exactly one outcome:

| Outcome | Meaning | Resume time |
|---|---|---|
| `resumed` | Answer revealed or card graded. | Measured |
| `superseded` | A later incident got a message before resumption. That newer incident gets its own sample. | Not measured |
| `break` | A break started before resumption. | Not measured |
| `session_ended` | The session ended (left review, closed the profile) before resumption. | Not measured |

Samples still open when Anki closes unexpectedly aren't saved.

| Metric | Definition |
|---|---|
| **Time to resume reviewing** | Median resume time over `resumed` samples, with the sample count. Shown for 5 or more samples. |
| **Time back to Anki** | Median return time over samples whose message was delivered while Anki was in the background and Anki became active again, with the count. Shown for 5 or more samples. |
| **Outcome counts** | How many samples ended each way. |

Times are plain elapsed monotonic time from the message to the action.
Previews never create samples.

## Periods and comparisons

| Period | Days included (local dates) | Compared with |
|---|---|---|
| Today | today | yesterday |
| Last 7 days | today and the 6 days before | the 7 days before those |
| Last 30 days | today and the 29 days before | the 30 days before those |
| All time | every saved session | nothing |

Totals for a period are sums over its session records. Rates are computed
from the summed numerators and denominators, never by averaging per-session
rates.

**Comparisons** cover rates only: focus rate (in percentage points) and
distractions per hour. A current period that's still in progress would make
total time look smaller. A comparison appears only when **both** periods
have at least 15 minutes of eligible study time.

**Trend chart.** Estimated focus and detected distraction per day, for the
7- and 30-day periods. For All time, per week (weeks start on Monday) once
the data spans more than 45 days. Days without sessions show as empty.

## Phone companion (Phase 6C)

The optional phone companion (off by default, see [MOBILE.md](MOBILE.md))
adds a third detector on Android and a separate kind of report on iPhone.
None of it changes the definitions above for sessions without a phone, and
sessions saved before Phase 6C read as having no phone data. The phone
numbers are stored in their own columns and shown in their own line of the
report.

**Android: picked phone apps.** The phone reports when one of the apps you
picked on it has been in front for longer than its grace period, and when
that ends. This is a **detector episode** like the other two:

- It's counted once, when the desktop receives it, and it opens or joins an
  incident like any other episode. Phone use plus inactivity is one incident
  with two episodes, so it can't cause a second message.
- Its time is *detected distraction* time, and it starts when the desktop
  receives the report, which is after the phone's grace period (the same
  "starts at detection" rule as above).
- **Precedence:** while several detectors are active, time goes to the phone
  first, then to switching away, then to inactivity. The phone is the most
  specific signal, and the parts still add up exactly.
- The episode ends when the phone reports the app left, the phone turns its
  screen off (dormant), the phone becomes unavailable (lost connection,
  expired lease, revoked permission), a break starts or the session ends.
  An unavailable phone **ends** the episode; it is never counted as
  continuing, and never as focus either: it just stops contributing.

| Metric | Definition |
|---|---|
| **Android-monitored study duration** | Eligible time (estimated focus + detected distraction) during which a paired Android phone confirmed it could observe phone use: connected, during a study session, and either monitoring or reporting its screen off. A subset of eligible time; it says how much of the session the phone could have seen, nothing more. Time when the phone was unavailable isn't monitored time. |
| **Android phone distraction duration** | Detected distraction time attributed to the phone (the precedence above). Part of *detected distraction*, never extra. |
| **Android phone distraction episodes** | Phone episodes detected. Counted with the other episodes per type. |

**iPhone: usage totals.** iOS only reports that the apps you picked have
been used for a **cumulative** total (10, 30, 60, 120 or 180 seconds by
default) since monitoring started. It can't report when use started or
stopped, or whether the phone is being used right now. So an iPhone report
is a **point event**, not an episode:

- It opens no incident, has no duration and never changes the five time
  categories, the focus rate, streaks or responses.
- It may produce one reminder ("nudge") if no incident is open and the
  cooldown has passed. Otherwise it's dropped, never queued for later.
- A total is counted once per session (repeats are ignored), and only if it
  arrives during the session that started it, outside a break.

| Metric | Definition |
|---|---|
| **iPhone usage totals reached** | Distinct totals reported during the session. A count of reports, not a measure of phone time. |
| **Highest iPhone usage total** | The largest total reported in the session (for a period: the largest of any session). It's cumulative use since monitoring started, possibly including time on breaks, and says nothing about when it happened. |
| **iPhone reminders** | Reminders attempted for usage totals. Counted apart from *intervention count* and from responses, which stay desktop and Android only. |

Nothing identifies an app: the phone sends no app names or identifiers, and
the record holds only the numbers above.

## Storage

The records above are what is stored: one row per session, plus one row per
response sample, with no timestamps beyond the local date. Each profile has
its own SQLite database in the add-on's `user_files` folder. The schema,
checkpointing, recovery from corrupted, locked or newer databases, and the
lifecycle are in [ARCHITECTURE.md](ARCHITECTURE.md#local-data-and-the-focus-report-phase-5).
What it means for your privacy, deletion and its limits are in
[PRIVACY.md](PRIVACY.md).

## Persistent learned timings

Separate from analytics, and controlled by its own setting
(`persist_adaptive_history`, off by default). It keeps the existing
adaptive history (up to 100 question and 100 answer durations that passed
the eligibility rules) across Anki restarts for the current profile. Nothing
in this document depends on it. See [ARCHITECTURE.md](ARCHITECTURE.md) and
[PRIVACY.md](PRIVACY.md).
