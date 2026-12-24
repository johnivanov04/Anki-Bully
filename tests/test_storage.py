"""SQLite storage: round trips, schema versions, failures, deletion, export, isolation."""

from __future__ import annotations

import csv
import os
import sqlite3
import stat
import sys
from datetime import date
from pathlib import Path

import pytest

from anki_bully.core import storage
from anki_bully.core.analytics import (
    Category,
    ResponseOutcome,
    ResponseRecord,
    SessionRecord,
    SessionStatus,
)
from anki_bully.core.common import ReviewPhase
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.report import DateRange
from anki_bully.core.storage import (
    ANALYTICS_FILE,
    CSV_COLUMNS,
    KIND_COLUMNS,
    SALT_FILE,
    AnalyticsStore,
    StorageError,
    StoreHealth,
    TimingStore,
    database_files,
    delete_database,
    profile_dir,
)

DAY = date(2026, 3, 10)
ALL = DateRange(None, date(2100, 1, 1))
FL, IA = DistractionKind.FOCUS_LOSS, DistractionKind.INACTIVITY
PH = DistractionKind.PHONE


def record(
    day: date = DAY, status: SessionStatus = SessionStatus.COMPLETE, focused: float = 600.0
) -> SessionRecord:
    return SessionRecord(
        local_date=day,
        status=status,
        end_reason="left_review" if status is SessionStatus.COMPLETE else None,
        total_seconds=focused + 160,
        seconds={
            Category.FOCUSED: focused,
            Category.DISTRACTED: 100.0,
            Category.BREAK: 30.0,
            Category.EXCLUDED: 20.0,
            Category.UNOBSERVABLE: 10.0,
        },
        distracted_by_kind={FL: 70.0, IA: 30.0},
        longest_focus_seconds=240.0,
        review_attempts=42,
        incidents=3,
        episodes={FL: 2, IA: 2},
        interventions=4,
        reminders=1,
        interventions_confirmed=3,
        responses=(
            ResponseRecord(FL, ResponseOutcome.RESUMED, True, 12.5, 8.0),
            ResponseRecord(IA, ResponseOutcome.BREAK, False),
        ),
    )


@pytest.fixture
def store(tmp_path: Path) -> AnalyticsStore:
    return AnalyticsStore(tmp_path / "data" / ANALYTICS_FILE)


# -- Round trips --------------------------------------------------------------------------------


def test_every_detector_has_a_column() -> None:
    assert set(KIND_COLUMNS) == set(DistractionKind)


def test_session_round_trip(store: AnalyticsStore) -> None:
    store.save_session(record(), None)
    (row,) = store.sessions(ALL)
    assert row.local_date == DAY
    assert row.status is SessionStatus.COMPLETE
    assert row.end_reason == "left_review"
    assert row.total_seconds == 760
    assert row.seconds[Category.FOCUSED] == 600
    assert row.seconds[Category.UNOBSERVABLE] == 10
    assert row.distracted_by_kind == {FL: 70.0, IA: 30.0, PH: 0.0}
    assert (row.review_attempts, row.incidents, row.interventions) == (42, 3, 4)
    assert row.episodes == {FL: 2, IA: 2, PH: 0}
    assert (row.reminders, row.interventions_confirmed) == (1, 3)
    responses = store.responses(ALL)
    assert [(r.outcome, r.resume_seconds, r.return_seconds, r.was_away) for r in responses] == [
        (ResponseOutcome.RESUMED, 12.5, 8.0, True),
        (ResponseOutcome.BREAK, None, None, False),
    ]


def test_checkpoints_update_the_same_row_and_replace_responses(store: AnalyticsStore) -> None:
    row_id = store.save_session(record(status=SessionStatus.IN_PROGRESS, focused=60), None)
    assert store.save_session(record(focused=600), row_id) == row_id
    (row,) = store.sessions(ALL)
    assert row.status is SessionStatus.COMPLETE
    assert row.seconds[Category.FOCUSED] == 600
    assert len(store.responses(ALL)) == 2, "responses are replaced, never duplicated"


def test_a_vanished_row_is_written_again(store: AnalyticsStore) -> None:
    row_id = store.save_session(record(), None)
    store.delete()
    assert store.save_session(record(), row_id) != -1
    assert len(store.sessions(ALL)) == 1


