"""Local storage for focus analytics and learned timings (Python's ``sqlite3`` only).

This is the only module in the add-on that touches files. Everything lives
under the add-on's ``user_files`` folder, which Anki keeps across add-on
updates, never syncs, and removes with the add-on:

    user_files/
      profile-key.salt                    random, created on first use
      profiles/<key>/analytics.sqlite3     focus analytics (opt-in)
      profiles/<key>/timings.sqlite3       learned timings (opt-in)
      profiles/<key>/companion.json        paired phone's key (phone companion, opt-in)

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

The paired phone's credential (a random identifier and a 32-byte key, see
:mod:`.companion_pairing`) is a small JSON file, written atomically and
readable only by the user's own account on macOS and Linux (mode 0600); on
Windows it inherits the per-user ACL of Anki's data folder. It's never put
in the config, the analytics database or a log.

It also reads (never writes) the natural-voice recordings that come with
the add-on, under ``voices/`` in the add-on folder: :func:`read_voice_index`
and :func:`voice_clip_path`.

Failures raise :class:`StorageError`, which callers treat as non-fatal. The
stores aren't thread-safe; the integration layer uses each from a single
worker thread. Nothing here stores card IDs, card or note content, deck
names, application names, custom message text or profile names.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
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

ANALYTICS_SCHEMA_VERSION = 2
"""1: Phase 5. 2: Phase 6C phone companion columns (added with defaults; nothing else changes)."""
TIMINGS_SCHEMA_VERSION = 1
COMPANION_FILE = "companion.json"
MAX_COMPANION_FILE_BYTES = 1024

T = TypeVar("T")


class StorageError(Exception):
    """A storage operation failed. The message never contains user content."""


class _NewerVersionError(Exception):
    """The database was written by a newer add-on version."""


class _AbandonedError(Exception):
    """A write was no longer wanted when it was about to commit (rolled back)."""


class StoreHealth(StrEnum):
    OK = "ok"
    RECOVERED = "recovered"
    """The database was unreadable; it was set aside and a fresh one started."""
    NEWER_VERSION = "newer_version"
    """Written by a newer add-on version; left untouched."""
    UNREADABLE = "unreadable"
    """Found corrupted while only reading: left untouched (it's set aside, and a fresh
    database started, only when something is written)."""


# -- Locations ----------------------------------------------------------------------------------


def profile_key(salt: str, profile_name: str) -> str:
    digest = hashlib.sha256(f"{salt}\0{profile_name}".encode()).hexdigest()
    return digest[:24]


def profile_dir(user_files: Path, profile_name: str, *, create: bool) -> Path | None:
    """This profile's folder. Without ``create``, ``None`` if nothing was stored yet."""
    # Checked explicitly: reading a file *inside* a regular file fails differently by
    # platform (NotADirectoryError on macOS and Linux, FileNotFoundError on Windows,
    # which would look like "nothing stored yet").
    if user_files.exists() and not user_files.is_dir():
        raise StorageError("the add-on's data folder isn't a folder")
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
    readable_versions: frozenset[int] = frozenset()
    """Older schemas reads may use as they are (read-only access never migrates)."""
    quarantine_corrupt = True

    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None
        self._writable = False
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
        """An open, current-schema connection, or ``None`` (nothing readable).

        Without ``create`` the database is opened read-only, so reading can
        never create, migrate, repair or set aside anything, whatever state the
        file is in. Only a write (``create``) does those.
        """
        conn = self._conn
        if conn is not None and (self._writable or not create):
            return conn
        if conn is not None:
            self.close()  # read-only so far; now something needs writing
        try:
            if not create:
                if self.health is StoreHealth.NEWER_VERSION or not self.exists:
                    return None
                try:
                    conn = self._open(writable=False)
                except sqlite3.DatabaseError as exc:
                    if not _is_corruption(exc):
                        raise
                    self.health = StoreHealth.UNREADABLE
                    return None
            else:
                try:
                    conn = self._open(writable=True)
                except sqlite3.DatabaseError as exc:
                    if not _is_corruption(exc):
                        raise
                    self._set_aside()
                    conn = self._open(writable=True)
                    self.health = StoreHealth.RECOVERED
        except _NewerVersionError:
            self.health = StoreHealth.NEWER_VERSION
            return None
        except sqlite3.Error as exc:
            raise StorageError(f"can't open the database ({type(exc).__name__})") from None
        if conn is None:
            return None
        if self.health is StoreHealth.UNREADABLE:
            self.health = StoreHealth.OK
        self._conn = conn
        self._writable = create
        return conn

    def _open(self, *, writable: bool) -> sqlite3.Connection | None:
        """Open and check the file; ``None`` if read-only and not (yet) at this schema."""
        if writable:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            target: str | Path = self.path
        else:
            target = f"{self.path.absolute().as_uri()}?mode=ro"
        # Each store is used by one worker thread; check_same_thread=False only lets
        # close() run from wherever the store is garbage-collected.
        conn = sqlite3.connect(
            target,
            timeout=BUSY_TIMEOUT_MS / 1000,
            isolation_level=None,
            check_same_thread=False,
            uri=not writable,
        )
        try:
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            conn.execute("PRAGMA foreign_keys = ON")
            check = conn.execute("PRAGMA quick_check").fetchone()
            if check is None or check[0] != "ok":
                raise sqlite3.DatabaseError("database disk image is malformed")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > self.schema_version:
                raise _NewerVersionError
            if version < self.schema_version:
                if not writable:
                    if version in self.readable_versions:
                        return conn  # read as it is; the first write migrates it
                    conn.close()
                    return None  # empty or older: created or migrated by the first write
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
    DistractionKind.PHONE: "phone",
}
"""Per-detector columns. A new ``DistractionKind`` needs a column (and a migration)."""
_V1_KINDS = (DistractionKind.INACTIVITY, DistractionKind.FOCUS_LOSS)
"""Kinds with schema-1 columns; their CSV columns keep their original positions."""
CATEGORY_COLUMNS: Mapping[Category, str] = {
    Category.FOCUSED: "focused_seconds",
    Category.DISTRACTED: "distracted_seconds",
    Category.BREAK: "break_seconds",
    Category.EXCLUDED: "excluded_seconds",
    Category.UNOBSERVABLE: "unobservable_seconds",
}

