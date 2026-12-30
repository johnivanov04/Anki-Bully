"""Checks the add-on folder has what Anki needs and versions stay in sync."""

from __future__ import annotations

import contextlib
import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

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
    "user_files/profiles/abc/companion.json",
    "user_files/notes.py",
    "core/__pycache__/x.cpython-312.pyc",
    ".DS_Store",
)


def test_packages_leave_out_every_kind_of_local_data(tmp_path: Path) -> None:
    from tools.package_addon import build, package_files

    addon = _fake_addon(tmp_path)
    for name in LOCAL_DATA:
        (addon / name).parent.mkdir(parents=True, exist_ok=True)
        (addon / name).write_text("private")
    outside = tmp_path / "elsewhere.py"
    outside.write_text("not part of the add-on")
    with contextlib.suppress(OSError):  # Windows without symlink rights: nothing to skip
        (addon / "linked.py").symlink_to(outside)
    expected = [
        "__init__.py",
        "config.json",
        "config.md",
        "core/x.py",
        "manifest.json",
        "user_files/README.txt",
        "vendor/qrcodegen.py",
    ]
    assert sorted(p.as_posix() for p in package_files(addon)) == expected
    target = tmp_path / "out.ankiaddon"
    build(target, addon, None)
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


def test_the_phone_companion_ships_but_no_phone_app_or_tooling() -> None:
    """Testers' desktop package (Phase 8A): the listener and pairing are in, off by
    default with the system voice; the iPhone app, prototypes and tools are not."""
    from tools.package_addon import package_files

    files = {p.as_posix() for p in package_files()}
    companion = {
        "core/companion_hub.py",
        "core/companion_pairing.py",
        "core/companion_protocol.py",
        "integration/companion.py",
        "integration/companion_link.py",
        "vendor/qrcodegen.py",
    }
    assert companion <= files
    assert not [f for f in files if f.endswith((".swift", ".plist", ".yml", ".sh", ".xcprivacy"))]
    outside = {"mobile", "tools", "tests", "docs", "voice-lab"}
    assert not [f for f in files if f.split("/")[0] in outside]
    assert not [f for f in files if f.startswith("voices/natural")]
    defaults = json.loads((PACKAGE / "config.json").read_text(encoding="utf-8"))
    assert defaults["mobile_companion"] is False
    assert defaults["voice_type"] == "system"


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
        "anki_bully/voices/natural/index.json",
        "anki_bully/voices/natural/0123456789abcdef0123.ogg",
        "voice-lab/out/opus/turbo/F1-performed.ogg",
    ]
    # NUL-separated bytes (-z): a text-mode pipe on Windows turns "\n" into "\r\n",
    # and git would then check paths ending in "\r" (seen on Windows CI).
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin", "-z"],
        input=b"\0".join(p.encode() for p in paths) + b"\0",
        capture_output=True,
        cwd=ROOT,
        check=False,
    )
    if result.returncode == 128:  # pragma: no cover - not a git checkout (e.g. a sdist)
        import pytest

        pytest.skip("not a git checkout")
    ignored = [p.decode() for p in result.stdout.split(b"\0") if p]
    assert sorted(ignored) == sorted(paths)
    kept = subprocess.run(
        ["git", "check-ignore", "--no-index", "anki_bully/user_files/README.txt"],
        capture_output=True,
        cwd=ROOT,
        check=False,
    )
    assert kept.returncode == 1, "the README stays tracked"


# -- Release builds (v0.3.0) ----------------------------------------------------------------------


VENDORED_QR = (Path(anki_bully.__file__).parent / "vendor" / "qrcodegen.py").read_bytes()


def _fake_addon(root: Path, version: str = "1.2.3") -> Path:
    addon = root / "anki_bully"
    (addon / "core").mkdir(parents=True)
    (addon / "user_files").mkdir()
    (addon / "__init__.py").write_text(f'__version__ = "{version}"\n')
    (addon / "core" / "x.py").write_text("VALUE = 1\n")
    (addon / "config.json").write_text("{}")
    (addon / "config.md").write_text("help")
    (addon / "user_files" / "README.txt").write_text("readme")
    (addon / "vendor").mkdir()
    (addon / "vendor" / "qrcodegen.py").write_bytes(VENDORED_QR)
    (addon / "manifest.json").write_text(
        json.dumps(
            {
                "package": "anki_bully",
                "name": "Anki Bully",
                "human_version": version,
                "min_point_version": 250700,
            }
        )
    )
    return addon


