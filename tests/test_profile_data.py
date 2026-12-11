"""ProfileData and its storage worker: ordering, crashes, deletion races, restore rules.

These use real SQLite in a temporary folder. Worker tests use a real thread and
synchronise through ``call()`` (an ``Event`` wait), never ``sleep()``.
"""

from __future__ import annotations

import functools
import logging
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.analytics import Observation, ReviewActivity
from anki_bully.core.common import ReviewPhase
from anki_bully.core.report import DateRange, Period
from anki_bully.core.session import EndReason
from anki_bully.core.storage import (
    ANALYTICS_FILE,
    TIMINGS_FILE,
    AnalyticsStore,
    TimingStore,
    profile_dir,
)
from anki_bully.integration.analytics import (
    CHECKPOINT_SECONDS,
    InlineWorker,
    ProfileData,
    ThreadWorker,
    WorkerClosedError,
    WorkerFactory,
)
from tests.fakes import FakeClock

ALL = DateRange(None, date(2100, 1, 1))
LOG = logging.getLogger("test.profile_data")
NOW = datetime(2026, 3, 10, 9, 0, tzinfo=timezone(timedelta(hours=-5)))


def make(
    tmp_path: Path,
    *,
    profile: str = "User 1",
    history: TimingHistory | None = None,
    clock: FakeClock | None = None,
    worker: WorkerFactory = InlineWorker,
    collect: bool = True,
    persist: bool = False,
) -> ProfileData:
    data = ProfileData(
        user_files=tmp_path / "user_files",
        profile_name=profile,
        history=history or TimingHistory(),
        clock=clock or FakeClock(),
        logger=LOG,
        wall_clock=lambda: NOW,
        worker_factory=worker,
    )
    data.configure(collect=collect, persist=persist)
    return data


def rows(tmp_path: Path, profile: str = "User 1") -> AnalyticsStore:
    folder = profile_dir(tmp_path / "user_files", profile, create=False)
    assert folder is not None
    return AnalyticsStore(folder / ANALYTICS_FILE)


def run(data: ProfileData, clock: FakeClock, seconds: int) -> None:
    for _ in range(seconds):
        clock.advance(1)
        data.observe(Observation())


# -- Worker ---------------------------------------------------------------------------------------


def test_thread_worker_runs_tasks_in_order_and_reads_see_earlier_writes() -> None:
    worker = ThreadWorker(LOG)
    seen: list[int] = []
    for n in range(50):
        worker.submit(functools.partial(seen.append, n))
    assert worker.call(lambda: list(seen), 5.0) == list(range(50))
    assert worker.call(lambda: threading.current_thread().name, 5.0) == "anki-bully-storage"
    assert worker.close(5.0)


def test_thread_worker_failures_are_logged_or_returned(caplog: pytest.LogCaptureFixture) -> None:
    worker = ThreadWorker(LOG)
    worker.submit(lambda: 1 / 0)
    with pytest.raises(KeyError):
        worker.call(lambda: dict[str, int]()["missing"], 5.0)
    assert worker.call(lambda: "still running", 5.0) == "still running"
    assert worker.close(5.0)
    assert "Saving focus data failed (ZeroDivisionError)." in caplog.text


def test_thread_worker_close_finishes_queued_work_then_refuses_more() -> None:
    worker = ThreadWorker(LOG)
    gate = threading.Event()
    done: list[str] = []
    worker.submit(lambda: gate.wait(5.0))
    worker.submit(lambda: done.append("queued before close"))
    gate.set()
    assert worker.close(5.0)
    assert done == ["queued before close"]
    worker.submit(lambda: done.append("after close"))
    assert done == ["queued before close"]
    with pytest.raises(WorkerClosedError):
        worker.call(lambda: None, 0.1)


def test_a_stuck_worker_times_out_instead_of_blocking_anki() -> None:
    worker = ThreadWorker(LOG)
    gate = threading.Event()
    worker.submit(lambda: gate.wait(5.0))
    with pytest.raises(TimeoutError):
        worker.call(lambda: None, 0.05)
    assert not worker.close(0.05)
    gate.set()


def test_an_unused_worker_starts_no_thread() -> None:
    before = threading.active_count()
    worker = ThreadWorker(LOG)
    assert worker.close(1.0)
    assert threading.active_count() == before


# -- Records --------------------------------------------------------------------------------------