_V1_NUMBERS = (
    "total_seconds",
    *CATEGORY_COLUMNS.values(),
    *(f"distracted_{KIND_COLUMNS[k]}_seconds" for k in _V1_KINDS),
    "longest_focus_seconds",
)
_V1_COUNTS = (
    "review_attempts",
    "incidents",
    *(f"episodes_{KIND_COLUMNS[k]}" for k in _V1_KINDS),
    "interventions",
    "reminders",
    "interventions_confirmed",
)
_PHONE_NUMBERS = ("distracted_phone_seconds", "phone_monitored_seconds")
_PHONE_COUNTS = ("episodes_phone", "phone_thresholds", "phone_max_used_seconds", "phone_nudges")
_SESSION_NUMBERS = (*_V1_NUMBERS, *_PHONE_NUMBERS)
_SESSION_COUNTS = (*_V1_COUNTS, *_PHONE_COUNTS)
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
    *_V1_NUMBERS[1:],
    *_V1_COUNTS,
    "responses_resumed",
    "responses_superseded",
    "responses_break",
    "responses_session_ended",
    "resume_seconds_median",
    "responses_returned",
    "return_seconds_median",
    # Phase 6C, appended so the earlier columns keep their positions.
    *_PHONE_NUMBERS,
    *_PHONE_COUNTS,
)


def _add_phone_columns(conn: sqlite3.Connection) -> None:
    """Schema 1 → 2: the phone companion's columns, zero for every existing session."""
    for column in _PHONE_NUMBERS:
        conn.execute(f"ALTER TABLE sessions ADD COLUMN {column} REAL NOT NULL DEFAULT 0")
    for column in _PHONE_COUNTS:
        conn.execute(f"ALTER TABLE sessions ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")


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
        "phone_monitored_seconds": record.phone_monitored_seconds,
        "phone_thresholds": record.phone_thresholds,
        "phone_max_used_seconds": record.phone_max_used_seconds,
        "phone_nudges": record.phone_nudges,
    }
    for category, column in CATEGORY_COLUMNS.items():
        values[column] = record.time(category)
    for kind, column in KIND_COLUMNS.items():
        values[f"distracted_{column}_seconds"] = record.distracted_by_kind.get(kind, 0.0)
        values[f"episodes_{column}"] = record.episodes.get(kind, 0)
    return values