def test_builds_are_reproducible_and_ignore_a_dev_installs_data(tmp_path: Path) -> None:
    from tools.package_addon import build, check_archive, sha256

    clean = _fake_addon(tmp_path / "clean")
    dev = _fake_addon(tmp_path / "dev")
    for name in LOCAL_DATA:
        (dev / name).parent.mkdir(parents=True, exist_ok=True)
        (dev / name).write_text("private")
    (dev / "anki-bully-focus.csv").write_text("an export")
    one, two, three = tmp_path / "1.ankiaddon", tmp_path / "2.ankiaddon", tmp_path / "3.ankiaddon"
    build(one, clean, None)
    build(two, clean, None)
    build(three, dev, None)
    assert sha256(one) == sha256(two) == sha256(three)
    assert check_archive(one) == "1.2.3"
    checksum = (tmp_path / "1.ankiaddon.sha256").read_text(encoding="ascii")
    assert checksum == f"{sha256(one)}  1.ankiaddon\n"


def test_mismatched_versions_or_broken_modules_are_refused(tmp_path: Path) -> None:
    import pytest

    from tools.package_addon import PackageError, build

    addon = _fake_addon(tmp_path)
    manifest = json.loads((addon / "manifest.json").read_text())
    (addon / "manifest.json").write_text(json.dumps({**manifest, "human_version": "9.9.9"}))
    with pytest.raises(PackageError, match="versions disagree"):
        build(tmp_path / "x.ankiaddon", addon, None)
    (addon / "manifest.json").write_text(json.dumps(manifest))
    (addon / "core" / "x.py").write_text("def broken(:\n")
    with pytest.raises(PackageError, match="doesn't compile"):
        build(tmp_path / "x.ankiaddon", addon, None)
    assert not (tmp_path / "x.ankiaddon.sha256").exists()