def test_an_unexpected_quit_leaves_an_incomplete_session(tmp_path: Path) -> None:
    clock = FakeClock()
    crashed = make(tmp_path, clock=clock)
    crashed.session_started(Observation())
    run(crashed, clock, int(CHECKPOINT_SECONDS) + 30)  # one checkpoint, then Anki dies
    del crashed  # never closed
    (row,) = rows(tmp_path).sessions(ALL)
    assert row.status.value == "in_progress"
    assert row.total_seconds == CHECKPOINT_SECONDS, "nothing after the last save is invented"
    restarted = make(tmp_path, clock=clock)
    report = restarted.load_report(Period.TODAY).report
    assert report is not None
    restarted.session_started(Observation())
    run(restarted, clock, 20)
    restarted.session_ended(EndReason.LEFT_REVIEW)
    statuses = sorted(r.status.value for r in rows(tmp_path).sessions(ALL))
    assert statuses == ["complete", "incomplete"]


def test_records_use_the_local_date_at_the_start(tmp_path: Path) -> None:
    clock = FakeClock()
    data = make(tmp_path, clock=clock)
    data.session_started(Observation())
    run(data, clock, 20)
    data.session_ended(EndReason.LEFT_REVIEW)
    (row,) = rows(tmp_path).sessions(ALL)
    assert row.local_date == date(2026, 3, 10), "local date, not the UTC one"


def test_delete_while_writes_are_queued_never_brings_data_back(tmp_path: Path) -> None:
    clock = FakeClock()
    data = make(tmp_path, clock=clock, worker=ThreadWorker)
    data.session_started(Observation())
    run(data, clock, int(CHECKPOINT_SECONDS) * 3)  # three checkpoints queued
    data.delete_analytics()
    run(data, clock, 10)
    data.session_ended(EndReason.LEFT_REVIEW)
    data.close()
    (row,) = rows(tmp_path).sessions(ALL)
    assert row.total_seconds == 10


def test_profile_switch_with_queued_writes_keeps_them_in_their_profile(tmp_path: Path) -> None:
    clock = FakeClock()
    first = make(tmp_path, clock=clock, worker=ThreadWorker)
    first.session_started(Observation())
    run(first, clock, 25)
    first.session_ended(EndReason.PROFILE_CLOSED)
    first.close()  # waits for the queued write
    second = make(tmp_path, profile="User 2", clock=clock, worker=ThreadWorker)
    second.session_started(Observation())
    run(second, clock, 15)
    second.session_ended(EndReason.LEFT_REVIEW)
    second.close()
    assert [r.total_seconds for r in rows(tmp_path).sessions(ALL)] == [25]
    assert [r.total_seconds for r in rows(tmp_path, "User 2").sessions(ALL)] == [15]


def test_collection_off_writes_nothing_at_all(tmp_path: Path) -> None:
    clock = FakeClock()
    data = make(tmp_path, clock=clock, collect=False)
    data.session_started(Observation())
    run(data, clock, 200)
    data.review_activity(ReviewActivity.GRADE)
    data.session_ended(EndReason.LEFT_REVIEW)
    data.close()
    assert not (tmp_path / "user_files").exists()


def test_a_pending_restart_is_finished_when_nothing_follows(tmp_path: Path) -> None:
    clock = FakeClock()
    data = make(tmp_path, clock=clock)
    data.session_started(Observation())
    run(data, clock, 30)
    data.session_ended(EndReason.RECONFIGURED)
    assert not (tmp_path / "user_files").exists(), "waits for the next session"
    data.finish_pending_restart()
    (row,) = rows(tmp_path).sessions(ALL)
    assert row.end_reason == "reconfigured"
    assert row.total_seconds == 30


def test_storage_status(tmp_path: Path) -> None:
    data = make(tmp_path, collect=False)
    empty = data.status()
    assert empty.location is None
    assert not empty.analytics_stored
    data.configure(collect=True, persist=True)
    status = data.status()
    assert status.analytics_on
    assert status.timings_saved
    assert status.location is not None
    assert status.location.is_dir()
    assert status.timings_stored
    assert not status.analytics_stored


# -- Learned timings ------------------------------------------------------------------------------


def saved_timings(tmp_path: Path) -> dict[ReviewPhase, list[float]]:
    folder = profile_dir(tmp_path / "user_files", "User 1", create=False)
    assert folder is not None
    return TimingStore(folder / TIMINGS_FILE).load(100)[0]


def test_restore_puts_saved_timings_before_newer_ones_in_memory(tmp_path: Path) -> None:
    history = TimingHistory()
    history.add(ReviewPhase.QUESTION, 1.0)
    first = make(tmp_path, history=history, collect=False, persist=True)
    first.close()
    assert saved_timings(tmp_path)[ReviewPhase.QUESTION] == [1.0]
    fresh = TimingHistory()
    fresh.add(ReviewPhase.QUESTION, 2.0)  # learned before the profile's data opened
    make(tmp_path, history=fresh, collect=False, persist=True)
    assert fresh.samples(ReviewPhase.QUESTION) == (1.0, 2.0)
    assert saved_timings(tmp_path)[ReviewPhase.QUESTION] == [1.0, 2.0]


