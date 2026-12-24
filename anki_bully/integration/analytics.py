"""Per-profile local data: focus analytics and saved learned timings.

:class:`ProfileData` is created for the open Anki profile by
:mod:`.addon`. The controller reports session events to it (through the
add-on's router); it keeps a :class:`~..core.analytics.SessionRecorder` for
the current review session while analytics are on, and saves snapshots and
the adaptive timing history through a :class:`Worker`, so disk access never
runs on Anki's UI thread.

Both features are opt-in and independent:

- **Analytics** (``analytics_enabled``): a record per review session,
  checkpointed every :data:`CHECKPOINT_SECONDS` and saved when it ends.
  Turning analytics off stops all further analytics writes at once (nothing
  more is queued); saved records stay until deleted.
- **Saved learned timings** (``persist_adaptive_history``): the in-memory
  timing history is restored when the profile opens and saved when it
  changes (at most every :data:`CHECKPOINT_SECONDS`), at the end of each
  session and when the profile closes. Turning it off deletes the saved copy;
  learning continues in memory.

Nothing here may break reviewing: every entry point catches and logs
failures (by exception type only), and storage errors only disable saving.
Log lines hold counts and durations, never content.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Protocol, TypeVar

from ..core.adaptive import TimingHistory
from ..core.analytics import (
    DeliveryReport,
    Observation,
    RecapShown,
    ReviewActivity,
    SessionRecord,
    SessionRecorder,
)
from ..core.common import TIMED_PHASES, Clock
from ..core.distraction import DistractionEvent
from ..core.report import Period, Report, build_report, query_range
from ..core.session import EndReason
from ..core.storage import (
    ANALYTICS_FILE,
    TIMINGS_FILE,
    AnalyticsStore,
    StorageError,
    StoreHealth,
    TimingStore,
    database_files,
    delete_database,
    profile_dir,
)

CHECKPOINT_SECONDS = 60.0
"""Most data lost if Anki quits unexpectedly; also the shortest interval between saves."""
CALL_TIMEOUT_SECONDS = 2.0
"""Longest the UI waits for a read (restore, report) before giving up."""
ACTION_TIMEOUT_SECONDS = 10.0
"""Longest the UI waits for export, delete or reset before saying it continues in
the background (it isn't cancelled)."""
CLOSE_TIMEOUT_SECONDS = 3.0
"""Longest a profile switch waits for pending writes."""
UPDATE_HOLD_SECONDS = 60.0
"""Longest writes are held for an add-on update before they go ahead anyway."""

T = TypeVar("T")
WallClock = Callable[[], datetime]
"""Returns the current local time (timezone-aware)."""


def local_now() -> datetime:
    return datetime.now().astimezone()


# -- Worker ----------------------------------------------------------------------------------------


class WorkerClosedError(StorageError):
    """The profile's data was closed (profile switched or add-on turned off)."""

    def __init__(self) -> None:
        super().__init__("this profile's data was closed")


class Worker(Protocol):
    """Runs storage tasks in order, away from the UI thread."""

    def submit(self, task: Callable[[], object]) -> None:
        """Queue a task. Exceptions are logged (by type), never raised."""

    def call(self, task: Callable[[], T], timeout: float) -> T:
        """Run a task after everything queued before it and return its result.

        Raises :class:`TimeoutError` if it doesn't finish in time (it still runs
        later), :class:`WorkerClosedError` if the worker was closed, and
        re-raises the task's own exception.
        """

    def close(self, timeout: float) -> bool:
        """Finish queued tasks, then stop. ``False`` if they didn't finish in time."""


class ThreadWorker:
    """One daemon thread per profile; the SQLite connections live on it."""

    def __init__(self, logger: logging.Logger, name: str = "anki-bully-storage") -> None:
        self._logger = logger
        self._name = name
        self._queue: queue.Queue[Callable[[], object] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._closed = False

    def submit(self, task: Callable[[], object]) -> None:
        if self._closed:
            return
        self._ensure_thread()
        self._queue.put(task)

    def call(self, task: Callable[[], T], timeout: float) -> T:
        if self._closed:
            raise WorkerClosedError()
        done = threading.Event()
        box: dict[str, object] = {}

        def run() -> None:
            try:
                box["result"] = task()
            except BaseException as exc:  # handed back to the caller
                box["error"] = exc
            finally:
                done.set()

        self._ensure_thread()
        self._queue.put(run)
        if not done.wait(timeout):
            raise TimeoutError("storage didn't answer in time")
        if "error" in box:
            error = box["error"]
            assert isinstance(error, BaseException)
            raise error
        return box["result"]  # type: ignore[return-value]

    def close(self, timeout: float) -> bool:
        if self._closed:
            return True
        self._closed = True
        thread = self._thread
        if thread is None:
            return True
        self._queue.put(None)
        thread.join(timeout)
        return not thread.is_alive()

    def _ensure_thread(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name=self._name, daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while True:
            task = self._queue.get()
            if task is None:
                return
            try:
                task()
            except Exception as exc:
                self._logger.warning("Saving focus data failed (%s).", type(exc).__name__)


class InlineWorker:
    """Runs tasks immediately on the calling thread (tests)."""

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger
        self.closed = False

    def submit(self, task: Callable[[], object]) -> None:
        if self.closed:
            return
        try:
            task()
        except Exception as exc:
            self._logger.warning("Saving focus data failed (%s).", type(exc).__name__)

    def call(self, task: Callable[[], T], timeout: float) -> T:
        if self.closed:
            raise WorkerClosedError()
        return task()

    def close(self, timeout: float) -> bool:
        self.closed = True
        return True


WorkerFactory = Callable[[logging.Logger], Worker]


# -- Results for the UI -------------------------------------------------------------------------


@dataclass(frozen=True)
class ReportResult:
    report: Report | None
    """``None`` if the data couldn't be read."""
    problem: str | None = None
    """A plain-language note about the data (unreadable, set aside, newer version)."""


@dataclass(frozen=True)
class DataStatus:
    analytics_on: bool
    timings_saved: bool
    location: Path | None
    """The profile's data folder, or ``None`` if nothing was ever stored."""
    analytics_stored: bool
    timings_stored: bool


# -- Per-profile data ------------------------------------------------------------------------------


class ProfileData:
    def __init__(
        self,
        *,
        user_files: Path,
        profile_name: str,
        history: TimingHistory,
        clock: Clock,
        logger: logging.Logger,
        wall_clock: WallClock = local_now,
        worker_factory: WorkerFactory = ThreadWorker,
    ) -> None:
        self.profile_name = profile_name
        self._user_files = user_files
        self._history = history
        self._clock = clock
        self._logger = logger
        self._wall_clock = wall_clock
        self._worker = worker_factory(logger)
        # Owned by the worker thread after creation:
        self._folder: Path | None = None
        self._analytics: AnalyticsStore | None = None
        self._timings: TimingStore | None = None
        self._row_ids: dict[int, int] = {}
        self._recovery_logged = False
        # UI-thread state:
        self._collect = False
        self._persist = False
        self._restored = False
        self._recorder: SessionRecorder | None = None
        self._record_id = 0
        self._next_record_id = 1
        self._restart_pending = False
        self._session_active = False
        self._last_observation = Observation()
        self._last_checkpoint = 0.0
        self._saved_revision: int | None = None
        self._last_timing_save = 0.0
        self._stale_marked = False
        self._closed = False
        self._generation = 0
        """Bumped when collection stops or analytics are deleted: analytics writes queued
        before then are dropped when they reach the worker, so they can't recreate data."""
        self._timings_generation = 0
        """The same for saved timings (bumped when saving stops or timings are reset)."""
        self._held: list[Callable[[], object]] | None = None
        """Writes held while Anki updates the add-on (see :meth:`pause_for_update`)."""
        self._held_since = 0.0

    # -- Settings ----------------------------------------------------------------------------

    @property
    def collecting(self) -> bool:
        return self._collect

    @property
    def persisting(self) -> bool:
        return self._persist

    def configure(self, *, collect: bool, persist: bool) -> None:
        """Apply the two opt-in settings. Safe to call repeatedly."""
        if self._closed:
            return
        if collect != self._collect:
            self._collect = collect
            if collect:
                self._logger.info("Focus analytics on for this profile.")
                if self._session_active:
                    self._start_record()  # from now on
            else:
                # Stop immediately: no final save, nothing more queued, and saves
                # already queued are dropped.
                self._recorder = None
                self._restart_pending = False
                self._generation += 1
                self._logger.info("Focus analytics off; saved data is kept until deleted.")
        if persist != self._persist:
            self._persist = persist
            if persist:
                self._restore_timings()
                self._save_timings(force=True)
            else:
                self._saved_revision = None
                self._timings_generation += 1
                self._submit(self._delete_timing_files)
                self._logger.info("Learned timings no longer saved; the saved copy was deleted.")

    # -- Session events (from the controller, UI thread) ----------------------------------------

    def session_started(self, observation: Observation) -> None:
        self._session_active = True
        self._last_observation = observation
        if not self._collect:
            return
        recorder = self._recorder
        if recorder is not None and self._restart_pending:
            self._restart_pending = False
            recorder.resume_after_restart(self._clock(), observation)
            return
        self._start_record()

    def observe(self, observation: Observation) -> None:
        self._last_observation = observation
        now = self._clock()
        recorder = self._recorder
        if recorder is not None:
            recorder.observe(now, observation)
            if now - self._last_checkpoint >= CHECKPOINT_SECONDS:
                self._checkpoint(now)
        if self._persist and now - self._last_timing_save >= CHECKPOINT_SECONDS:
            self._save_timings()

    def distraction(self, event: DistractionEvent) -> None:
        if self._recorder is not None:
            self._recorder.distraction(event)

    def review_activity(self, activity: ReviewActivity) -> None:
        if self._recorder is not None:
            self._recorder.review_activity(self._clock(), activity)

    def app_activated(self) -> None:
        if self._recorder is not None:
            self._recorder.app_activated(self._clock())

    def break_started(self) -> None:
        if self._recorder is not None:
            self._recorder.break_started()

    def delivery(self, report: DeliveryReport) -> None:
        if self._recorder is not None:
            self._recorder.delivery(self._clock(), report)

    def phone_usage(self, used_seconds: int) -> None:
        if self._recorder is not None:
            self._recorder.phone_usage(used_seconds)

    def recap_shown(self, report: RecapShown) -> None:
        if self._recorder is not None:
            self._recorder.recap_shown(report)

    def session_ended(self, reason: EndReason) -> None:
        self._session_active = False
        recorder = self._recorder
        now = self._clock()
        if recorder is not None:
            if reason is EndReason.RECONFIGURED:
                # Saving settings restarts the tracker; the record continues (docs/ANALYTICS.md).
                recorder.suspend_for_restart(now)
                self._restart_pending = True
            else:
                self._finish_record(now, reason.value)
        if self._persist:
            self._save_timings()

    def finish_pending_restart(self) -> None:
        """No session followed a configuration restart: end the record there."""
        if self._restart_pending and self._recorder is not None and not self._session_active:
            self._finish_record(self._clock(), EndReason.RECONFIGURED.value)

    # -- Learned timings -----------------------------------------------------------------------

    def ensure_timings_restored(self) -> None:
        if self._persist and not self._closed:
            self._restore_timings()

    def reset_timings(self) -> bool:
        """Forget learned timings in memory and on disk (whether or not saving is on).

        Returns ``False`` if deleting the saved copy is still in progress (it
        finishes in the background, and its outcome is logged). Raises
        :class:`StorageError` if it failed.
        """
        self._history.clear()
        self._saved_revision = self._history.revision if self._persist else None
        self._timings_generation += 1
        return self._action("Resetting learned timings", self._delete_timing_files) is not None

    def _restore_timings(self) -> None:
        if self._restored:
            return
        self._restored = True
        window = self._history.window_size
        try:
            samples, rejected = self._worker.call(
                lambda: self._timing_store(create=False).load(window), CALL_TIMEOUT_SECONDS
            )
        except (StorageError, TimeoutError) as exc:
            self._logger.warning("Couldn't restore learned timings (%s).", type(exc).__name__)
            return
        if rejected:
            self._logger.warning("Ignored %d invalid saved timing(s).", rejected)
        if any(samples.values()):
            self._history.load(samples)
            self._logger.info(
                "Restored learned timings: question %d, answer %d.",
                *(len(samples[phase]) for phase in TIMED_PHASES),
            )
        self._saved_revision = self._history.revision

    def _save_timings(self, *, force: bool = False) -> None:
        revision = self._history.revision
        if not force and revision == self._saved_revision:
            return
        self._saved_revision = revision
        self._last_timing_save = self._clock()
        snapshot = {phase: list(self._history.samples(phase)) for phase in TIMED_PHASES}
        generation = self._timings_generation

        def wanted() -> bool:
            return generation == self._timings_generation

        def write() -> None:
            if wanted():  # checked again just before committing, for in-flight saves
                self._timing_store(create=True).save(snapshot, keep=wanted)

        self._submit(write)

    def _delete_timing_files(self) -> bool:
        store = self._timings
        if store is not None:
            store.close()
        self._timings = None
        folder = self._data_folder(create=False)
        if folder is not None:
            delete_database(folder / TIMINGS_FILE)
        return True

    # -- Analytics records -----------------------------------------------------------------------

    def _start_record(self) -> None:
        today = self._today()
        self._recorder = SessionRecorder(self._clock(), today, self._last_observation)
        self._record_id = self._next_record_id
        self._next_record_id += 1
        self._restart_pending = False
        self._last_checkpoint = self._clock()

    def _checkpoint(self, now: float) -> None:
        recorder = self._recorder
        if recorder is None:
            return
        self._last_checkpoint = now
        self._save(recorder.snapshot(now))

    def _finish_record(self, now: float, reason: str) -> None:
        recorder, self._recorder = self._recorder, None
        self._restart_pending = False
        if recorder is None:
            return
        record = recorder.finish(now, reason)
        if record.worth_saving:
            self._save(record)

    def _save(self, record: SessionRecord) -> None:
        record_id = self._record_id
        mark_stale = not self._stale_marked
        self._stale_marked = True
        generation = self._generation

        def wanted() -> bool:
            return generation == self._generation

        def write() -> None:
            if not wanted():
                return  # queued before collection stopped or the data was deleted
            store = self._analytics_store(create=True)
            if mark_stale:
                marked = store.mark_interrupted()
                if marked:
                    self._logger.info("Marked %d interrupted session(s) as incomplete.", marked)
            # Checked again inside the transaction: an opt-out or deletion while this
            # write is already running rolls it back.
            row_id = store.save_session(record, self._row_ids.get(record_id), keep=wanted)
            if row_id is not None:
                self._row_ids[record_id] = row_id
            if store.health is StoreHealth.RECOVERED and not self._recovery_logged:
                self._recovery_logged = True
                self._logger.warning("Unreadable focus data was set aside; started a new file.")

        self._submit(write)

    # -- Report, export and deletion ---------------------------------------------------------------

    def load_report(self, period: Period) -> ReportResult:
        """Read and aggregate a period (after a fresh checkpoint so it's current)."""
        today = self._today()
        if self._recorder is not None:
            self._checkpoint(self._clock())
        span = query_range(period, today)
        live = self._collect

        def read() -> ReportResult:
            store = self._analytics_store(create=False)
            sessions = store.sessions(span)
            responses = store.responses(span)
            problem = _health_note(store.health)
            report = build_report(period, today, sessions, responses, live_in_progress=live)
            return ReportResult(report, problem)

        try:
            return self._worker.call(read, CALL_TIMEOUT_SECONDS)
        except (StorageError, TimeoutError) as exc:
            self._logger.warning("Couldn't read focus data (%s).", type(exc).__name__)
            return ReportResult(None, "Your focus data couldn't be read. See the add-on log.")

    def export_csv(self, target: Path) -> int | None:
        """Write all saved sessions to exactly ``target``; returns how many.

        ``None`` means the export is still running (writing to a protected
        folder can wait for the system, e.g. a macOS permission prompt); it
        finishes in the background and its outcome is logged. Raises
        :class:`StorageError` if it failed (also logged).
        """
        if self._recorder is not None:
            self._checkpoint(self._clock())

        def export() -> int:
            count = self._analytics_store(create=False).export_csv(target)
            self._logger.info("Exported %d session(s) to a CSV file.", count)
            return count

        return self._action("Exporting focus data", export)

    def delete_analytics(self) -> bool:
        """Delete every analytics record of this profile, including SQLite's side files.

        The current session's record restarts from now (if analytics are on).
        Saves queued before the deletion are dropped, so nothing recorded
        before it can come back. Returns ``False`` if the deletion is still in
        progress (it finishes in the background and is logged); raises
        :class:`StorageError` if it failed.
        """
        self._recorder = None
        self._restart_pending = False
        self._stale_marked = False
        self._generation += 1
        if self._collect and self._session_active:
            self._start_record()

        def delete() -> bool:
            self._row_ids.clear()
            store = self._analytics
            if store is not None:
                store.close()
            self._analytics = None
            folder = self._data_folder(create=False)
            if folder is not None:
                delete_database(folder / ANALYTICS_FILE)
            self._logger.info("Focus analytics deleted for this profile.")
            return True

        return self._action("Deleting focus data", delete) is not None

    def _action[R](self, what: str, task: Callable[[], R]) -> R | None:
        """Run a user-requested storage action, logging failures with their reason.

        Waits up to :data:`ACTION_TIMEOUT_SECONDS`; ``None`` if it's still
        running then (it isn't cancelled).
        """

        def logged() -> R:
            try:
                return task()
            except StorageError as exc:  # messages never contain user content
                self._logger.warning("%s failed: %s.", what, exc)
                raise
            except Exception as exc:
                self._logger.warning("%s failed (%s).", what, type(exc).__name__)
                raise

        try:
            return self._worker.call(logged, ACTION_TIMEOUT_SECONDS)
        except WorkerClosedError:
            self._logger.warning("%s failed: %s.", what, WorkerClosedError())
            raise
        except TimeoutError:
            self._logger.info("%s is taking a while; it continues in the background.", what)
            return None

    def status(self) -> DataStatus:
        def read() -> DataStatus:
            folder = self._data_folder(create=False)
            return DataStatus(
                analytics_on=self._collect,
                timings_saved=self._persist,
                location=folder,
                analytics_stored=bool(folder and database_files(folder / ANALYTICS_FILE)),
                timings_stored=bool(folder and database_files(folder / TIMINGS_FILE)),
            )

        try:
            return self._worker.call(read, CALL_TIMEOUT_SECONDS)
        except (StorageError, TimeoutError):
            return DataStatus(self._collect, self._persist, None, False, False)

    # -- Lifecycle -----------------------------------------------------------------------------

    def pause_for_update(self) -> bool:
        """Anki is about to replace the add-on's folder (an update from AnkiWeb or a file).

        Closes the database files, so nothing is open while Anki moves
        ``user_files`` aside and deletes the old folder (Windows refuses to
        while files are open), and holds new writes until :meth:`resume_after_update`
        (or :data:`UPDATE_HOLD_SECONDS`). Nothing is lost: held writes go
        ahead afterwards, and files reopen when next needed. ``False`` if the
        files couldn't be released in time.
        """
        if self._closed:
            return True

        def release() -> None:
            for store in (self._analytics, self._timings):
                if store is not None:
                    store.close()  # reopened lazily by the next use

        self._held = self._held if self._held is not None else []
        self._held_since = self._clock()
        try:
            self._worker.call(release, ACTION_TIMEOUT_SECONDS)
        except (TimeoutError, StorageError):
            self._logger.warning("Couldn't release focus data files before the update.")
            return False
        return True

    def resume_after_update(self) -> None:
        held, self._held = self._held, None
        for task in held or ():
            self._worker.submit(task)

    def _submit(self, task: Callable[[], object]) -> None:
        if self._held is not None:
            if self._clock() - self._held_since < UPDATE_HOLD_SECONDS:
                self._held.append(task)
                return
            self.resume_after_update()  # the update never reported back; carry on
        self._worker.submit(task)

    def close(self) -> None:
        """Save what's pending (the session record, learned timings) and stop the worker."""
        if self._closed:
            return
        if self._restart_pending:
            self.finish_pending_restart()
        if self._persist:
            self._save_timings()
        self.resume_after_update()  # never drop held writes
        self._closed = True

        def shut() -> None:
            for store in (self._analytics, self._timings):
                if store is not None:
                    store.close()

        self._worker.submit(shut)
        if not self._worker.close(CLOSE_TIMEOUT_SECONDS):
            self._logger.warning("Focus data was still being saved when the profile closed.")

    # -- Worker-thread helpers ------------------------------------------------------------------

    def _data_folder(self, *, create: bool) -> Path | None:
        if self._folder is None:
            self._folder = profile_dir(self._user_files, self.profile_name, create=create)
        return self._folder

    def _analytics_store(self, *, create: bool) -> AnalyticsStore:
        if self._analytics is None:
            folder = self._data_folder(create=create)
            if folder is None:
                return _EMPTY_ANALYTICS
            self._analytics = AnalyticsStore(folder / ANALYTICS_FILE)
        return self._analytics

    def _timing_store(self, *, create: bool) -> TimingStore:
        if self._timings is None:
            folder = self._data_folder(create=create)
            if folder is None:
                return _EMPTY_TIMINGS
            self._timings = TimingStore(folder / TIMINGS_FILE)
        return self._timings

    def _today(self) -> date:
        try:
            return self._wall_clock().date()
        except Exception:  # a broken clock must not stop recording
            return date.today()


def _health_note(health: StoreHealth) -> str | None:
    if health is StoreHealth.RECOVERED:
        return "Earlier focus data couldn't be read and was set aside; new data is saved normally."
    if health is StoreHealth.NEWER_VERSION:
        return "This focus data was saved by a newer version of Anki Bully and can't be shown."
    if health is StoreHealth.UNREADABLE:
        return (
            "Your saved focus data couldn't be read. It's left as it is: it's set aside the "
            "next time a session is recorded, or you can delete it in Settings."
        )
    return None


class _NoAnalytics(AnalyticsStore):
    """Stands in when nothing was ever stored: reads find nothing."""

    def __init__(self) -> None:
        super().__init__(Path("/nonexistent/analytics.sqlite3"))

    @property
    def exists(self) -> bool:
        return False


class _NoTimings(TimingStore):
    def __init__(self) -> None:
        super().__init__(Path("/nonexistent/timings.sqlite3"))

    @property
    def exists(self) -> bool:
        return False


_EMPTY_ANALYTICS = _NoAnalytics()
_EMPTY_TIMINGS = _NoTimings()
