"""Guards the architectural boundary between core logic and Anki integration."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "anki_bully"
FORBIDDEN_IN_CORE = {"aqt", "anki", "PyQt5", "PyQt6"}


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