def _zip(path: Path, entries: dict[str, bytes], *, symlink: str | None = None) -> Path:
    import zipfile

    with zipfile.ZipFile(path, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = 0o120777 << 16
            archive.writestr(info, "../../outside")
    return path


GOOD_ENTRIES = {
    "__init__.py": b'__version__ = "1.0.0"\n',
    "config.json": b"{}",
    "manifest.json": json.dumps(
        {
            "package": "anki_bully",
            "name": "Anki Bully",
            "human_version": "1.0.0",
            "min_point_version": 250700,
        }
    ).encode(),
    "user_files/README.txt": b"readme",
    "vendor/qrcodegen.py": VENDORED_QR,
}


def test_archive_checks_catch_what_anki_or_privacy_would_reject(tmp_path: Path) -> None:
    import pytest

    from tools.package_addon import PackageError, check_archive

    assert check_archive(_zip(tmp_path / "ok.ankiaddon", GOOD_ENTRIES)) == "1.0.0"
    bad: dict[str, dict[str, bytes]] = {
        "top-level folder": {f"anki_bully/{k}": v for k, v in GOOD_ENTRIES.items()},
        "meta.json": {**GOOD_ENTRIES, "meta.json": b"{}"},
        "local data": {**GOOD_ENTRIES, "user_files/profiles/k/analytics.sqlite3": b"x"},
        "salt": {**GOOD_ENTRIES, "user_files/profile-key.salt": b"x"},
        "cache file": {**GOOD_ENTRIES, "core/__pycache__/x.pyc": b"x"},
        "unsafe path": {**GOOD_ENTRIES, "../evil.py": b"x"},
        "unexpected file": {**GOOD_ENTRIES, "anki-bully-focus.csv": b"x"},
        "manifest": {k: v for k, v in GOOD_ENTRIES.items() if k != "manifest.json"},
        "versions differ": {**GOOD_ENTRIES, "__init__.py": b'__version__ = "2.0.0"\n'},
        "vendored file edited": {**GOOD_ENTRIES, "vendor/qrcodegen.py": VENDORED_QR + b"#"},
        "vendored file missing": {
            k: v for k, v in GOOD_ENTRIES.items() if k != "vendor/qrcodegen.py"
        },
        "unknown vendored code": {**GOOD_ENTRIES, "vendor/other/x.py": b"x = 1"},
    }
    for reason, entries in bad.items():
        with pytest.raises(PackageError):
            check_archive(_zip(tmp_path / f"{reason}.ankiaddon", entries))
    with pytest.raises(PackageError, match="symlink"):
        check_archive(_zip(tmp_path / "link.ankiaddon", GOOD_ENTRIES, symlink="link.py"))


def test_the_real_package_builds_and_checks(tmp_path: Path) -> None:
    from tools.package_addon import build, check_archive

    target = tmp_path / "anki_bully.ankiaddon"
    files = build(target)
    assert check_archive(target) == anki_bully.__version__
    assert {f.as_posix() for f in files} >= {"__init__.py", "manifest.json", "config.json"}


def test_a_clean_checkout_packages_the_same_files(tmp_path: Path) -> None:
    """``git archive`` (what a fresh clone contains) gives a valid package too."""
    import subprocess
    import tarfile

    import pytest

    from tools.package_addon import build, check_archive

    archive = tmp_path / "head.tar"
    result = subprocess.run(
        [
            "git",
            "archive",
            "--format=tar",
            "-o",
            str(archive),
            "HEAD",
            "anki_bully",
            "pyproject.toml",
        ],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:  # pragma: no cover - not a git checkout
        pytest.skip("not a git checkout")
    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path / "clean", filter="data")
    target = tmp_path / "clean.ankiaddon"
    build(target, tmp_path / "clean" / "anki_bully", tmp_path / "clean" / "pyproject.toml")
    assert check_archive(target)


# -- Natural-voice release gate (Phase 5.2B) -----------------------------------------------------


def test_no_voice_is_approved_for_redistribution_yet() -> None:
    """Permission for the natural voice is pending. Change this only together with
    APPROVED_VOICES, with written permission on file (docs/VOICE.md)."""
    from tools.package_addon import APPROVED_VOICES

    assert frozenset() == APPROVED_VOICES


def _with_voice(tmp_path: Path, status: str) -> Path:
    from anki_bully.core.distraction import DistractionKind
    from anki_bully.core.messages import MESSAGES, Personality
    from tests.voice_fixtures import install_voice

    addon = _fake_addon(tmp_path)
    line = MESSAGES[Personality.FRIENDLY][DistractionKind.INACTIVITY][0]
    install_voice(addon / "voices" / "natural", [(Personality.FRIENDLY, line)], status=status)
    (addon / "stray.mp3").write_bytes(b"ID3")
    return addon


@pytest.mark.parametrize("status", ["private-prototype", "approved"])
def test_unapproved_recordings_are_never_packaged(tmp_path: Path, status: str) -> None:
    """Private development recordings in a (symlinked) dev install are left out, even if
    their index claims approval: the voice also has to be in APPROVED_VOICES."""
    import zipfile

    from tools.package_addon import build, left_out_voices, package_files

    addon = _with_voice(tmp_path, status)
    names = {p.as_posix() for p in package_files(addon)}
    assert not [n for n in names if n.startswith("voices/") or n.endswith((".wav", ".mp3"))]
    assert left_out_voices(addon) == ["natural"]
    target = tmp_path / "out.ankiaddon"
    build(target, addon, None)
    with zipfile.ZipFile(target) as archive:
        assert not [n for n in archive.namelist() if "voices" in n or n.endswith(".wav")]


def test_an_approved_voice_needs_both_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import zipfile

    from tools import package_addon

    monkeypatch.setattr(package_addon, "APPROVED_VOICES", frozenset({"natural"}))
    private = _with_voice(tmp_path / "a", "private-prototype")
    assert package_addon.left_out_voices(private) == ["natural"], "index must say approved"
    approved = _with_voice(tmp_path / "b", "approved")
    names = {p.as_posix() for p in package_addon.package_files(approved)}
    voice = {n for n in names if n.startswith("voices/")}
    assert len(voice) == 2
    assert "voices/natural/index.json" in voice
    assert "stray.mp3" not in names, "audio outside a voice folder never ships"
    target = tmp_path / "out.ankiaddon"
    package_addon.build(target, approved, None)
    with zipfile.ZipFile(target) as archive:
        assert {n for n in archive.namelist() if n.startswith("voices/")} == voice
    clip = next(p for p in (approved / "voices" / "natural").iterdir() if p.suffix == ".wav")
    clip.write_bytes(clip.read_bytes() + b"tampered")
    with pytest.raises(package_addon.PackageError, match="doesn't match"):
        package_addon.package_files(approved)


@pytest.mark.parametrize(
    "name",
    [
        "voices/natural/0123456789abcdef0123.ogg",
        "voices/natural/index.json",
        "sounds/x.mp3",
        "a.wav",
    ],
)
def test_check_rejects_unapproved_audio_in_an_archive(tmp_path: Path, name: str) -> None:
    from tools.package_addon import PackageError, check_archive

    archive = _zip(tmp_path / "x.ankiaddon", {**GOOD_ENTRIES, name: b"OggS"})
    with pytest.raises(PackageError, match=r"voice|audio|unexpected"):
        check_archive(archive)


# -- Phase 5.2C: what the release gate rejects ---------------------------------------------------

GENERATION_FILES = (
    ".venv/lib/python3.11/site-packages/torch/__init__.py",
    "site-packages/chatterbox/tts_turbo.py",
    "voice-lab/generate.py",
    "hf-cache/hub/models--ResembleAI--chatterbox-turbo/snapshots/x/t3.py",
    "model.safetensors",
    "t3_turbo.pt",
    "s3gen.bin",
    "tokenizer.onnx",
    "voices/natural/conds.pt",
)


def test_generation_tooling_and_model_weights_are_never_packaged(tmp_path: Path) -> None:
    """Python files count only as the add-on's own modules (top level, core/, integration/):
    a virtual environment, model cache or generator inside the folder never ships."""
    from tools.package_addon import build, package_files

    addon = _fake_addon(tmp_path)
    for name in GENERATION_FILES:
        (addon / name).parent.mkdir(parents=True, exist_ok=True)
        (addon / name).write_text("x = 1\n")
    names = {p.as_posix() for p in package_files(addon)}
    assert names.isdisjoint(GENERATION_FILES)
    build(tmp_path / "out.ankiaddon", addon, None)


@pytest.mark.parametrize(
    "name",
    [
        ".venv/lib/site-packages/torch/__init__.py",
        "site-packages/perth/__init__.py",
        "voice-lab/generate.py",
        "model.safetensors",
        "voices/natural/t3_turbo.pt",
    ],
)
def test_check_rejects_generation_files_in_an_archive(tmp_path: Path, name: str) -> None:
    from tools.package_addon import PackageError, check_archive

    archive = _zip(tmp_path / "x.ankiaddon", {**GOOD_ENTRIES, name: b"x = 1\n"})
    with pytest.raises(PackageError, match=r"unexpected|voice"):
        check_archive(archive)


def _approved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    from tools import package_addon

    monkeypatch.setattr(package_addon, "APPROVED_VOICES", frozenset({"natural"}))
    addon = _with_voice(tmp_path, "approved")
    (addon / "stray.mp3").unlink()
    folder = addon / "voices" / "natural"
    assert package_addon.approved_voice_files(addon, "natural") is not None, "valid to start"
    return addon, folder


def _rewrite_index(folder: Path, change: Any) -> None:
    index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    change(index)
    (folder / "index.json").write_text(json.dumps(index), encoding="utf-8")


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("stale text", "stale"),
        ("other personality", "stale"),
        ("duplicate entry", "stale"),
        ("no checksum", "stale"),
        ("wrong checksum", "doesn't match"),
        ("missing clip", "doesn't match"),
        ("symlinked clip", "doesn't match"),
        ("unlisted recording", "doesn't list"),
        ("unlisted folder", "doesn't list"),
        ("symlinked index", "symlink"),
        ("unreadable index json", "invalid index"),
    ],
)
def test_an_approved_voice_that_isnt_exactly_its_index_fails_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str, message: str
) -> None:
    """Once a voice is approved, anything off between the folder, its index and the
    message library stops the build: it is never silently packaged or left out."""
    from tools import package_addon

    addon, folder = _approved(tmp_path, monkeypatch)
    clip = next(p for p in folder.iterdir() if p.suffix == ".wav")
    if damage == "stale text":
        _rewrite_index(folder, lambda i: i["clips"][0].update(text="An older wording."))
    elif damage == "other personality":
        _rewrite_index(folder, lambda i: i["clips"][0].update(personality="strict"))
    elif damage == "duplicate entry":
        _rewrite_index(folder, lambda i: i["clips"].append(dict(i["clips"][0])))
    elif damage == "no checksum":
        _rewrite_index(folder, lambda i: i["clips"][0].pop("sha256"))
    elif damage == "wrong checksum":
        _rewrite_index(folder, lambda i: i["clips"][0].update(sha256="0" * 64))
    elif damage == "missing clip":
        clip.unlink()
    elif damage == "symlinked clip":
        outside = tmp_path / "outside.wav"
        outside.write_bytes(clip.read_bytes())
        clip.unlink()
        try:
            clip.symlink_to(outside)
        except OSError:  # pragma: no cover - Windows without symlink rights
            pytest.skip("symlinks unavailable")
    elif damage == "unlisted recording":
        (folder / "0123456789abcdef0123.ogg").write_bytes(b"OggS")
    elif damage == "unlisted folder":
        (folder / "takes").mkdir()
    elif damage == "symlinked index":
        outside = tmp_path / "index.json"
        outside.write_bytes((folder / "index.json").read_bytes())
        (folder / "index.json").unlink()
        try:
            (folder / "index.json").symlink_to(outside)
        except OSError:  # pragma: no cover - Windows without symlink rights
            pytest.skip("symlinks unavailable")
    else:
        (folder / "index.json").write_text('{"status": "approved", "format": 99}')
    with pytest.raises(package_addon.PackageError, match=message):
        package_addon.package_files(addon)
    with pytest.raises(package_addon.PackageError):
        package_addon.build(tmp_path / "out.ankiaddon", addon, None)
    assert not (tmp_path / "out.ankiaddon").exists()


