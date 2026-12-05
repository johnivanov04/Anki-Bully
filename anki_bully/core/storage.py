"""Local storage for focus analytics and learned timings (Python's ``sqlite3`` only).

This is the only module in the add-on that touches files. Everything lives
under the add-on's ``user_files`` folder, which Anki keeps across add-on
updates, never syncs, and removes with the add-on:

    user_files/
      profile-key.salt                    random, created on first use
      profiles/<key>/analytics.sqlite3     focus analytics (opt-in)
      profiles/<key>/timings.sqlite3       learned timings (opt-in)

``<key>`` is a salted hash of the Anki profile name, so profiles stay
separate without the folder name revealing the profile name. The salt is
random per installation, so the key can't link profiles across computers.

Both databases are versioned with ``PRAGMA user_version`` and written in
transactions. Opening handles the failure modes explicitly:

- missing → created on the first write (reads just find nothing);
- corrupted → the file is set aside as ``*.corrupt`` (analytics) or deleted
  (timings, which are only a cache) and a fresh database is started;
- newer schema (written by a later add-on version) → left untouched; reads
  return nothing and writes are refused;
- locked → retried for up to :data:`BUSY_TIMEOUT_MS`, then the write fails;
- read-only or otherwise unwritable → writes fail.

Failures raise :class:`StorageError`, which callers treat as non-fatal. The
stores aren't thread-safe; the integration layer uses each from a single
worker thread. Nothing here stores card IDs, card or note content, deck
names, application names, custom message text or profile names.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import math
import os
import secrets
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

from .analytics import Category, ResponseOutcome, SessionRecord, SessionStatus
from .common import TIMED_PHASES, ReviewPhase
from .distraction import DistractionKind
from .report import DateRange, ResponseRow, SessionRow

SALT_FILE = "profile-key.salt"
PROFILES_DIR = "profiles"
ANALYTICS_FILE = "analytics.sqlite3"
TIMINGS_FILE = "timings.sqlite3"
SIDECAR_SUFFIXES = ("", "-journal", "-wal", "-shm")
"""A database file and every file SQLite may keep next to it."""
CORRUPT_SUFFIX = ".corrupt"
BUSY_TIMEOUT_MS = 2000
MAX_TIMING_SECONDS = 3600.0
"""Matches ``AdaptiveSettings.max_observation_seconds``; longer stored values are invalid."""

ANALYTICS_SCHEMA_VERSION = 1
TIMINGS_SCHEMA_VERSION = 1

T = TypeVar("T")


class StorageError(Exception):
    """A storage operation failed. The message never contains user content."""


class StoreHealth(StrEnum):
    OK = "ok"
    RECOVERED = "recovered"
    """The database was unreadable; it was set aside and a fresh one started."""
    NEWER_VERSION = "newer_version"
    """Written by a newer add-on version; left untouched."""


# -- Locations ----------------------------------------------------------------------------------


def profile_key(salt: str, profile_name: str) -> str:
    digest = hashlib.sha256(f"{salt}\0{profile_name}".encode()).hexdigest()
    return digest[:24]


def profile_dir(user_files: Path, profile_name: str, *, create: bool) -> Path | None:
    """This profile's folder. Without ``create``, ``None`` if nothing was stored yet."""
    salt_path = user_files / SALT_FILE
    try:
        salt = salt_path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        salt = ""
    except OSError as exc:
        raise StorageError(f"can't read the profile key ({type(exc).__name__})") from None
    if not salt:
        if not create:
            return None
        salt = secrets.token_hex(16)
        try:
            user_files.mkdir(parents=True, exist_ok=True)
            salt_path.write_text(salt + "\n", encoding="ascii")
        except OSError as exc:
            raise StorageError(f"can't create the profile key ({type(exc).__name__})") from None
    folder = user_files / PROFILES_DIR / profile_key(salt, profile_name)
    if create:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"can't create the data folder ({type(exc).__name__})") from None
    elif not folder.is_dir():
        return None
    return folder


