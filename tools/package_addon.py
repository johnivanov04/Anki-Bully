"""Build and check the ``.ankiaddon`` release package.

Usage:

    python tools/package_addon.py                 # dist/anki_bully-<version>.ankiaddon (+ .sha256)
    python tools/package_addon.py OUTPUT.ankiaddon
    python tools/package_addon.py --check FILE.ankiaddon

The package is a zip of the add-on folder's *contents* (no top-level folder,
as AnkiWeb and "Install from file" require), chosen by an allowlist: the
Python modules (at the top level and in ``core/``, ``integration/`` and
``vendor/`` only; vendored files must match :data:`VENDORED`), ``config.json``,
``config.md``, ``manifest.json`` and ``user_files/README.txt``. Everything else is left
out, notably:

- ``meta.json`` (Anki's copy of your settings, including custom messages);
- everything else in ``user_files/``: focus analytics and learned-timing
  databases, their SQLite side files (``-journal``, ``-wal``, ``-shm``),
  set-aside ``.corrupt`` copies, ``profile-key.salt`` and the profile folders;
- exported CSV reports, caches (``__pycache__``, ``.pyc``), OS clutter, and
  anything outside the add-on folder (tests, tools, virtual environments);
- Python files anywhere else: a virtual environment, model cache or voice
  generation tooling inside the folder (``.venv/``, ``site-packages/``,
  ``hf-cache/``, ``voice-lab/``) never ships, and neither do model weights;
- symlinks, which are never followed;
- natural-voice recordings (``voices/``) unless that voice passes the
  release gate below.

**Voice release gate.** A voice's recordings are packaged only if the voice
is listed in :data:`APPROVED_VOICES` *and* its ``index.json`` says
``"status": "approved"``, and then only its index and the clips the index
lists, each checked against its SHA-256. An approved voice also fails the
build (rather than being left out) if its index is a symlink, lists a line
that is no longer in the message library (a stale recording), lists the
same file twice or is otherwise invalid, or if its folder holds anything the
index doesn't list (an unreviewed recording). :data:`APPROVED_VOICES` stays empty
until written redistribution permission is on file (see ``docs/VOICE.md``),
so today no recording can be packaged: private development recordings in a
symlinked install are left out (with a notice), and ``--check`` rejects any
archive containing audio or ``voices/`` entries of a voice that isn't approved.

This matters most for a development checkout symlinked into Anki's add-ons
folder: there, ``anki_bully/user_files`` holds the developer's real data.

Building refuses to continue if the version in ``pyproject.toml``,
``anki_bully/__init__.py`` and ``manifest.json`` differ, if the manifest is
invalid, or if a module doesn't compile. The archive is reproducible: the
same files give byte-identical output (sorted entries, fixed timestamps and
permissions), and a ``.sha256`` file is written next to it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))  # the message library (pure Python) for voice indexes
ADDON = REPO / "anki_bully"
PYPROJECT = REPO / "pyproject.toml"
PACKAGE_NAME = "anki_bully"
ALLOWED_TOP_LEVEL = {"config.json", "config.md", "manifest.json"}
ALLOWED_SUFFIXES = {".py"}
MODULE_DIRS = {(), ("core",), ("integration",), ("vendor",)}
"""Folders whose Python modules are the add-on (anything else is tooling or a dependency)."""
VENDORED = {
    "vendor/qrcodegen.py": "b089855caf16185c61421ea4927c1b213cf9468940d71fa8ab11ef83662dcc84",
}
"""Third-party files bundled unmodified, with their SHA-256 (see anki_bully/vendor/__init__.py).
A build or check fails if one differs: vendored code is never edited in place."""
ALLOWED_USER_FILES = {"README.txt"}
EXCLUDED_PARTS = {"__pycache__"}
FIXED_TIME = (2020, 1, 1, 0, 0, 0)
"""Timestamp stored for every entry, so builds are reproducible."""
FILE_MODE = 0o100644 << 16
"""A regular file, rw-r--r--."""
MAX_PACKAGE_BYTES = 5 * 1024 * 1024
"""Far above the real size (~0.1 MB); a bigger archive means something unintended got in."""
VOICES_DIR = "voices"
APPROVED_VOICES: frozenset[str] = frozenset()
"""Voice folders whose recordings may be redistributed. Empty: permission for the
natural voice (Chatterbox Turbo's built-in voice) is pending. Add a folder name only
with written permission on file; see docs/VOICE.md. A test pins this."""
AUDIO_SUFFIXES = {".ogg", ".opus", ".oga", ".mp3", ".wav", ".flac", ".m4a", ".aac", ".aiff"}
VOICE_CLIP_SUFFIXES = {".ogg", ".mp3", ".wav"}


class PackageError(Exception):
    pass


def approved_voice_files(addon: Path, voice: str) -> list[Path] | None:
    """The files of ``voices/<voice>`` to package, or ``None`` if it may not be packaged.

    Both keys are needed: the voice is in :data:`APPROVED_VOICES` and its index says
    ``approved``. Raises :class:`PackageError` if an approved voice's index lists a clip
    that's missing, a symlink, or doesn't match its checksum.
    """
    if voice not in APPROVED_VOICES:
        return None
    folder = addon / VOICES_DIR / voice
    index_path = folder / "index.json"
    if index_path.is_symlink():
        raise PackageError(f"voices/{voice}: index.json is a symlink")
    try:
        data = index_path.read_bytes()
        index = json.loads(data.decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(index, dict) or index.get("status") != "approved":
        return None
    from anki_bully.core.voice import parse_index

    try:
        parsed = parse_index(data)
    except ValueError as exc:
        raise PackageError(f"voices/{voice}: invalid index ({exc})") from exc
    entries = index.get("clips", [])
    if parsed.ignored or len(parsed.clips) != len(entries):
        raise PackageError(
            f"voices/{voice}: {parsed.ignored} index entries are stale (not a current "
            "library line), duplicated or invalid; re-record or remove them"
        )
    files = [Path(VOICES_DIR, voice, "index.json")]
    for entry in entries:
        name = str(entry.get("file", "")) if isinstance(entry, dict) else ""
        clip = folder / name
        if (
            Path(name).name != name
            or Path(name).suffix not in VOICE_CLIP_SUFFIXES
            or clip.is_symlink()
            or not clip.is_file()
            or hashlib.sha256(clip.read_bytes()).hexdigest() != entry.get("sha256")
        ):
            raise PackageError(f"voices/{voice}: clip {name!r} is missing or doesn't match")
        files.append(Path(VOICES_DIR, voice, name))
    listed = {f.name for f in files}
    unlisted = sorted(p.name for p in folder.iterdir() if p.name not in listed)
    if unlisted:
        raise PackageError(f"voices/{voice}: files the index doesn't list: {unlisted}")
    return files


def left_out_voices(addon: Path = ADDON) -> list[str]:
    """Voice folders present but not approved for packaging (private recordings)."""
    folder = addon / VOICES_DIR
    if not folder.is_dir():
        return []
    return sorted(
        p.name
        for p in folder.iterdir()
        if p.is_dir() and approved_voice_files(addon, p.name) is None
    )


def check_vendored(addon: Path = ADDON) -> None:
    """Raise :class:`PackageError` if a vendored file is missing or differs from upstream."""
    for vendored, digest in VENDORED.items():
        path = addon / vendored
        if path.is_symlink() or not path.is_file():
            raise PackageError(f"vendored {vendored} is missing")
        if sha256(path) != digest:
            raise PackageError(f"vendored {vendored} was modified (expected SHA-256 {digest})")


def package_files(addon: Path = ADDON) -> list[Path]:
    """Paths (relative to ``addon``) that belong in a release package, sorted."""
    check_vendored(addon)
    chosen: list[Path] = []
    voices = addon / VOICES_DIR
    if voices.is_dir() and not voices.is_symlink():
        for voice in sorted(p.name for p in voices.iterdir() if p.is_dir() and not p.is_symlink()):
            chosen.extend(approved_voice_files(addon, voice) or [])
    for path in sorted(addon.rglob("*")):
        relative = path.relative_to(addon)
        if path.is_symlink() or not path.is_file():
            continue
        if EXCLUDED_PARTS & set(relative.parts):
            continue
        if relative.parts[0] == VOICES_DIR or relative.suffix.lower() in AUDIO_SUFFIXES:
            continue  # recordings only through the voice release gate (above)
        if relative.parts[0] == "user_files":
            if len(relative.parts) == 2 and relative.name in ALLOWED_USER_FILES:
                chosen.append(relative)
            continue
        top_level_file = len(relative.parts) == 1 and relative.name in ALLOWED_TOP_LEVEL
        module = relative.suffix in ALLOWED_SUFFIXES and relative.parts[:-1] in MODULE_DIRS
        if top_level_file or module:
            chosen.append(relative)
    return sorted(chosen, key=lambda p: p.as_posix())


def _init_version(text: str) -> str:
    match = re.search(r'^__version__ = "([^"]+)"', text, re.MULTILINE)
    return match.group(1) if match else ""


def versions(addon: Path = ADDON, pyproject: Path | None = PYPROJECT) -> dict[str, str]:
    """The version recorded in each place (``pyproject.toml`` only if given and present)."""
    found = {"__init__.py": _init_version((addon / "__init__.py").read_text(encoding="utf-8"))}
    manifest = json.loads((addon / "manifest.json").read_text(encoding="utf-8"))
    found["manifest.json"] = str(manifest.get("human_version", ""))
    if pyproject is not None and pyproject.exists():
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        found["pyproject.toml"] = str(data["project"]["version"])
    return found


def check_manifest(manifest: dict[str, object]) -> list[str]:
    problems = []
    if manifest.get("package") != PACKAGE_NAME:
        problems.append(f"manifest 'package' must be {PACKAGE_NAME!r}")
    if not manifest.get("name"):
        problems.append("manifest needs a 'name'")
    min_version = manifest.get("min_point_version")
    if isinstance(min_version, bool) or not isinstance(min_version, int) or min_version < 250700:
        problems.append("manifest 'min_point_version' must be at least 250700 (Anki 25.07)")
    if not isinstance(manifest.get("human_version"), str):
        problems.append("manifest needs a 'human_version'")
    return problems


def check_source(addon: Path = ADDON, pyproject: Path | None = PYPROJECT) -> str:
    """Validate the add-on folder before packaging. Returns the version."""
    found = versions(addon, pyproject)
    if len(set(found.values())) != 1 or not next(iter(found.values())):
        raise PackageError(f"versions disagree: {found}")
    manifest = json.loads((addon / "manifest.json").read_text(encoding="utf-8"))
    problems = check_manifest(manifest)
    for relative in package_files(addon):
        if relative.suffix == ".py":
            source = (addon / relative).read_text(encoding="utf-8")
            try:
                compile(source, relative.as_posix(), "exec")
            except SyntaxError as exc:
                problems.append(f"{relative.as_posix()} doesn't compile ({exc.msg})")
    try:
        json.loads((addon / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        problems.append("config.json is missing or isn't valid JSON")
    if problems:
        raise PackageError("; ".join(problems))
    return next(iter(found.values()))


def build(target: Path, addon: Path = ADDON, pyproject: Path | None = PYPROJECT) -> list[Path]:
    """Write the package (and ``<target>.sha256``). Returns the packaged paths."""
    check_source(addon, pyproject)
    files = package_files(addon)
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w") as archive:
        for relative in files:
            info = zipfile.ZipInfo(relative.as_posix(), FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix, so the stored mode means the same everywhere
            info.external_attr = FILE_MODE
            archive.writestr(info, (addon / relative).read_bytes(), compresslevel=9)
    check_archive(target)
    target.with_name(target.name + ".sha256").write_text(
        f"{sha256(target)}  {target.name}\n", encoding="ascii"
    )
    return files


def copy_addon(destination: Path, addon: Path = ADDON) -> list[Path]:
    """Copy the packaged files into ``destination`` (headless test installs)."""
    files = package_files(addon)
    for relative in files:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((addon / relative).read_bytes())
    return files


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_archive(path: Path) -> str:
    """Validate a built package as Anki and AnkiWeb will see it. Returns its version."""
    if path.stat().st_size > MAX_PACKAGE_BYTES:
        raise PackageError(f"{path.name} is unexpectedly large")
    problems: list[str] = []
    version = ""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for info in archive.infolist():
            name = info.filename
            pure = PurePosixPath(name)
            if pure.is_absolute() or ".." in pure.parts or "\\" in name:
                problems.append(f"unsafe path {name!r}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                problems.append(f"symlink entry {name!r}")
            if EXCLUDED_PARTS & set(pure.parts) or name.endswith(".pyc"):
                problems.append(f"cache file {name!r}")
            if pure.parts and pure.parts[0] == "user_files" and name != "user_files/README.txt":
                problems.append(f"local data {name!r}")
            if pure.name == "meta.json":
                problems.append("meta.json (personal settings) is included")
            voice_entry = len(pure.parts) == 3 and pure.parts[0] == VOICES_DIR
            if voice_entry and pure.parts[1] not in APPROVED_VOICES:
                problems.append(f"unapproved voice recording {name!r}")
            elif pure.suffix.lower() in AUDIO_SUFFIXES and not voice_entry:
                problems.append(f"audio file outside an approved voice {name!r}")
            allowed = (
                name in ALLOWED_TOP_LEVEL
                or name == "user_files/README.txt"
                or (pure.suffix in ALLOWED_SUFFIXES and pure.parts[:-1] in MODULE_DIRS)
                or (
                    voice_entry
                    and pure.parts[1] in APPROVED_VOICES
                    and (pure.name == "index.json" or pure.suffix in VOICE_CLIP_SUFFIXES)
                )
            )
            if not allowed:
                problems.append(f"unexpected file {name!r}")
        for vendored, digest in VENDORED.items():
            if vendored not in names:
                problems.append(f"vendored {vendored} is missing")
            elif hashlib.sha256(archive.read(vendored)).hexdigest() != digest:
                problems.append(f"vendored {vendored} was modified")
        if "__init__.py" not in names:
            problems.append("no __init__.py at the top level (is there a top-level folder?)")
        if "user_files/README.txt" not in names:
            problems.append("user_files/README.txt is missing (Anki creates the folder from it)")
        if "manifest.json" not in names:
            problems.append("no manifest.json")
        else:
            manifest = json.loads(archive.read("manifest.json"))
            problems.extend(check_manifest(manifest))
            version = str(manifest.get("human_version", ""))
            init = archive.read("__init__.py").decode("utf-8") if "__init__.py" in names else ""
            if _init_version(init) != version:
                problems.append("manifest and __init__.py versions differ")
    if problems:
        raise PackageError("; ".join(problems))
    return version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build or check the Anki Bully package.")
    parser.add_argument("output", nargs="?", type=Path, help="where to write the package")
    parser.add_argument("--check", type=Path, metavar="FILE", help="validate an existing package")
    args = parser.parse_args(argv)
    try:
        if args.check is not None:
            version = check_archive(args.check)
            print(f"{args.check.name}: OK, version {version}, sha256 {sha256(args.check)}")
            return 0
        version = check_source()
        target = args.output or REPO / "dist" / f"{PACKAGE_NAME}-{version}.ankiaddon"
        files = build(target)
        for voice in left_out_voices():
            print(
                f"Left out voices/{voice}: not approved for redistribution (see docs/VOICE.md).",
                file=sys.stderr,
            )
    except PackageError as exc:
        print(f"Package check failed: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {target} ({len(files)} files), sha256 {sha256(target)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