def test_without_any_voice_folder_the_package_is_complete(tmp_path: Path) -> None:
    """A clean install has no recordings at all, and nothing about voices is needed."""
    from tools.package_addon import build, check_archive, left_out_voices, package_files

    addon = _fake_addon(tmp_path)
    assert not (addon / "voices").exists()
    assert left_out_voices(addon) == []
    assert not [p for p in package_files(addon) if p.parts[0] == "voices"]
    target = tmp_path / "out.ankiaddon"
    build(target, addon, None)
    assert check_archive(target)


# -- Vendored code (Phase 6C) ---------------------------------------------------------------------


def test_the_vendored_qr_library_is_unmodified_and_licensed() -> None:
    import hashlib

    from tools.package_addon import VENDORED

    assert hashlib.sha256(VENDORED_QR).hexdigest() == VENDORED["vendor/qrcodegen.py"]
    head = VENDORED_QR[:1500].decode("utf-8")
    assert "Copyright (c) Project Nayuki. (MIT License)" in head
    assert "Permission is hereby granted, free of charge" in head
    provenance = (Path(anki_bully.__file__).parent / "vendor" / "__init__.py").read_text()
    assert VENDORED["vendor/qrcodegen.py"] in provenance


def test_an_edited_vendored_file_fails_the_build(tmp_path: Path) -> None:
    from tools.package_addon import PackageError, build

    addon = _fake_addon(tmp_path)
    (addon / "vendor" / "qrcodegen.py").write_bytes(VENDORED_QR.replace(b"MIT", b"XYZ", 1))
    with pytest.raises(PackageError, match="modified"):
        build(tmp_path / "out.ankiaddon", addon, None)