def _candidate_files(path: Path) -> list[Path]:
    return [
        base.with_name(base.name + suffix)
        for base in (path, path.with_name(path.name + CORRUPT_SUFFIX))
        for suffix in SIDECAR_SUFFIXES
    ]


def delete_database(path: Path) -> None:
    """Delete a database with its sidecar files and any set-aside corrupt copy."""
    for candidate in _candidate_files(path):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise StorageError(f"can't delete a data file ({type(exc).__name__})") from None


def database_files(path: Path) -> list[Path]:
    """The files that exist for a database (itself, sidecars, a set-aside copy)."""
    return [candidate for candidate in _candidate_files(path) if candidate.exists()]


def _execute_script(conn: sqlite3.Connection, script: str) -> None:
    # Not executescript(): it commits any open transaction first.
    for statement in script.split(";"):
        if statement.strip():
            conn.execute(statement)


# -- Shared SQLite handling ---------------------------------------------------------------------


Migration = Callable[[sqlite3.Connection], None]


class _Database:
    """One SQLite file: lazy open, schema creation and migration, failure handling."""

    schema_version = 0
    migrations: Mapping[int, Migration] = {}
    """``from_version → upgrade``; applied in order up to :attr:`schema_version`."""
    quarantine_corrupt = True

    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None
        self.health = StoreHealth.OK

    def _create(self, conn: sqlite3.Connection) -> None:
        raise NotImplementedError

    @property
    def exists(self) -> bool:
        return self.path.exists()

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.close()

    def __del__(self) -> None:
        # A safety net for stores dropped without close() (e.g. after Anki crashed
        # mid-profile in tests). Callers close explicitly.
        self.close()

    def _connection(self, *, create: bool) -> sqlite3.Connection | None:
        """An open, current-schema connection, or ``None`` (nothing stored / newer version)."""
        if self._conn is not None:
            return self._conn
        if self.health is StoreHealth.NEWER_VERSION:
            return None
        if not create and not self.exists:
            return None
        try:
            conn = self._open()
        except sqlite3.DatabaseError as exc:
            if not _is_corruption(exc):
                raise StorageError(f"can't open the database ({type(exc).__name__})") from None
            self._set_aside()
            try:
                conn = self._open()
            except sqlite3.Error as retry:
                raise StorageError(f"can't open the database ({type(retry).__name__})") from None
            self.health = StoreHealth.RECOVERED
        if conn is None:
            self.health = StoreHealth.NEWER_VERSION
            return None
        self._conn = conn
        return conn

    def _open(self) -> sqlite3.Connection | None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Each store is used by one worker thread; check_same_thread=False only lets
        # close() run from wherever the store is garbage-collected.
        conn = sqlite3.connect(
            self.path,
            timeout=BUSY_TIMEOUT_MS / 1000,
            isolation_level=None,
            check_same_thread=False,
        )
        try:
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            conn.execute("PRAGMA foreign_keys = ON")
            check = conn.execute("PRAGMA quick_check").fetchone()
            if check is None or check[0] != "ok":
                raise sqlite3.DatabaseError("database disk image is malformed")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > self.schema_version:
                conn.close()
                return None
            if version < self.schema_version:
                with _transaction(conn):
                    if version == 0:
                        self._create(conn)
                    else:
                        for start in range(version, self.schema_version):
                            self.migrations[start](conn)
                    conn.execute(f"PRAGMA user_version = {self.schema_version}")
        except BaseException:
            conn.close()
            raise
        return conn

    def _set_aside(self) -> None:
        self.close()
        target = self.path.with_name(self.path.name + CORRUPT_SUFFIX)
        try:
            if self.quarantine_corrupt:
                delete_database(target)  # keep only the latest unreadable copy
                os.replace(self.path, target)
            else:
                self.path.unlink()
            for suffix in SIDECAR_SUFFIXES[1:]:
                with contextlib.suppress(FileNotFoundError):
                    self.path.with_name(self.path.name + suffix).unlink()
        except OSError as exc:
            raise StorageError(
                f"can't set aside an unreadable database ({type(exc).__name__})"
            ) from None

    def _run(self, fn: Callable[[sqlite3.Connection], T], *, create: bool, default: T) -> T:
        conn = self._connection(create=create)
        if conn is None:
            if create and self.health is StoreHealth.NEWER_VERSION:
                raise StorageError("the data was saved by a newer version of Anki Bully")
            return default
        try:
            return fn(conn)
        except sqlite3.Error as exc:
            if _is_corruption(exc):
                self.close()  # reopened (and set aside) on the next use
            raise StorageError(f"database operation failed ({type(exc).__name__})") from None

    def delete(self) -> None:
        """Close and delete the database, its sidecar files and any corrupt copy."""
        self.close()
        delete_database(self.path)
        self.health = StoreHealth.OK


