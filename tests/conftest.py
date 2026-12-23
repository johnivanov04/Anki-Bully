"""Safety and determinism for every test.

- Fake Anki's add-ons folder (and so every ``user_files`` folder and analytics
  database) lives in a per-test temporary directory, never a real one.
- The repository's own ``anki_bully/user_files`` (which is a real data folder
  when the add-on is symlinked into Anki for development) must not change
  during a test.
- Storage tasks run inline instead of on a background thread, and "today" is
  a fixed date, so tests are deterministic.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from anki_bully.integration import addon
from anki_bully.integration.analytics import InlineWorker
from tests import fakes

REPO_USER_FILES = Path(__file__).resolve().parents[1] / "anki_bully" / "user_files"
TEST_NOW = datetime(2026, 3, 10, 14, 0, tzinfo=timezone(timedelta(hours=1)))


def _snapshot(folder: Path) -> set[tuple[str, int, int]]:
    if not folder.exists():
        return set()
    return {
        (str(p.relative_to(folder)), p.stat().st_size, p.stat().st_mtime_ns)
        for p in folder.rglob("*")
        if p.is_file()
    }


@pytest.fixture(autouse=True)
def _isolated_local_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    before = _snapshot(REPO_USER_FILES)
    addons = tmp_path / "addons21"
    addons.mkdir()
    monkeypatch.setattr(fakes, "TEST_ADDONS_ROOT", addons)
    monkeypatch.setattr(addon, "_worker_factory", InlineWorker)
    monkeypatch.setattr(addon, "_wall_clock", lambda: TEST_NOW)
    monkeypatch.setattr(addon, "_profile_data", None)
    monkeypatch.setattr(addon, "_report_window", None)
    monkeypatch.setattr(fakes.FakeClipPlayer, "overlaps", [])
    yield
    assert fakes.FakeClipPlayer.overlaps == [], "speech overlapped (the add-on caught it)"
    assert _snapshot(REPO_USER_FILES) == before, "a test wrote to the repository's user_files"
