"""Guards the architectural boundary between core logic and Anki integration."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "anki_bully"
FORBIDDEN_IN_CORE = {"aqt", "anki", "PyQt5", "PyQt6"}


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _imported_top_level_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module.split(".")[0])
    return modules


CORE_FILES = sorted((PACKAGE / "core").rglob("*.py"))


def test_core_has_modules() -> None:
    assert CORE_FILES


@pytest.mark.parametrize("path", CORE_FILES, ids=lambda p: p.name)
def test_core_does_not_import_anki_or_qt(path: Path) -> None:
    forbidden = _imported_top_level_modules(path) & FORBIDDEN_IN_CORE
    assert not forbidden, f"{path.name} imports {sorted(forbidden)}; keep Anki code in integration/"


ANKI_PROVIDED = {"aqt", "anki", "PyQt6"}
"""Everything the add-on may import beyond the standard library: Anki ships these."""


@pytest.mark.parametrize("path", sorted(PACKAGE.rglob("*.py")), ids=lambda p: p.name)
def test_no_third_party_runtime_dependencies(path: Path) -> None:
    """Users install nothing but the add-on, so only the standard library and what
    Anki itself provides may be imported."""
    import sys

    outside = _imported_top_level_modules(path) - set(sys.stdlib_module_names) - ANKI_PROVIDED
    assert not outside, f"{path.name} imports {sorted(outside)}, which Anki doesn't provide"


AV_PLAYER_CHANGES = {
    "play_file",
    "play_tags",
    "insert_file",
    "append_tags",
    "clear_queue_and_maybe_interrupt",
    "stop_and_clear_queue",
    "stop_and_clear_queue_if_caller",
    "toggle_pause",
    "seek_relative",
    "replay",
}


@pytest.mark.parametrize("path", sorted(PACKAGE.rglob("*.py")), ids=lambda p: p.name)
def test_anki_audio_is_only_observed(path: Path) -> None:
    """Card audio is never cleared, interrupted or changed (Phase 5.2B): the add-on only
    reads ``av_player.current_player`` and plays its own voice through its own player."""
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id == "av_player":
                assert node.attr == "current_player", f"{path.name}: av_player.{node.attr}"
            assert node.attr not in AV_PLAYER_CHANGES, f"{path.name}: {node.attr}"


@pytest.mark.parametrize("path", sorted(PACKAGE.rglob("*.py")), ids=lambda p: p.name)
def test_widgets_are_never_looked_up_through_pyqt(path: Path) -> None:
    """Windows CI crashed (an access violation) because ``findChildren(QWidget)``
    returned a stale wrapper: PyQt converts every child object to a Python wrapper
    and filters by the *wrapper's* type, so a wrapper left over from a widget Qt
    deleted (its address now a ``QBoxLayout``) passes for a widget. Anything else in
    Anki's process could leave such a wrapper, so the add-on keeps references to the
    widgets it creates and never searches for them."""
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"findChildren", "findChild"}, f"{path.name}: {node.attr}"


TESTS = Path(__file__).parent
CHILD_SEARCH_DETECTOR = ("qt_layout.py", "mistyped_children")
"""The one place tests search children: the detector for mistyped wrappers, which
must see every child and only calls ``QObject`` methods on them."""


@pytest.mark.parametrize("path", sorted(TESTS.rglob("*.py")), ids=lambda p: p.name)
def test_tests_never_search_for_widgets_either(path: Path) -> None:
    """The same crash hit the tests themselves (Windows CI, in a layout check), and a
    search also wraps Qt's internal objects, seeding stale wrappers for later tests.
    Tests use the windows' references and ``qt_layout.laid_out``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    allowed: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and (path.name, node.name) == CHILD_SEARCH_DETECTOR:
            allowed |= {id(inner) for inner in ast.walk(node)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in {"findChildren", "findChild"}:
            assert id(node) in allowed, f"{path.name}:{node.lineno}: {node.attr}"