@contextlib.contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _is_corruption(exc: sqlite3.Error) -> bool:
    text = str(exc).lower()
    return "malformed" in text or "not a database" in text or "encrypted" in text


def _finite(value: Any, *, allow_none: bool = False) -> float | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError("not a finite number")
    if value < 0:
        raise ValueError("negative")
    return float(value)


# -- Analytics ------------------------------------------------------------------------------------

KIND_COLUMNS: Mapping[DistractionKind, str] = {
    DistractionKind.INACTIVITY: "inactivity",
    DistractionKind.FOCUS_LOSS: "focus_loss",
}
"""Per-detector columns. A new ``DistractionKind`` needs a column (and a migration)."""
CATEGORY_COLUMNS: Mapping[Category, str] = {
    Category.FOCUSED: "focused_seconds",
    Category.DISTRACTED: "distracted_seconds",
    Category.BREAK: "break_seconds",
    Category.EXCLUDED: "excluded_seconds",
    Category.UNOBSERVABLE: "unobservable_seconds",
}

_SESSION_NUMBERS = (
    "total_seconds",
    *CATEGORY_COLUMNS.values(),
    *(f"distracted_{c}_seconds" for c in KIND_COLUMNS.values()),
    "longest_focus_seconds",
)
_SESSION_COUNTS = (
    "review_attempts",
    "incidents",
    *(f"episodes_{c}" for c in KIND_COLUMNS.values()),
    "interventions",
    "reminders",
    "interventions_confirmed",
)
SESSION_COLUMNS = ("local_date", "status", "end_reason", *_SESSION_NUMBERS, *_SESSION_COUNTS)

_ANALYTICS_SCHEMA = f"""
CREATE TABLE sessions (
    id INTEGER PRIMARY KEY,
    local_date TEXT NOT NULL,
    status TEXT NOT NULL,
    end_reason TEXT,
    {", ".join(f"{c} REAL NOT NULL DEFAULT 0" for c in _SESSION_NUMBERS)},
    {", ".join(f"{c} INTEGER NOT NULL DEFAULT 0" for c in _SESSION_COUNTS)}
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
"""

CSV_COLUMNS = (
    "date",
    "status",
    "end_reason",
    "total_seconds",
    "eligible_seconds",
    *_SESSION_NUMBERS[1:],
    *_SESSION_COUNTS,
    "responses_resumed",
    "responses_superseded",
    "responses_break",
    "responses_session_ended",
    "resume_seconds_median",
    "responses_returned",
    "return_seconds_median",
)


