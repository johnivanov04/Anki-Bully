"""The headless-Anki isolation guard (tools/headless/isolation.py)."""

from __future__ import annotations

import os
import types
from pathlib import Path
from typing import Any

import pytest

from tools.headless import isolation
from tools.headless.isolation import (
    MARKER,
    IsolationError,
    anki_argv,
    isolate,
    prepare_base,
    real_anki_folders,
)


class FakeAnkiApp:
    KEY = "anki1234"  # the per-user default, shared with the user's own Anki

    def secondInstance(self) -> bool:  # noqa: N802 (Anki API name)
        return self.sendMsg("raise")

    def sendMsg(self, txt: str) -> bool:  # noqa: N802 (Anki API name)
        raise AssertionError("would have messaged the user's running Anki")


def fake_aqt() -> Any:
    return types.SimpleNamespace(AnkiApp=type("AnkiApp", (FakeAnkiApp,), {}))


def test_isolate_sets_a_unique_key_and_disables_messaging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ANKI_SINGLE_INSTANCE_KEY", raising=False)
    monkeypatch.delenv("QTWEBENGINE_CHROMIUM_FLAGS", raising=False)
    aqt = fake_aqt()
    key = isolate(aqt)
    assert os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] == "--disable-gpu", "stable offscreen"
    assert key.startswith(isolation.KEY_PREFIX)
    assert key == aqt.AnkiApp.KEY
    assert os.environ["ANKI_SINGLE_INSTANCE_KEY"] == key
    assert aqt.AnkiApp().secondInstance() is False, "never contacts another instance"
    assert isolate(fake_aqt()) != key, "a fresh key every time"


def test_isolate_refuses_unrecognised_anki(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANKI_SINGLE_INSTANCE_KEY", raising=False)
    with pytest.raises(IsolationError):
        isolate(types.SimpleNamespace())
    with pytest.raises(IsolationError):
        isolate(types.SimpleNamespace(AnkiApp=type("AnkiApp", (), {"KEY": "x"})))


@pytest.mark.parametrize("folder", real_anki_folders())
def test_real_anki_folders_are_refused(folder: Path) -> None:
    with pytest.raises(IsolationError, match="real Anki data folder"):
        prepare_base(folder)
    with pytest.raises(IsolationError, match="real Anki data folder"):
        prepare_base(folder / "addons21" / "scratch")


def test_foreign_folders_are_refused_and_own_ones_reused(tmp_path: Path) -> None:
    foreign = tmp_path / "someone"
    foreign.mkdir()
    (foreign / "collection.anki2").write_text("")
    with pytest.raises(IsolationError, match="wasn't created by this tool"):
        prepare_base(foreign)
    ours = prepare_base(tmp_path / "ours")
    assert (ours / MARKER).exists()
    (ours / "prefs21.db").write_text("")
    assert prepare_base(ours) == ours


def test_argv_always_uses_the_throwaway_base(tmp_path: Path) -> None:
    assert anki_argv(tmp_path) == ["anki", "-b", str(tmp_path)]


@pytest.mark.parametrize("variable", ["ANKI_BASE", "XDG_DATA_HOME"])
def test_relocated_real_folders_are_refused(
    variable: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "relocated"
    monkeypatch.setenv(variable, str(real))
    target = real / "Anki2" if variable == "XDG_DATA_HOME" else real
    with pytest.raises(IsolationError):
        prepare_base(target / "test-base")