def test_reading_filters_by_date_and_reading_nothing_creates_nothing(tmp_path: Path) -> None:
    store = AnalyticsStore(tmp_path / ANALYTICS_FILE)
    assert store.sessions(ALL) == []
    assert not (tmp_path / ANALYTICS_FILE).exists(), "reads never create the database"
    for day in (date(2026, 3, 1), date(2026, 3, 5), date(2026, 3, 10)):
        store.save_session(record(day), None)
    assert len(store.sessions(DateRange(date(2026, 3, 5), date(2026, 3, 10)))) == 2
    assert len(store.sessions(DateRange(None, date(2026, 3, 4)))) == 1
    assert len(store.responses(DateRange(date(2026, 3, 10), date(2026, 3, 10)))) == 2


def test_interrupted_sessions_are_marked_incomplete(store: AnalyticsStore) -> None:
    store.save_session(record(status=SessionStatus.IN_PROGRESS), None)
    store.save_session(record(), None)
    assert store.mark_interrupted() == 1
    statuses = sorted(row.status for row in store.sessions(ALL))
    assert statuses == [SessionStatus.COMPLETE, SessionStatus.INCOMPLETE]
    assert store.mark_interrupted() == 0


def test_invalid_rows_are_skipped_not_fatal(store: AnalyticsStore) -> None:
    store.save_session(record(), None)
    conn = sqlite3.connect(store.path)
    conn.execute(
        "INSERT INTO sessions (local_date, status, total_seconds) VALUES ('2026-03-10', 'x', 1)"
    )
    conn.execute(
        "INSERT INTO sessions (local_date, status, total_seconds) VALUES ('bad', 'complete', 1)"
    )
    conn.execute(
        "INSERT INTO sessions (local_date, status, total_seconds) VALUES ('2026-03-10', "
        "'complete', -5)"
    )
    conn.commit()
    conn.close()
    assert len(store.sessions(ALL)) == 1
    assert store.skipped_rows == 2, "the bad date never matches a date range at all"


# -- Transactions and schema -----------------------------------------------------------------------


def test_a_failed_write_leaves_no_partial_session(store: AnalyticsStore) -> None:
    store.save_session(record(), None)
    bad = record()
    broken = SessionRecord(**{**bad.__dict__, "responses": (object(),)})
    with pytest.raises(AttributeError):
        store.save_session(broken, None)
    assert len(store.sessions(ALL)) == 1, "the insert was rolled back with the failure"