def test_timings_are_saved_when_they_change_at_most_every_checkpoint(tmp_path: Path) -> None:
    clock = FakeClock()
    history = TimingHistory()
    data = make(tmp_path, history=history, clock=clock, collect=False, persist=True)
    data.session_started(Observation())
    history.add(ReviewPhase.ANSWER, 3.0)
    run(data, clock, 1)
    assert saved_timings(tmp_path)[ReviewPhase.ANSWER] == [], "not yet"
    run(data, clock, int(CHECKPOINT_SECONDS))
    assert saved_timings(tmp_path)[ReviewPhase.ANSWER] == [3.0]
    history.add(ReviewPhase.ANSWER, 4.0)
    data.session_ended(EndReason.LEFT_REVIEW)
    assert saved_timings(tmp_path)[ReviewPhase.ANSWER] == [3.0, 4.0], "saved at session end"


def test_invalid_or_newer_saved_timings_are_never_restored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    history = TimingHistory()
    history.add(ReviewPhase.QUESTION, 5.0)
    make(tmp_path, history=history, collect=False, persist=True).close()
    folder = profile_dir(tmp_path / "user_files", "User 1", create=False)
    assert folder is not None
    conn = sqlite3.connect(folder / TIMINGS_FILE)
    conn.execute("INSERT INTO samples VALUES ('question', 5, -3.0)")
    conn.commit()
    conn.close()
    restored = TimingHistory()
    make(tmp_path, history=restored, collect=False, persist=True).close()
    assert restored.samples(ReviewPhase.QUESTION) == (5.0,)
    assert "Ignored 1 invalid saved timing(s)." in caplog.text
    conn = sqlite3.connect(folder / TIMINGS_FILE)
    conn.execute("PRAGMA user_version = 42")
    conn.close()
    newer = TimingHistory()
    make(tmp_path, history=newer, collect=False, persist=True).close()
    assert newer.count(ReviewPhase.QUESTION) == 0


def test_saved_timings_are_per_profile(tmp_path: Path) -> None:
    alice = TimingHistory()
    alice.add(ReviewPhase.QUESTION, 11.0)
    make(tmp_path, profile="Alice", history=alice, collect=False, persist=True).close()
    bob = TimingHistory()
    make(tmp_path, profile="Bob", history=bob, collect=False, persist=True).close()
    assert bob.count(ReviewPhase.QUESTION) == 0


# -- Slow or failing actions and queued writes (Phase 5 finalization) ----------------------------


class Gate:
    """Holds the worker thread busy (like a disk or macOS permission prompt that stalls)."""

    def __init__(self, data: ProfileData) -> None:
        self.event = threading.Event()
        data._worker.submit(lambda: self.event.wait(10.0))

    def release(self) -> None:
        self.event.set()


@pytest.fixture
def quick_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    from anki_bully.integration import analytics

    monkeypatch.setattr(analytics, "ACTION_TIMEOUT_SECONDS", 0.05)


def recorded_session(tmp_path: Path, clock: FakeClock, **kwargs: object) -> ProfileData:
    data = make(tmp_path, clock=clock, worker=ThreadWorker, **kwargs)  # type: ignore[arg-type]
    data.session_started(Observation())
    run(data, clock, 30)
    data.session_ended(EndReason.LEFT_REVIEW)
    return data


def test_a_slow_export_is_still_running_not_failed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, quick_actions: None
) -> None:
    """The reported "Export failed" with a valid CSV: the UI gave up waiting and
    called it a failure while the export went on to write the file."""
    caplog.set_level(logging.INFO)
    data = recorded_session(tmp_path, FakeClock())
    gate = Gate(data)
    target = tmp_path / "focus.csv"
    assert data.export_csv(target) is None, "still running, not an error"
    assert "Exporting focus data is taking a while" in caplog.text
    gate.release()
    data.close()  # waits for the queued export
    assert target.read_text(encoding="utf-8").count("\n") == 2, "header and the session"
    assert "Exported 1 session(s) to a CSV file." in caplog.text
    assert "failed" not in caplog.text