def _session_values(record: SessionRecord) -> dict[str, object]:
    values: dict[str, object] = {
        "local_date": record.local_date.isoformat(),
        "status": record.status.value,
        "end_reason": record.end_reason,
        "total_seconds": record.total_seconds,
        "longest_focus_seconds": record.longest_focus_seconds,
        "review_attempts": record.review_attempts,
        "incidents": record.incidents,
        "interventions": record.interventions,
        "reminders": record.reminders,
        "interventions_confirmed": record.interventions_confirmed,
    }
    for category, column in CATEGORY_COLUMNS.items():
        values[column] = record.time(category)
    for kind, column in KIND_COLUMNS.items():
        values[f"distracted_{column}_seconds"] = record.distracted_by_kind.get(kind, 0.0)
        values[f"episodes_{column}"] = record.episodes.get(kind, 0)
    return values


class AnalyticsStore(_Database):
    schema_version = ANALYTICS_SCHEMA_VERSION
    migrations: Mapping[int, Migration] = {}

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.skipped_rows = 0
        """Invalid rows ignored by the last read (never shown to the user, only counted)."""

    def _create(self, conn: sqlite3.Connection) -> None:
        _execute_script(conn, _ANALYTICS_SCHEMA)

    def mark_interrupted(self) -> int:
        """Records left ``in_progress`` by an earlier run become ``incomplete``."""

        def update(conn: sqlite3.Connection) -> int:
            with _transaction(conn):
                cursor = conn.execute(
                    "UPDATE sessions SET status = ? WHERE status = ?",
                    (SessionStatus.INCOMPLETE.value, SessionStatus.IN_PROGRESS.value),
                )
            return cursor.rowcount

        return self._run(update, create=False, default=0)

    def save_session(self, record: SessionRecord, row_id: int | None) -> int:
        """Insert or replace a session record with its responses. Returns the row ID."""
        values = _session_values(record)

        def write(conn: sqlite3.Connection) -> int:
            with _transaction(conn):
                rid = row_id
                if rid is not None:
                    assignments = ", ".join(f"{c} = ?" for c in SESSION_COLUMNS)
                    cursor = conn.execute(
                        f"UPDATE sessions SET {assignments} WHERE id = ?",
                        (*(values[c] for c in SESSION_COLUMNS), rid),
                    )
                    if cursor.rowcount == 0:
                        rid = None  # deleted meanwhile: start a new row
                if rid is None:
                    cursor = conn.execute(
                        f"INSERT INTO sessions ({', '.join(SESSION_COLUMNS)}) "
                        f"VALUES ({', '.join('?' for _ in SESSION_COLUMNS)})",
                        tuple(values[c] for c in SESSION_COLUMNS),
                    )
                    assert cursor.lastrowid is not None
                    rid = cursor.lastrowid
                conn.execute("DELETE FROM responses WHERE session_id = ?", (rid,))
                conn.executemany(
                    "INSERT INTO responses (session_id, kind, outcome, was_away, "
                    "resume_seconds, return_seconds) VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (
                            rid,
                            r.kind.value,
                            r.outcome.value,
                            int(r.was_away),
                            r.resume_seconds,
                            r.return_seconds,
                        )
                        for r in record.responses
                    ],
                )
            return rid

        return self._run(write, create=True, default=-1)

    def sessions(self, span: DateRange) -> list[SessionRow]:
        return [row for _id, row in self._sessions_with_ids(span)]

    def _sessions_with_ids(self, span: DateRange) -> list[tuple[int, SessionRow]]:
        def read(conn: sqlite3.Connection) -> list[tuple[int, SessionRow]]:
            where, params = _date_filter("local_date", span)
            cursor = conn.execute(
                f"SELECT id, {', '.join(SESSION_COLUMNS)} FROM sessions {where} ORDER BY id",
                params,
            )
            rows = []
            skipped = 0
            for row_id, *raw in cursor:
                try:
                    values = dict(zip(SESSION_COLUMNS, raw, strict=True))
                    rows.append((row_id, _session_row(values)))
                except (ValueError, TypeError, KeyError):
                    skipped += 1
            self.skipped_rows = skipped
            return rows

        return self._run(read, create=False, default=[])

    def responses(self, span: DateRange) -> list[ResponseRow]:
        def read(conn: sqlite3.Connection) -> list[ResponseRow]:
            where, params = _date_filter("s.local_date", span)
            cursor = conn.execute(
                "SELECT s.local_date, r.kind, r.outcome, r.was_away, r.resume_seconds, "
                f"r.return_seconds FROM responses r JOIN sessions s ON s.id = r.session_id {where}",
                params,
            )
            rows = []
            for local_date, kind, outcome, was_away, resume, ret in cursor:
                try:
                    rows.append(
                        ResponseRow(
                            local_date=date.fromisoformat(local_date),
                            kind=DistractionKind(kind),
                            outcome=ResponseOutcome(outcome),
                            was_away=bool(was_away),
                            resume_seconds=_finite(resume, allow_none=True),
                            return_seconds=_finite(ret, allow_none=True),
                        )
                    )
                except (ValueError, TypeError):
                    self.skipped_rows += 1
            return rows

        return self._run(read, create=False, default=[])

    def export_csv(self, target: Path) -> int:
        """Write every session (one row each) to ``target``. Returns the row count."""
        sessions = self._sessions_with_ids(DateRange(None, date.max))

        def per_session(conn: sqlite3.Connection) -> list[tuple[Any, ...]]:
            return list(
                conn.execute(
                    "SELECT session_id, outcome, was_away, resume_seconds, return_seconds "
                    "FROM responses ORDER BY session_id"
                )
            )

        by_session: dict[int, list[tuple[Any, ...]]] = {}
        no_rows: list[tuple[Any, ...]] = []
        for response in self._run(per_session, create=False, default=no_rows):
            by_session.setdefault(int(response[0]), []).append(response)
        # Written in place (not via a temporary file): on macOS the add-on may only
        # write the very file the user chose in the save dialog.
        opened = False
        try:
            with target.open("w", newline="", encoding="utf-8") as handle:
                opened = True
                writer = csv.writer(handle)
                writer.writerow(CSV_COLUMNS)
                for session_id, row in sessions:
                    writer.writerow(_csv_row(row, by_session.get(session_id, [])))
        except OSError as exc:
            if opened:  # don't leave a truncated file that looks like an export
                with contextlib.suppress(OSError):
                    target.unlink()
            raise StorageError(f"can't write the export ({type(exc).__name__})") from None
        return len(sessions)