class AnalyticsStore(_Database):
    schema_version = ANALYTICS_SCHEMA_VERSION
    migrations: Mapping[int, Migration] = {1: _add_phone_columns}
    readable_versions = frozenset({1})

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

        # Part of saving a session (never a read), so it may open the file for writing.
        return self._run(update, create=True, default=0)

    def save_session(
        self,
        record: SessionRecord,
        row_id: int | None,
        *,
        keep: Callable[[], bool] = lambda: True,
    ) -> int | None:
        """Insert or replace a session record with its responses. Returns the row ID.

        ``keep`` is asked just before committing; if it says no (analytics were
        turned off or deleted meanwhile), everything is rolled back and ``None``
        returned, so even a write already under way can't outlive an opt-out.
        """
        values = _session_values(record)

        def write(conn: sqlite3.Connection) -> int | None:
            try:
                return transact(conn)
            except _AbandonedError:
                return None

        def transact(conn: sqlite3.Connection) -> int:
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
                if not keep():
                    raise _AbandonedError
            return rid

        return self._run(write, create=True, default=None)

    def sessions(self, span: DateRange) -> list[SessionRow]:
        return [row for _id, row in self._sessions_with_ids(span)]

    def _sessions_with_ids(self, span: DateRange) -> list[tuple[int, SessionRow]]:
        def read(conn: sqlite3.Connection) -> list[tuple[int, SessionRow]]:
            where, params = _date_filter("local_date", span)
            present = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
            # An older schema, read before its first write migrates it: absent columns are 0.
            selected = ", ".join(c if c in present else f"0 AS {c}" for c in SESSION_COLUMNS)
            cursor = conn.execute(
                f"SELECT id, {selected} FROM sessions {where} ORDER BY id", params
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
        if self.health is StoreHealth.UNREADABLE:
            raise StorageError("the saved focus data couldn't be read")
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(CSV_COLUMNS)
        for session_id, row in sessions:
            writer.writerow(_csv_row(row, by_session.get(session_id, [])))
        write_file_safely(target, buffer.getvalue().encode("utf-8"), "the export")
        return len(sessions)


def write_file_safely(target: Path, data: bytes, what: str) -> None:
    """Replace ``target``'s contents with ``data``, restoring what was there if that fails.

    Written in place, not through a temporary file and a rename: on macOS the
    add-on may only write the very file the user chose in the save dialog.
    Everything is prepared in memory first, so only the file write itself can
    fail. If it does, the previous contents are written back (or a new,
    partial file is removed), so a failed export never destroys or truncates a
    file the user chose to replace.
    """
    try:
        original: bytes | None = target.read_bytes()
    except FileNotFoundError:
        original = None
    except OSError as exc:  # can't read it back, so don't risk replacing it
        raise StorageError(f"can't write {what} ({type(exc).__name__})") from None
    try:
        _write_bytes(target, data)
    except OSError as exc:
        with contextlib.suppress(OSError):
            if original is None:
                target.unlink()
            else:
                _write_bytes(target, original)
        raise StorageError(f"can't write {what} ({type(exc).__name__})") from None


def _write_bytes(target: Path, data: bytes) -> None:
    with target.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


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
        phone_monitored_seconds=numbers["phone_monitored_seconds"] or 0.0,
        phone_thresholds=counts["phone_thresholds"],
        phone_max_used_seconds=counts["phone_max_used_seconds"],
        phone_nudges=counts["phone_nudges"],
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
        *(_round(row.distracted_by_kind[k]) for k in _V1_KINDS),
        _round(row.longest_focus_seconds),
        row.review_attempts,
        row.incidents,
        *(row.episodes[k] for k in _V1_KINDS),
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
        _round(row.distracted_by_kind[DistractionKind.PHONE]),
        _round(row.phone_monitored_seconds),
        row.episodes[DistractionKind.PHONE],
        row.phone_thresholds,
        row.phone_max_used_seconds,
        row.phone_nudges,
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

    def save(
        self,
        samples: Mapping[ReviewPhase, Sequence[float]],
        *,
        keep: Callable[[], bool] = lambda: True,
    ) -> bool:
        """Replace the saved timings. ``False`` if ``keep`` said no just before
        committing (saving was turned off or reset meanwhile): nothing changed."""

        def write(conn: sqlite3.Connection) -> bool:
            try:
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
                    if not keep():
                        raise _AbandonedError
            except _AbandonedError:
                return False
            return True

        return self._run(write, create=True, default=False)


# -- Paired phone credential (phone companion, Phase 6C) ----------------------------------------

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
"""Refuse to open through a symlink where the platform supports it (not Windows)."""
_O_BINARY = getattr(os, "O_BINARY", 0)


def read_companion_credential(folder: Path) -> dict[str, Any] | None:
    """The stored credential record, or ``None`` if none is stored.

    Never follows a symlink and refuses anything but a small regular file, so
    another file can't be passed off as the key. Validation of the record
    itself is :meth:`~.companion_pairing.DeviceCredential.from_record`'s.
    """
    path = folder / COMPANION_FILE
    try:
        if path.is_symlink():
            raise StorageError("the phone pairing file is a link")
        fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_BINARY)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StorageError(f"can't read the phone pairing ({type(exc).__name__})") from None
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(MAX_COMPANION_FILE_BYTES + 1)
    except OSError as exc:
        raise StorageError(f"can't read the phone pairing ({type(exc).__name__})") from None
    if len(data) > MAX_COMPANION_FILE_BYTES:
        raise StorageError("the phone pairing file is too large")
    try:
        record = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise StorageError("the phone pairing file is unreadable") from None
    if not isinstance(record, dict):
        raise StorageError("the phone pairing file is unreadable")
    return record


