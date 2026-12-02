"""Checks the add-on folder has what Anki needs and versions stay in sync."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import anki_bully

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "anki_bully"


def _manifest() -> dict[str, object]:
    data: dict[str, object] = json.loads((PACKAGE / "manifest.json").read_text(encoding="utf-8"))
    return data


def test_required_addon_files_exist() -> None:
    for name in ("__init__.py", "config.json", "config.md", "manifest.json"):
        assert (PACKAGE / name).is_file(), name


def test_manifest_package_matches_folder_name() -> None:
    manifest = _manifest()
    assert manifest["package"] == PACKAGE.name
    assert manifest["name"] == "Anki Bully"


def test_folder_name_is_a_safe_module_name() -> None:
    assert re.fullmatch(r"[a-z0-9_]+", PACKAGE.name)


def test_min_point_version_uses_yymmpp_format() -> None:
    min_version = _manifest()["min_point_version"]
    assert isinstance(min_version, int)
    assert min_version >= 250700  # first release we verified (Python 3.13, get_logger)


def test_versions_are_in_sync() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = pyproject["project"]["version"]
    assert anki_bully.__version__ == version
    assert _manifest()["human_version"] == version


def test_user_meta_json_is_not_committed_alongside_defaults() -> None:
    """meta.json holds a user's own settings; Anki writes it, we never ship it."""
    assert "anki_bully/meta.json" in (ROOT / ".gitignore").read_text(encoding="utf-8")