def test_export_failures_are_logged_with_their_reason(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    data = recorded_session(tmp_path, FakeClock())
    from anki_bully.core.storage import StorageError

    with pytest.raises(StorageError, match="FileNotFoundError"):
        data.export_csv(tmp_path / "no" / "such" / "folder.csv")
    assert "Exporting focus data failed: can't write the export (FileNotFoundError)." in caplog.text
    data.close()
    with pytest.raises(WorkerClosedError):
        data.export_csv(tmp_path / "later.csv")
    assert "this profile's data was closed" in caplog.text
    assert str(tmp_path) not in caplog.text, "paths aren't logged"


def test_queued_saves_are_dropped_when_collection_stops(
    tmp_path: Path, quick_actions: None
) -> None:
    clock = FakeClock()
    data = make(tmp_path, clock=clock, worker=ThreadWorker)
    data.session_started(Observation())
    gate = Gate(data)
    run(data, clock, int(CHECKPOINT_SECONDS) * 2)  # two checkpoints queued behind the gate
    data.configure(collect=False, persist=False)
    run(data, clock, 30)
    data.session_ended(EndReason.LEFT_REVIEW)
    gate.release()
    data.close()
    assert not (tmp_path / "user_files").exists(), "turning it off created nothing"


def test_queued_saves_never_bring_deleted_data_back(tmp_path: Path, quick_actions: None) -> None:
    clock = FakeClock()
    data = make(tmp_path, clock=clock, worker=ThreadWorker)
    data.session_started(Observation())
    run(data, clock, int(CHECKPOINT_SECONDS))
    data.load_report(Period.TODAY)  # the first checkpoint is on disk
    gate = Gate(data)
    run(data, clock, int(CHECKPOINT_SECONDS) * 2)  # more checkpoints queued behind the gate
    assert data.delete_analytics() is False, "deletion continues in the background"
    run(data, clock, 10)
    data.session_ended(EndReason.LEFT_REVIEW)
    gate.release()
    data.close()
    (row,) = rows(tmp_path).sessions(ALL)
    assert row.total_seconds == 10, "only time after the deletion"


def test_queued_timing_saves_are_dropped_when_saving_stops_or_is_reset(
    tmp_path: Path, quick_actions: None
) -> None:
    clock = FakeClock()
    history = TimingHistory()
    data = make(tmp_path, clock=clock, history=history, worker=ThreadWorker, persist=True)
    gate = Gate(data)
    history.add(ReviewPhase.QUESTION, 5.0)
    data.session_ended(EndReason.LEFT_REVIEW)  # queues a save behind the gate
    assert data.reset_timings() is False
    history.add(ReviewPhase.QUESTION, 6.0)
    data.configure(collect=False, persist=False)  # queues the deletion of the saved copy
    gate.release()
    data.close()
    folder = profile_dir(tmp_path / "user_files", "User 1", create=False)
    assert folder is None or not (folder / TIMINGS_FILE).exists()
    assert history.samples(ReviewPhase.QUESTION) == (6.0,), "learning goes on in memory"


# -- In-flight writes and read-only access (v0.3.0 audit) ---------------------------------------


def test_an_opt_out_during_a_running_write_rolls_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not just queued writes: one already inside its transaction is rolled back too."""
    from anki_bully.core import storage

    clock = FakeClock()
    data = make(tmp_path, clock=clock)
    data.session_started(Observation())
    real_values = storage._session_values

    def opt_out_midway(record: object) -> dict[str, object]:
        data.configure(collect=False, persist=False)  # the user, while the write runs
        return real_values(record)  # type: ignore[arg-type]

    monkeypatch.setattr(storage, "_session_values", opt_out_midway)
    run(data, clock, int(CHECKPOINT_SECONDS))  # the checkpoint write starts
    data.close()
    folder = profile_dir(tmp_path / "user_files", "User 1", create=False)
    assert folder is not None
    assert AnalyticsStore(folder / ANALYTICS_FILE).sessions(ALL) == [], "rolled back"


def test_the_report_never_writes_with_analytics_off_even_for_a_corrupted_file(
    tmp_path: Path,
) -> None:
    folder = profile_dir(tmp_path / "user_files", "User 1", create=True)
    assert folder is not None
    garbage = b"not a database" * 50
    (folder / ANALYTICS_FILE).write_bytes(garbage)
    data = make(tmp_path, collect=False)
    for period in Period:
        result = data.load_report(period)
        assert result.report is not None
        assert result.report.empty
    assert result.problem is not None
    assert "couldn't be read" in result.problem
    data.close()
    assert sorted(p.name for p in folder.iterdir()) == [ANALYTICS_FILE], "nothing set aside"
    assert (folder / ANALYTICS_FILE).read_bytes() == garbage


def test_writes_held_for_an_update_go_ahead_even_if_it_never_reports_back(
    tmp_path: Path,
) -> None:
    from anki_bully.integration.analytics import UPDATE_HOLD_SECONDS

    clock = FakeClock()
    data = make(tmp_path, clock=clock)
    data.session_started(Observation())
    run(data, clock, 30)
    assert data.pause_for_update()
    run(data, clock, 30)  # the checkpoint at 60 s is held
    assert not (tmp_path / "user_files").exists()
    run(data, clock, int(UPDATE_HOLD_SECONDS))  # no "did install": the next write releases it
    (row,) = rows(tmp_path).sessions(ALL)
    assert row.total_seconds == 120
    data.close()