def write_companion_credential(folder: Path, record: Mapping[str, Any]) -> None:
    """Replace the stored credential atomically, readable only by the user (mode 0600).

    Written to a fresh temporary file (created exclusively, so never through
    a planted file or link), flushed to disk, then renamed over the old one.
    """
    data = json.dumps(dict(record), separators=(",", ":")).encode()
    if len(data) > MAX_COMPANION_FILE_BYTES:
        raise StorageError("the phone pairing record is too large")
    target = folder / COMPANION_FILE
    temporary = folder / (COMPANION_FILE + ".tmp")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            temporary.unlink()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY
        fd = os.open(temporary, flags, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise StorageError(f"can't save the phone pairing ({type(exc).__name__})") from None


def delete_companion_credential(folder: Path) -> None:
    """Delete the stored credential (and a temporary file a crash may have left)."""
    for path in (folder / COMPANION_FILE, folder / (COMPANION_FILE + ".tmp")):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise StorageError(f"can't delete the phone pairing ({type(exc).__name__})") from None


def companion_files(folder: Path) -> list[Path]:
    """The credential files that exist (for tests and the data-location display)."""
    names = (COMPANION_FILE, COMPANION_FILE + ".tmp")
    return [folder / name for name in names if (folder / name).exists()]


# -- Bundled natural-voice recordings (read-only) -----------------------------------------------


def read_voice_index(folder: Path, *, limit: int) -> bytes | None:
    """The voice folder's ``index.json``, or ``None`` if there's no voice installed.

    Raises :class:`StorageError` if it exists but can't be read or is over ``limit`` bytes.
    """
    path = folder / "index.json"
    try:
        if not path.is_file():
            return None
        with path.open("rb") as f:
            data = f.read(limit + 1)
    except OSError as exc:
        raise StorageError(f"The voice index couldn't be read ({type(exc).__name__}).") from exc
    if len(data) > limit:
        raise StorageError("The voice index is too large.")
    return data


def voice_clip_path(folder: Path, file: str, sha256: str, *, limit: int) -> Path | None:
    """The recording ``file`` in ``folder`` if it's a regular file whose SHA-256 is ``sha256``.

    ``file`` must be a bare file name (the index is validated that way too), and
    symbolic links are refused, so nothing outside the voice folder is read. ``None``
    if the file is missing, unreadable, too large or doesn't match its checksum
    (corrupted or replaced): the caller then uses the system voice.
    """
    if not file or Path(file).name != file or file in (".", ".."):
        return None
    path = folder / file
    try:
        if path.is_symlink() or not path.is_file():
            return None
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as f:
            while chunk := f.read(65536):
                size += len(chunk)
                if size > limit:
                    return None
                digest.update(chunk)
    except OSError:
        return None
    return path if digest.hexdigest() == sha256 else None