def test_new_databases_get_the_current_schema_version(store: AnalyticsStore) -> None:
    store.save_session(record(), None)
    conn = sqlite3.connect(store.path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == storage.ANALYTICS_SCHEMA_VERSION
    conn.close()


def test_older_schemas_are_migrated_in_a_transaction(
    store: AnalyticsStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.save_session(record(), None)
    store.close()
    applied: list[int] = []

    current = storage.ANALYTICS_SCHEMA_VERSION
    future = current + 1

    def to_future(conn: sqlite3.Connection) -> None:
        applied.append(future)
        conn.execute("ALTER TABLE sessions ADD COLUMN future REAL")

    monkeypatch.setattr(AnalyticsStore, "schema_version", future)
    monkeypatch.setattr(AnalyticsStore, "migrations", {current: to_future})
    monkeypatch.setattr(AnalyticsStore, "readable_versions", frozenset())
    before = store.path.read_bytes()
    reader = AnalyticsStore(store.path)
    assert reader.sessions(ALL) == [], "reading never migrates"
    reader.close()
    assert store.path.read_bytes() == before
    migrated = AnalyticsStore(store.path)
    migrated.save_session(record(), None)  # the first write migrates
    assert len(migrated.sessions(ALL)) == 2
    assert applied == [future]
    conn = sqlite3.connect(store.path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == future
    conn.close()


def test_a_failed_migration_changes_nothing(
    store: AnalyticsStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.save_session(record(), None)
    store.close()

    def broken(conn: sqlite3.Connection) -> None:
        conn.execute("ALTER TABLE sessions ADD COLUMN half REAL")
        raise sqlite3.OperationalError("disk I/O error")

    current = storage.ANALYTICS_SCHEMA_VERSION
    monkeypatch.setattr(AnalyticsStore, "schema_version", current + 1)
    monkeypatch.setattr(AnalyticsStore, "migrations", {current: broken})
    with pytest.raises(StorageError):
        AnalyticsStore(store.path).save_session(record(), None)
    monkeypatch.undo()
    conn = sqlite3.connect(store.path)
    columns = [r[1] for r in conn.execute("PRAGMA table_info(sessions)")]
    assert "half" not in columns
    assert conn.execute("PRAGMA user_version").fetchone()[0] == current
    conn.close()
    assert len(AnalyticsStore(store.path).sessions(ALL)) == 1


def test_a_newer_schema_is_left_untouched(store: AnalyticsStore) -> None:
    store.save_session(record(), None)
    store.close()
    conn = sqlite3.connect(store.path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    before = store.path.read_bytes()
    newer = AnalyticsStore(store.path)
    assert newer.sessions(ALL) == []
    assert newer.health is StoreHealth.NEWER_VERSION
    with pytest.raises(StorageError, match="newer version"):
        newer.save_session(record(), None)
    with pytest.raises(StorageError, match="newer version"):
        newer.mark_interrupted()
    assert store.path.read_bytes() == before


# -- Failures ------------------------------------------------------------------------------------


def test_a_corrupted_database_is_set_aside_and_replaced_only_by_a_write(tmp_path: Path) -> None:
    path = tmp_path / ANALYTICS_FILE
    garbage = b"this is not a database at all" * 100
    path.write_bytes(garbage)
    store = AnalyticsStore(path)
    assert store.sessions(ALL) == []
    assert store.responses(ALL) == []
    assert store.health is StoreHealth.UNREADABLE
    assert sorted(p.name for p in tmp_path.iterdir()) == ["addons21", ANALYTICS_FILE]
    assert path.read_bytes() == garbage, "reading leaves an unreadable file untouched"
    with pytest.raises(StorageError, match="couldn't be read"):
        store.export_csv(tmp_path / "out.csv")
    assert not (tmp_path / "out.csv").exists()
    store.save_session(record(), None)
    after_write: StoreHealth = StoreHealth(store.health)  # mypy kept the narrowed value
    assert after_write is StoreHealth.RECOVERED
    assert len(store.sessions(ALL)) == 1
    corrupt = path.with_name(path.name + storage.CORRUPT_SUFFIX)
    assert corrupt.read_bytes().startswith(b"this is not a database")


def test_corrupted_timings_are_simply_replaced(tmp_path: Path) -> None:
    path = tmp_path / storage.TIMINGS_FILE
    path.write_bytes(b"garbage" * 200)
    timings = TimingStore(path)
    samples, rejected = timings.load(100)
    assert samples == {ReviewPhase.QUESTION: [], ReviewPhase.ANSWER: []}
    assert rejected == 0
    assert database_files(path) == [path], "no set-aside copy for a cache"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_a_read_only_location_fails_cleanly(tmp_path: Path) -> None:
    if os.geteuid() == 0:  # pragma: no cover - root ignores permissions
        pytest.skip("running as root")
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        with pytest.raises(StorageError):
            AnalyticsStore(folder / ANALYTICS_FILE).save_session(record(), None)
    finally:
        folder.chmod(stat.S_IRWXU)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_a_read_only_database_can_still_be_read(store: AnalyticsStore) -> None:
    if os.geteuid() == 0:  # pragma: no cover
        pytest.skip("running as root")
    store.save_session(record(), None)
    store.close()
    store.path.chmod(stat.S_IRUSR)
    try:
        reader = AnalyticsStore(store.path)
        assert len(reader.sessions(ALL)) == 1
        with pytest.raises(StorageError):
            reader.save_session(record(), None)
    finally:
        store.path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_a_locked_database_fails_after_the_busy_timeout(
    store: AnalyticsStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.save_session(record(), None)
    store.close()
    monkeypatch.setattr(storage, "BUSY_TIMEOUT_MS", 50)
    holder = sqlite3.connect(store.path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(StorageError):
            AnalyticsStore(store.path).save_session(record(), None)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert len(AnalyticsStore(store.path).sessions(ALL)) == 1


# -- Deletion and export --------------------------------------------------------------------------


def test_delete_removes_the_database_and_every_sidecar(store: AnalyticsStore) -> None:
    store.save_session(record(), None)
    for suffix in ("-journal", "-wal", "-shm", ".corrupt", ".corrupt-wal"):
        store.path.with_name(store.path.name + suffix).write_bytes(b"x")
    store.delete()
    assert database_files(store.path) == []
    assert list(store.path.parent.iterdir()) == []
    delete_database(store.path)  # nothing left: still fine


def test_writes_after_delete_start_a_fresh_database(store: AnalyticsStore) -> None:
    store.save_session(record(), None)
    store.delete()
    assert store.sessions(ALL) == []
    store.save_session(record(day=date(2026, 3, 11)), None)
    assert [r.local_date for r in store.sessions(ALL)] == [date(2026, 3, 11)]


def test_csv_export(store: AnalyticsStore, tmp_path: Path) -> None:
    store.save_session(record(), None)
    store.save_session(record(day=date(2026, 3, 11), status=SessionStatus.IN_PROGRESS), None)
    target = tmp_path / "out.csv"
    assert store.export_csv(target) == 2
    with target.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert list(rows[0]) == list(CSV_COLUMNS)
    first = rows[0]
    assert first["date"] == "2026-03-10"
    assert first["status"] == "complete"
    assert first["end_reason"] == "left_review"
    assert first["eligible_seconds"] == "700.0"
    assert first["focused_seconds"] == "600.0"
    assert first["distracted_focus_loss_seconds"] == "70.0"
    assert first["review_attempts"] == "42"
    assert first["responses_resumed"] == "1"
    assert first["responses_break"] == "1"
    assert first["resume_seconds_median"] == "12.5"
    assert first["responses_returned"] == "1"
    assert rows[1]["status"] == "in_progress"


def test_exporting_nothing_writes_only_the_header(tmp_path: Path) -> None:
    target = tmp_path / "empty.csv"
    assert AnalyticsStore(tmp_path / ANALYTICS_FILE).export_csv(target) == 0
    assert target.read_text(encoding="utf-8").strip() == ",".join(CSV_COLUMNS)


def test_export_to_an_unwritable_place_fails_cleanly(store: AnalyticsStore, tmp_path: Path) -> None:
    store.save_session(record(), None)
    with pytest.raises(StorageError):
        store.export_csv(tmp_path / "missing" / "folder" / "out.csv")


# -- Learned timings ------------------------------------------------------------------------------


def test_timings_round_trip_in_order(tmp_path: Path) -> None:
    timings = TimingStore(tmp_path / storage.TIMINGS_FILE)
    timings.save({ReviewPhase.QUESTION: [3.0, 1.0, 2.0], ReviewPhase.ANSWER: [4.5]})
    samples, rejected = TimingStore(timings.path).load(100)
    assert samples == {ReviewPhase.QUESTION: [3.0, 1.0, 2.0], ReviewPhase.ANSWER: [4.5]}
    assert rejected == 0
    timings.save({ReviewPhase.QUESTION: [9.0], ReviewPhase.ANSWER: []})
    assert TimingStore(timings.path).load(100)[0][ReviewPhase.QUESTION] == [9.0]


def test_invalid_saved_timings_are_rejected(tmp_path: Path) -> None:
    timings = TimingStore(tmp_path / storage.TIMINGS_FILE)
    timings.save({ReviewPhase.QUESTION: [5.0], ReviewPhase.ANSWER: []})
    timings.close()
    conn = sqlite3.connect(timings.path)
    for position, (phase, value) in enumerate(
        [
            ("question", -1.0),
            ("question", 0.0),
            ("question", 4000.0),
            ("waiting", 5.0),
            ("answer", "text"),
            ("answer", None),
            ("answer", 7.0),
        ],
        start=10,
    ):
        conn.execute(
            "INSERT OR REPLACE INTO samples VALUES (?, ?, ?)", (phase, position, value or 0)
        )
    conn.execute("UPDATE samples SET seconds = 'text' WHERE position = 14")
    conn.commit()
    conn.close()
    samples, rejected = TimingStore(timings.path).load(100)
    assert samples == {ReviewPhase.QUESTION: [5.0], ReviewPhase.ANSWER: [7.0]}
    assert rejected == 6


def test_saved_timings_are_trimmed_to_the_window(tmp_path: Path) -> None:
    timings = TimingStore(tmp_path / storage.TIMINGS_FILE)
    timings.save({ReviewPhase.QUESTION: [float(n) for n in range(1, 151)], ReviewPhase.ANSWER: []})
    samples, rejected = TimingStore(timings.path).load(100)
    assert samples[ReviewPhase.QUESTION] == [float(n) for n in range(51, 151)], "most recent kept"
    assert rejected == 50


def test_newer_timings_are_ignored_not_overwritten(tmp_path: Path) -> None:
    timings = TimingStore(tmp_path / storage.TIMINGS_FILE)
    timings.save({ReviewPhase.QUESTION: [5.0], ReviewPhase.ANSWER: []})
    timings.close()
    conn = sqlite3.connect(timings.path)
    conn.execute("PRAGMA user_version = 7")
    conn.close()
    newer = TimingStore(timings.path)
    assert newer.load(100)[0][ReviewPhase.QUESTION] == []
    with pytest.raises(StorageError):
        newer.save({ReviewPhase.QUESTION: [1.0], ReviewPhase.ANSWER: []})


# -- Profiles -------------------------------------------------------------------------------------


def test_profile_folders_are_separate_and_dont_reveal_the_name(tmp_path: Path) -> None:
    user_files = tmp_path / "user_files"
    assert profile_dir(user_files, "Alice", create=False) is None
    assert not user_files.exists(), "looking creates nothing"
    alice = profile_dir(user_files, "Alice", create=True)
    bob = profile_dir(user_files, "Bob", create=True)
    assert alice is not None
    assert bob is not None
    assert alice != bob
    assert alice.parent == bob.parent == user_files / storage.PROFILES_DIR
    assert "alice" not in str(alice).lower()
    assert profile_dir(user_files, "Alice", create=False) == alice, "stable"
    assert len((user_files / SALT_FILE).read_text().strip()) == 32


def test_the_salt_is_random_per_installation(tmp_path: Path) -> None:
    one = profile_dir(tmp_path / "a", "User 1", create=True)
    two = profile_dir(tmp_path / "b", "User 1", create=True)
    assert one is not None
    assert two is not None
    assert one.name != two.name, "the same profile name can't be linked across computers"


def test_an_unreadable_salt_is_a_storage_error(tmp_path: Path) -> None:
    user_files = tmp_path / "user_files"
    (user_files / SALT_FILE).mkdir(parents=True)  # a folder where the file should be
    with pytest.raises(StorageError):
        profile_dir(user_files, "User 1", create=True)


def test_a_failed_export_leaves_no_partial_file(
    store: AnalyticsStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.save_session(record(), None)
    target = tmp_path / "out.csv"

    def disk_full(path: Path, data: bytes) -> None:
        with path.open("wb") as handle:
            handle.write(data[:10])  # partly written, then the disk fills up
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(storage, "_write_bytes", disk_full)
    with pytest.raises(StorageError, match=r"can't write the export \(OSError\)"):
        store.export_csv(target)
    assert not target.exists(), "no truncated file that looks like an export"


def test_a_failed_export_never_destroys_the_file_it_was_replacing(
    store: AnalyticsStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.save_session(record(), None)
    target = tmp_path / "existing.csv"
    previous = b"date,status\n2026-01-01,complete\n"
    target.write_bytes(previous)
    real_write = storage._write_bytes
    calls: list[int] = []

    def fails_first(path: Path, data: bytes) -> None:
        calls.append(len(data))
        if len(calls) == 1:
            with path.open("wb") as handle:
                handle.write(data[:5])
            raise OSError(28, "No space left on device")
        real_write(path, data)

    monkeypatch.setattr(storage, "_write_bytes", fails_first)
    with pytest.raises(StorageError):
        store.export_csv(target)
    assert target.read_bytes() == previous, "the file the user chose to replace is intact"
    assert calls[1] == len(previous), "restored from the copy read before writing"


def test_an_export_target_that_cant_be_read_back_is_not_touched(
    store: AnalyticsStore, tmp_path: Path
) -> None:
    store.save_session(record(), None)
    target = tmp_path / "a-folder.csv"
    target.mkdir()
    with pytest.raises(StorageError, match=r"IsADirectoryError|PermissionError"):
        store.export_csv(target)
    assert target.is_dir()


def test_a_successful_export_replaces_the_file(store: AnalyticsStore, tmp_path: Path) -> None:
    store.save_session(record(), None)
    target = tmp_path / "existing.csv"
    target.write_text("old contents that are longer than nothing\n" * 50)
    assert store.export_csv(target) == 1
    assert target.read_text(encoding="utf-8").splitlines()[0] == ",".join(CSV_COLUMNS)


def test_reads_never_create_or_change_files(tmp_path: Path) -> None:
    """Analytics off: opening the report must not write anything, whatever is on disk."""
    store = AnalyticsStore(tmp_path / "data" / ANALYTICS_FILE)
    assert store.sessions(ALL) == []
    assert not (tmp_path / "data").exists()
    store.save_session(record(), None)
    store.close()
    before = {p.name: p.read_bytes() for p in (tmp_path / "data").iterdir()}
    reader = AnalyticsStore(store.path)
    assert len(reader.sessions(ALL)) == 1
    reader.close()
    after = {p.name: p.read_bytes() for p in (tmp_path / "data").iterdir()}
    assert after == before


def test_a_write_abandoned_at_commit_time_leaves_nothing(store: AnalyticsStore) -> None:
    store.save_session(record(), None)
    assert store.save_session(record(day=date(2026, 3, 11)), None, keep=lambda: False) is None
    assert [r.local_date for r in store.sessions(ALL)] == [DAY]
    assert len(store.responses(ALL)) == 2


def test_storage_error_messages_never_contain_paths(store: AnalyticsStore, tmp_path: Path) -> None:
    store.save_session(record(), None)
    with pytest.raises(StorageError) as caught:
        store.export_csv(tmp_path / "missing" / "secret-folder" / "out.csv")
    assert "secret-folder" not in str(caught.value)
    assert str(tmp_path) not in str(caught.value)


def test_a_data_folder_that_isnt_a_folder_is_an_error_everywhere(tmp_path: Path) -> None:
    """Same result on every platform (Windows reported "nothing stored" before)."""
    user_files = tmp_path / "user_files"
    user_files.write_text("not a folder")
    for create in (False, True):
        with pytest.raises(StorageError, match="isn't a folder"):
            profile_dir(user_files, "User 1", create=create)


# -- Schema 2 (Phase 6C phone columns) ------------------------------------------------------------

# Schema 1 as released in v0.3.0, written out literally so the migration is tested
# against the real old layout rather than one derived from today's code.
V1_SCHEMA = """
CREATE TABLE sessions (
    id INTEGER PRIMARY KEY,
    local_date TEXT NOT NULL,
    status TEXT NOT NULL,
    end_reason TEXT,
    total_seconds REAL NOT NULL DEFAULT 0, focused_seconds REAL NOT NULL DEFAULT 0,
    distracted_seconds REAL NOT NULL DEFAULT 0, break_seconds REAL NOT NULL DEFAULT 0,
    excluded_seconds REAL NOT NULL DEFAULT 0, unobservable_seconds REAL NOT NULL DEFAULT 0,
    distracted_inactivity_seconds REAL NOT NULL DEFAULT 0,
    distracted_focus_loss_seconds REAL NOT NULL DEFAULT 0,
    longest_focus_seconds REAL NOT NULL DEFAULT 0,
    review_attempts INTEGER NOT NULL DEFAULT 0, incidents INTEGER NOT NULL DEFAULT 0,
    episodes_inactivity INTEGER NOT NULL DEFAULT 0, episodes_focus_loss INTEGER NOT NULL DEFAULT 0,
    interventions INTEGER NOT NULL DEFAULT 0, reminders INTEGER NOT NULL DEFAULT 0,
    interventions_confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX sessions_by_date ON sessions (local_date);
CREATE TABLE responses (
    session_id INTEGER NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    outcome TEXT NOT NULL,
    was_away INTEGER NOT NULL,
    resume_seconds REAL,
    return_seconds REAL
);
CREATE INDEX responses_by_session ON responses (session_id);
INSERT INTO sessions (local_date, status, end_reason, total_seconds, focused_seconds,
    distracted_seconds, distracted_inactivity_seconds, longest_focus_seconds, review_attempts,
    incidents, episodes_inactivity, interventions, interventions_confirmed)
VALUES ('2026-03-10', 'complete', 'left_review', 700, 640, 60, 60, 300, 25, 1, 1, 1, 1);
PRAGMA user_version = 1;
"""


def _v1_database(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(V1_SCHEMA)
    conn.close()


def test_a_v1_database_is_read_as_is_and_migrated_on_the_first_write(tmp_path: Path) -> None:
    path = tmp_path / ANALYTICS_FILE
    _v1_database(path)
    before = path.read_bytes()
    reader = AnalyticsStore(path)
    (old,) = reader.sessions(ALL)
    reader.close()
    assert path.read_bytes() == before  # reading never migrates
    assert old.review_attempts == 25
    assert old.distracted_by_kind[PH] == 0
    assert old.episodes[PH] == 0
    assert (old.phone_monitored_seconds, old.phone_thresholds, old.phone_nudges) == (0, 0, 0)
    writer = AnalyticsStore(path)
    writer.save_session(record(), None)
    rows = writer.sessions(ALL)
    writer.close()
    assert len(rows) == 2
    assert rows[0] == old  # nothing about the old session changed
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == storage.ANALYTICS_SCHEMA_VERSION
    conn.close()


def test_phone_columns_come_last_in_the_csv(tmp_path: Path) -> None:
    v1_part = CSV_COLUMNS[: CSV_COLUMNS.index("distracted_phone_seconds")]
    assert "phone" not in " ".join(v1_part)  # existing columns keep their positions
    assert CSV_COLUMNS[-6:] == (
        "distracted_phone_seconds",
        "phone_monitored_seconds",
        "episodes_phone",
        "phone_thresholds",
        "phone_max_used_seconds",
        "phone_nudges",
    )


# -- Paired phone credential (Phase 6C) -----------------------------------------------------

RECORD = {"v": 1, "device": "d." + "A" * 22, "key": "B" * 43}


def test_the_credential_round_trips_privately(tmp_path: Path) -> None:
    assert storage.read_companion_credential(tmp_path) is None
    storage.write_companion_credential(tmp_path, RECORD)
    assert storage.read_companion_credential(tmp_path) == RECORD
    path = tmp_path / storage.COMPANION_FILE
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert storage.companion_files(tmp_path) == [path]
    storage.delete_companion_credential(tmp_path)
    assert storage.companion_files(tmp_path) == []
    storage.delete_companion_credential(tmp_path)  # nothing to delete is fine


def test_a_planted_temporary_file_is_replaced_not_written_through(tmp_path: Path) -> None:
    planted = tmp_path / (storage.COMPANION_FILE + ".tmp")
    planted.write_text("someone else's", encoding="utf-8")
    storage.write_companion_credential(tmp_path, RECORD)
    assert not planted.exists()
    assert storage.read_companion_credential(tmp_path) == RECORD


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_linked_credential_file_is_refused(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text('{"v": 1}', encoding="utf-8")
    (tmp_path / storage.COMPANION_FILE).symlink_to(elsewhere)
    with pytest.raises(StorageError):
        storage.read_companion_credential(tmp_path)


@pytest.mark.parametrize("content", [b"x" * 5000, b"\xff\xfe", b"[1, 2]", b"{not json"])
def test_a_damaged_credential_file_is_an_error(tmp_path: Path, content: bytes) -> None:
    (tmp_path / storage.COMPANION_FILE).write_bytes(content)
    with pytest.raises(StorageError) as raised:
        storage.read_companion_credential(tmp_path)
    assert str(tmp_path) not in str(raised.value)  # fixed text, never a path


def test_deleting_analytics_keeps_the_pairing(tmp_path: Path) -> None:
    store = AnalyticsStore(tmp_path / ANALYTICS_FILE)
    store.save_session(record(), None)
    storage.write_companion_credential(tmp_path, RECORD)
    store.delete()
    assert storage.read_companion_credential(tmp_path) == RECORD