def _date_filter(column: str, span: DateRange) -> tuple[str, tuple[str, ...]]:
    if span.first is None:
        return f"WHERE {column} <= ?", (span.last.isoformat(),)
    return f"WHERE {column} BETWEEN ? AND ?", (span.first.isoformat(), span.last.isoformat())


def _session_row(values: dict[str, Any]) -> SessionRow:
    numbers = {c: _finite(values[c]) for c in _SESSION_NUMBERS}
    counts = {}
    for column in _SESSION_COUNTS:
        value = values[column]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(column)
        counts[column] = value
    seconds = {category: numbers[column] or 0.0 for category, column in CATEGORY_COLUMNS.items()}
    end_reason = values["end_reason"]
    if end_reason is not None and not isinstance(end_reason, str):
        raise ValueError("end_reason")
    return SessionRow(
        local_date=date.fromisoformat(values["local_date"]),
        status=SessionStatus(values["status"]),
        end_reason=end_reason,
        total_seconds=numbers["total_seconds"] or 0.0,
        seconds=seconds,
        distracted_by_kind={
            kind: numbers[f"distracted_{column}_seconds"] or 0.0
            for kind, column in KIND_COLUMNS.items()
        },
        longest_focus_seconds=numbers["longest_focus_seconds"] or 0.0,
        review_attempts=counts["review_attempts"],
        incidents=counts["incidents"],
        episodes={kind: counts[f"episodes_{column}"] for kind, column in KIND_COLUMNS.items()},
        interventions=counts["interventions"],
        reminders=counts["reminders"],
        interventions_confirmed=counts["interventions_confirmed"],
    )


