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


# -- Release packages never contain local data (Phase 5) -------------------------------------------

LOCAL_DATA = (
    "meta.json",
    "user_files/profile-key.salt",
    "user_files/profiles/abc/analytics.sqlite3",
    "user_files/profiles/abc/analytics.sqlite3-journal",
    "user_files/profiles/abc/analytics.sqlite3-wal",
    "user_files/profiles/abc/analytics.sqlite3-shm",
    "user_files/profiles/abc/analytics.sqlite3.corrupt",
    "user_files/profiles/abc/timings.sqlite3",
    "user_files/notes.py",
    "core/__pycache__/x.cpython-312.pyc",
    ".DS_Store",
)


def test_packages_leave_out_every_kind_of_local_data(tmp_path: Path) -> None:
    from tools.package_addon import build, package_files

    addon = tmp_path / "anki_bully"
    for name in ("__init__.py", "config.json", "config.md", "manifest.json", "core/x.py"):
        (addon / name).parent.mkdir(parents=True, exist_ok=True)
        (addon / name).write_text("x")
    (addon / "user_files").mkdir()
    (addon / "user_files" / "README.txt").write_text("x")
    for name in LOCAL_DATA:
        (addon / name).parent.mkdir(parents=True, exist_ok=True)
        (addon / name).write_text("private")
    outside = tmp_path / "elsewhere.py"
    outside.write_text("not part of the add-on")
    (addon / "linked.py").symlink_to(outside)
    expected = [
        "__init__.py",
        "config.json",
        "config.md",
        "core/x.py",
        "manifest.json",
        "user_files/README.txt",
    ]
    assert sorted(p.as_posix() for p in package_files(addon)) == expected
    target = tmp_path / "out.ankiaddon"
    build(target, addon)
    import zipfile

    with zipfile.ZipFile(target) as archive:
        assert sorted(archive.namelist()) == expected
        assert all(archive.read(n) != b"private" for n in archive.namelist())


def test_the_real_package_is_complete_and_holds_no_local_data() -> None:
    """Also when the folder is a symlinked development install holding real data."""
    from tools.package_addon import package_files

    files = {p.as_posix() for p in package_files()}
    sources = {
        p.relative_to(PACKAGE).as_posix()
        for p in PACKAGE.rglob("*.py")
        if "__pycache__" not in p.parts and p.parts[-2] != "user_files"
    }
    assert sources <= files, "every module ships"
    assert {"config.json", "config.md", "manifest.json", "user_files/README.txt"} <= files
    assert not [f for f in files if f.startswith("user_files/") and f != "user_files/README.txt"]
    assert "meta.json" not in files
    assert not [f for f in files if f.endswith((".sqlite3", ".salt", ".corrupt", ".pyc"))]


def test_local_data_is_ignored_by_git() -> None:
    """The ignore rules cover analytics, timings, salts, side files and exports anywhere."""
    import subprocess

    paths = [
        "anki_bully/meta.json",
        "anki_bully/user_files/profile-key.salt",
        "anki_bully/user_files/profiles/k/analytics.sqlite3",
        "anki_bully/user_files/profiles/k/timings.sqlite3-wal",
        "anki_bully/user_files/profiles/k/analytics.sqlite3.corrupt",
        "elsewhere/analytics.sqlite3-shm",
        "anki-bully-focus.csv",
        "anki_bully.ankiaddon",
    ]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin"],
        input="\n".join(paths),
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    if result.returncode == 128:  # pragma: no cover - not a git checkout (e.g. a sdist)
        import pytest

        pytest.skip("not a git checkout")
    assert sorted(result.stdout.split()) == sorted(paths)
    kept = subprocess.run(
        ["git", "check-ignore", "--no-index", "anki_bully/user_files/README.txt"],
        capture_output=True,
        cwd=ROOT,
        check=False,
    )
    assert kept.returncode == 1, "the README stays tracked"