def _csv_row(row: SessionRow, responses: Sequence[tuple[Any, ...]]) -> list[object]:
    def outcome_count(outcome: ResponseOutcome) -> int:
        return sum(1 for r in responses if r[1] == outcome.value)

    resumes = sorted(float(r[3]) for r in responses if r[3] is not None)
    returns = sorted(float(r[4]) for r in responses if r[2] and r[4] is not None)
    values: list[object] = [
        row.local_date.isoformat(),
        row.status.value,
        row.end_reason or "",
        _round(row.total_seconds),
        _round(row.seconds[Category.FOCUSED] + row.seconds[Category.DISTRACTED]),
        *(_round(row.seconds[c]) for c in CATEGORY_COLUMNS),
        *(_round(row.distracted_by_kind[k]) for k in KIND_COLUMNS),
        _round(row.longest_focus_seconds),
        row.review_attempts,
        row.incidents,
        *(row.episodes[k] for k in KIND_COLUMNS),
        row.interventions,
        row.reminders,
        row.interventions_confirmed,
        outcome_count(ResponseOutcome.RESUMED),
        outcome_count(ResponseOutcome.SUPERSEDED),
        outcome_count(ResponseOutcome.BREAK),
        outcome_count(ResponseOutcome.SESSION_ENDED),
        _round(_plain_median(resumes)),
        len(returns),
        _round(_plain_median(returns)),
    ]
    return values


def _plain_median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2


def _round(value: float | None) -> str:
    return "" if value is None else f"{value:.1f}"


# -- Learned timings ------------------------------------------------------------------------------

_TIMINGS_SCHEMA = """
CREATE TABLE samples (
    phase TEXT NOT NULL,
    position INTEGER NOT NULL,
    seconds REAL NOT NULL,
    PRIMARY KEY (phase, position)
);
"""


class TimingStore(_Database):
    """The adaptive timing history: eligible question/answer durations, oldest first."""

    schema_version = TIMINGS_SCHEMA_VERSION
    migrations: Mapping[int, Migration] = {}
    quarantine_corrupt = False  # a cache: an unreadable one is simply replaced

    def _create(self, conn: sqlite3.Connection) -> None:
        _execute_script(conn, _TIMINGS_SCHEMA)

    def load(self, window_size: int) -> tuple[dict[ReviewPhase, list[float]], int]:
        """Valid samples per phase (the most recent ``window_size``) and the number rejected."""

        def read(conn: sqlite3.Connection) -> tuple[dict[ReviewPhase, list[float]], int]:
            samples: dict[ReviewPhase, list[float]] = {phase: [] for phase in TIMED_PHASES}
            rejected = 0
            for phase, seconds in conn.execute(
                "SELECT phase, seconds FROM samples ORDER BY phase, position"
            ):
                try:
                    timed = ReviewPhase(phase)
                    value = _finite(seconds)
                except (ValueError, TypeError):
                    rejected += 1
                    continue
                if timed not in samples or value is None or not 0 < value <= MAX_TIMING_SECONDS:
                    rejected += 1
                    continue
                samples[timed].append(value)
            for phase, values in samples.items():
                if len(values) > window_size:
                    rejected += len(values) - window_size
                    samples[phase] = values[-window_size:]
            return samples, rejected

        empty: dict[ReviewPhase, list[float]] = {phase: [] for phase in TIMED_PHASES}
        return self._run(read, create=False, default=(empty, 0))

    def save(self, samples: Mapping[ReviewPhase, Sequence[float]]) -> None:
        def write(conn: sqlite3.Connection) -> None:
            with _transaction(conn):
                conn.execute("DELETE FROM samples")
                conn.executemany(
                    "INSERT INTO samples (phase, position, seconds) VALUES (?, ?, ?)",
                    [
                        (phase.value, position, value)
                        for phase, values in samples.items()
                        for position, value in enumerate(values)
                    ],
                )

        self._run(write, create=True, default=None)
