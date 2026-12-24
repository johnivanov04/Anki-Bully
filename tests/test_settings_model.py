"""The settings dialog's pure model: load, edit, validate, save, previews, privacy text."""

from __future__ import annotations

import ast
import json
import random
import re
from pathlib import Path
from typing import Any

import pytest

from anki_bully.core.config import (
    KNOWN_KEYS,
    NUMBER_RANGES,
    TRACKING_FIELDS,
    AddonConfig,
    config_to_raw,
    parse_config,
    requires_tracking_restart,
)
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.messages import (
    MESSAGES,
    PHONE_MESSAGES,
    CustomMessages,
    MessagePicker,
    Personality,
)
from anki_bully.core.settings import (
    CUSTOM_CATEGORY_LABELS,
    PERSONALITY_INFO,
    PRIVACY_POINTS,
    MessagePreview,
    SettingsError,
    SettingsSession,
)
from anki_bully.core.voice import VoiceType

PACKAGE = Path(__file__).resolve().parents[1] / "anki_bully"
DIALOG_SOURCE = PACKAGE / "integration" / "settings_dialog.py"
CONFIG_JSON = PACKAGE / "config.json"

EVERY_OPTION: dict[str, Any] = {
    "enabled": False,
    "inactivity_threshold_seconds": 90.5,
    "adaptive_inactivity": False,
    "focus_loss_detection": False,
    "focus_loss_grace_seconds": 12,
    "interventions_enabled": False,
    "personality": "ruthless",
    "intervention_cooldown_seconds": 0,
    "escalation": True,
    "persistent_reminders": True,
    "reminder_interval_seconds": 45,
    "visual_notifications": False,
    "system_notifications": True,
    "voice_interventions": True,
    "voice_volume": 0.35,
    "voice_type": "natural",
    "custom_messages": {
        "inactivity": ["Idle!"],
        "focus_loss": ["Back!"],
        "any": ["Focus."],
        "phone": ["Phone!"],
    },
    "analytics_enabled": True,
    "persist_adaptive_history": True,
    "mobile_companion": True,
    "mobile_companion_port": 50123,
}


def defaults_raw() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
    return raw


# -- Serialization ---------------------------------------------------------------------


def test_every_option_is_covered_by_the_fixture() -> None:
    assert set(EVERY_OPTION) == KNOWN_KEYS


def test_defaults_serialize_to_config_json_exactly() -> None:
    raw = config_to_raw(AddonConfig())
    assert raw == defaults_raw()
    assert list(raw) == list(defaults_raw())


def test_every_option_round_trips() -> None:
    config = parse_config(EVERY_OPTION).config
    assert config_to_raw(config) == EVERY_OPTION
    assert parse_config(config_to_raw(config)).config == config


def test_number_ranges_match_the_parser() -> None:
    for name, (low, high) in NUMBER_RANGES.items():
        assert parse_config({name: low}).warnings == ()
        assert parse_config({name: high}).warnings == ()
        assert parse_config({name: low - 0.001}).warnings
        assert parse_config({name: high + 0.001}).warnings


def test_tracking_fields_decide_restarts() -> None:
    base = AddonConfig()
    for name in KNOWN_KEYS - {"custom_messages", "personality"}:
        value = getattr(base, name)
        changed = parse_config({**config_to_raw(base), name: _different(name, value)}).config
        assert requires_tracking_restart(base, changed) is (name in TRACKING_FIELDS), name
    custom = parse_config({"personality": "strict", "custom_messages": {"any": ["x"]}}).config
    assert not requires_tracking_restart(base, custom)


def _different(name: str, value: Any) -> Any:
    if isinstance(value, bool):
        return not value
    if isinstance(value, VoiceType):
        return next(v.value for v in VoiceType if v is not value)
    if name == "mobile_companion_port":
        return value + 1
    low, high = NUMBER_RANGES[name]
    return high if value != high else low


# -- Loading --------------------------------------------------------------------------------


def test_loads_every_option() -> None:
    session = SettingsSession(EVERY_OPTION)
    assert session.draft == parse_config(EVERY_OPTION).config
    assert session.custom("inactivity") == ["Idle!"]
    assert session.custom("focus_loss") == ["Back!"]
    assert session.custom("any") == ["Focus."]
    assert session.load_warnings == ()
    assert not session.modified


def test_missing_config_loads_defaults() -> None:
    session = SettingsSession(None)
    assert session.draft == AddonConfig()
    assert session.load_warnings == ("No configuration found; using defaults.",)


def test_invalid_stored_values_are_reported_without_message_text() -> None:
    session = SettingsSession(
        {
            "inactivity_threshold_seconds": -3,
            "personality": "savage",
            "custom_messages": {"any": ["fine", "", "secret " * 50]},
            "future_key": 1,
        }
    )
    assert session.draft.inactivity_threshold_seconds == 60.0
    assert session.draft.personality is Personality.FRIENDLY
    assert session.custom("any") == ["fine"]
    assert len(session.load_warnings) == 3, "unknown keys are not a problem to report"
    assert all("secret" not in w for w in session.load_warnings)


# -- Editing ----------------------------------------------------------------------------------


def test_every_setting_can_be_changed_and_saved() -> None:
    session = SettingsSession(defaults_raw())
    for name, value in EVERY_OPTION.items():
        if name != "custom_messages":
            session.set(**{name: value})
    for key, texts in EVERY_OPTION["custom_messages"].items():
        for text in texts:
            session.add_custom(key, text)
    assert session.modified
    assert session.build_raw() == EVERY_OPTION


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"inactivity_threshold_seconds": 4.9}, ValueError),
        ({"focus_loss_grace_seconds": 301}, ValueError),
        ({"voice_volume": 1.01}, ValueError),
        ({"reminder_interval_seconds": 9}, ValueError),
        ({"intervention_cooldown_seconds": float("nan")}, ValueError),
        ({"intervention_cooldown_seconds": True}, ValueError),
        ({"escalation": "yes"}, ValueError),
        ({"personality": "savage"}, ValueError),
        ({"custom_messages": {}}, KeyError),
        ({"no_such_setting": 1}, KeyError),
    ],
)
def test_invalid_edits_are_rejected(changes: dict[str, Any], error: type[Exception]) -> None:
    session = SettingsSession(defaults_raw())
    with pytest.raises(error):
        session.set(**changes)
    assert session.draft == AddonConfig()


def test_full_ranges_are_accepted() -> None:
    session = SettingsSession(defaults_raw())
    for name, (low, high) in NUMBER_RANGES.items():
        session.set(**{name: low})
        session.set(**{name: high})
        assert getattr(session.draft, name) == high


def test_restore_defaults_only_changes_the_draft() -> None:
    session = SettingsSession(EVERY_OPTION)
    session.restore_defaults()
    assert session.draft == AddonConfig()
    assert all(session.custom(key) == [] for key in CUSTOM_CATEGORY_LABELS)
    assert session.loaded == parse_config(EVERY_OPTION).config, "nothing applied until saved"
    assert session.modified
    assert session.build_raw() == defaults_raw()


def test_unknown_keys_are_preserved_when_saving() -> None:
    session = SettingsSession({**defaults_raw(), "from_a_newer_version": {"x": [1]}})
    session.set(personality="strict")
    raw = session.build_raw()
    assert raw["from_a_newer_version"] == {"x": [1]}
    assert raw["personality"] == "strict"


# -- Custom messages --------------------------------------------------------------------------


def test_custom_categories_map_to_config_keys() -> None:
    assert list(CUSTOM_CATEGORY_LABELS) == ["any", "inactivity", "focus_loss", "phone"]
    session = SettingsSession(defaults_raw())
    session.add_custom("any", "A")
    session.add_custom("inactivity", "I")
    session.add_custom("focus_loss", "F")
    assert session.custom_messages() == CustomMessages(
        inactivity=("I",), focus_loss=("F",), any_kind=("A",)
    )


def test_add_edit_remove_custom_messages() -> None:
    session = SettingsSession(defaults_raw())
    first = session.add_custom("inactivity", "one")
    second = session.add_custom("inactivity", "two")
    session.edit_custom("inactivity", first, "  uno  ")
    session.remove_custom("inactivity", second)
    assert session.custom("inactivity") == ["  uno  "]
    assert session.custom_messages().inactivity == ("uno",)
    with pytest.raises(KeyError):
        session.add_custom("watch", "x")


def test_blank_custom_messages_are_dropped_not_errors() -> None:
    session = SettingsSession(defaults_raw())
    session.add_custom("any", "")
    session.add_custom("any", "   ")
    assert session.problems() == []
    assert session.build_raw()["custom_messages"]["any"] == []


def test_too_long_and_too_many_custom_messages_block_saving() -> None:
    session = SettingsSession(defaults_raw())
    session.add_custom("focus_loss", "fine")
    session.add_custom("focus_loss", "private " * 30)
    for i in range(50):
        session.add_custom("any", f"m{i}")
    problems = session.problems()
    assert problems == [
        "Switching away (focus loss) message 2 is longer than 200 characters (239)."
    ]
    session.add_custom("any", "m50")
    problems = session.problems()
    assert "Any distraction has 51 messages; the limit is 50." in problems
    assert any("message 2 is longer than 200 characters" in p for p in problems)
    assert all("private" not in p for p in problems)
    with pytest.raises(SettingsError) as raised:
        session.build_raw()
    assert raised.value.problems == tuple(problems)
    assert session.modified


def test_custom_mixing_behavior_is_unchanged() -> None:
    """The dialog stores the same shape; the picker's mixing rules apply as before."""
    session = SettingsSession(defaults_raw())
    session.add_custom("inactivity", "Mine.")
    config = session.build_config()
    picker = MessagePicker(config.personality, config.custom_messages, random.Random(0))
    pool = {
        picker.compose(DistractionKind.INACTIVITY).text
        for _ in range(len(MESSAGES[Personality.FRIENDLY][DistractionKind.INACTIVITY]) + 1)
    }
    assert "Mine." in pool
    assert len(pool) > 1


# -- Conflicts ---------------------------------------------------------------------------------


def test_external_changes_are_detected() -> None:
    raw = defaults_raw()
    session = SettingsSession(raw)
    assert not session.changed_externally(defaults_raw())
    assert session.changed_externally({**raw, "personality": "strict"})
    assert session.changed_externally(None)
    raw["personality"] = "strict"  # mutating the caller's dict later doesn't matter
    assert not session.changed_externally(defaults_raw())


# -- Previews ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "personality", [Personality.FRIENDLY, Personality.STRICT, Personality.RUTHLESS]
)
@pytest.mark.parametrize("kind", list(DistractionKind))
def test_previews_come_from_the_real_library(
    personality: Personality, kind: DistractionKind
) -> None:
    preview = MessagePreview(personality, rng=random.Random(1))
    library = MESSAGES[personality].get(kind) or PHONE_MESSAGES[personality]
    seen: list[str] = []
    for _ in range(6):  # 18 draws cover the 15- or 16-message library
        batch = preview.samples(kind, 3)
        assert len(batch) == 3
        assert len({m.text for m in batch}) == 3
        seen.extend(m.text for m in batch)
    assert set(seen) <= set(library)
    assert set(seen) == set(library), "show more continues through the whole library"


def test_previews_show_custom_messages_and_flag_them() -> None:
    preview = MessagePreview(Personality.CUSTOM, CustomMessages(focus_loss=("Mine.",)))
    focus = preview.samples(DistractionKind.FOCUS_LOSS, 3)
    assert [(m.text, m.custom) for m in focus] == [("Mine.", True)]
    inactivity = preview.samples(DistractionKind.INACTIVITY, 3)
    assert all(not m.custom for m in inactivity), "Friendly fills empty categories"


# -- Personality descriptions and privacy text -----------------------------------------


def test_every_personality_is_described_and_ruthless_warns_about_profanity() -> None:
    assert set(PERSONALITY_INFO) == set(Personality)
    ruthless = PERSONALITY_INFO[Personality.RUTHLESS]
    assert ruthless.warning is not None
    assert "profanity" in ruthless.warning.lower()
    assert all(
        info.warning is None
        for p, info in PERSONALITY_INFO.items()
        if p is not Personality.RUTHLESS
    )
    assert AddonConfig().personality is Personality.FRIENDLY


def test_privacy_summary_covers_the_required_points() -> None:
    text = " ".join(f"{title} {body}" for title, body in PRIVACY_POINTS).lower()
    for phrase in (
        "camera",
        "microphone",
        "screen",
        "which app you switched to",
        "websites",
        "card and note content",
        "no network requests",
        "cloud",
        "in memory",
        "off until you turn them on",
        "never synced",
        "delete them",
    ):
        assert phrase in text, phrase


FORBIDDEN_MODULES = {
    "socket",
    "ssl",
    "urllib",
    "http",
    "requests",
    "aiohttp",
    "ftplib",
    "smtplib",
    "subprocess",
    "PyQt6.QtNetwork",
}
FORBIDDEN_NAMES = {
    "QNetworkAccessManager",
    "QTcpSocket",
    "QUdpSocket",
    "QCamera",
    "QMediaCaptureSession",
    "QAudioInput",
    "QAudioSource",
    "QMediaRecorder",
    "QImageCapture",
    "QMediaDevices",
    "QScreenCapture",
    "QWindowCapture",
    "grabWindow",
    "grabWidget",
}
MULTIMEDIA = "PyQt6.QtMultimedia"
MULTIMEDIA_MODULE = PACKAGE / "integration" / "voice.py"
"""The only module allowed to import Qt Multimedia (Phase 5.2B), and only for playback."""
MULTIMEDIA_ALLOWED = {"QMediaPlayer", "QAudioOutput", "QAudioDevice"}
"""``QAudioDevice`` only default-constructed: "the default output" (no device listing)."""


NETWORK_MODULE = PACKAGE / "integration" / "companion_link.py"
"""The only module allowed network access (Phase 6C): the phone companion's local
listener. It may import ``socket`` and ``ssl`` and nothing else from the network list;
:func:`test_the_companion_link_only_listens_locally` restricts what it does with them."""
NETWORK_ALLOWED = {"socket", "ssl"}


STORAGE_MODULE = PACKAGE / "core" / "storage.py"
"""The only module allowed to touch files (local data under ``user_files``, Phase 5)."""
FILE_MODULES = {"sqlite3", "shutil", "tempfile", "dbm", "shelve", "pickle"}
FILE_NAMES = {"open", "write_text", "write_bytes", "unlink", "mkdir", "rmdir", "rename"}


@pytest.mark.parametrize("path", sorted(PACKAGE.rglob("*.py")), ids=lambda p: p.name)
def test_privacy_claims_hold_in_the_code(path: Path) -> None:
    """No network, camera, microphone, screen capture or subprocesses anywhere, and
    file access only in the storage module."""
    may_touch_files = path == STORAGE_MODULE
    allowed_network = NETWORK_ALLOWED if path == NETWORK_MODULE else set()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(MULTIMEDIA), alias.name
                if alias.name in allowed_network:
                    continue
                assert alias.name.split(".")[0] not in FORBIDDEN_MODULES, alias.name
                assert alias.name not in FORBIDDEN_MODULES, alias.name
                if not may_touch_files:
                    assert alias.name.split(".")[0] not in FILE_MODULES, alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith(MULTIMEDIA):
                # Playback only: no recording, capture or device listing.
                assert path == MULTIMEDIA_MODULE, f"{path.name} imports Qt Multimedia"
                assert node.module == MULTIMEDIA, node.module
                assert {a.name for a in node.names} <= MULTIMEDIA_ALLOWED, node.module
            assert node.module.split(".")[0] not in FORBIDDEN_MODULES, node.module
            assert node.module not in FORBIDDEN_MODULES, node.module
            if not may_touch_files:
                assert node.module.split(".")[0] not in FILE_MODULES, node.module
            for alias in node.names:
                assert alias.name not in FORBIDDEN_NAMES, alias.name
        elif isinstance(node, ast.Name | ast.Attribute):
            name = node.id if isinstance(node, ast.Name) else node.attr
            assert name not in FORBIDDEN_NAMES, name
            if not may_touch_files:
                assert name not in FILE_NAMES, f"{path.name} touches files ({name})"


def _calls(tree: ast.AST) -> list[tuple[str, ast.Call]]:
    return [
        (
            node.func.attr
            if isinstance(node.func, ast.Attribute)
            else getattr(node.func, "id", ""),
            node,
        )
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    ]


def test_the_companion_link_only_listens_locally() -> None:
    """The network exception is as narrow as it can be: the companion link accepts
    connections on one local address; it never connects out, resolves names, sends
    datagrams or speaks HTTP. Its one ``connect`` is the route probe in
    ``local_address`` (a UDP socket that finds the LAN address and sends nothing)."""
    tree = ast.parse(NETWORK_MODULE.read_text(encoding="utf-8"))
    banned = {
        "create_connection",
        "sendto",
        "sendmsg",
        "getaddrinfo",
        "gethostbyname",
        "gethostbyname_ex",
        "gethostbyaddr",
        "getfqdn",
        "urlopen",
        "HTTPConnection",
        "socketpair",
        "fromfd",
        "connect_ex",
        "load_verify_locations",
        "set_default_verify_paths",
        "load_default_certs",
        "create_default_context",
    }
    for name, _call in _calls(tree):
        assert name not in banned, name
    probes = [
        fn
        for fn in ast.walk(tree)
        if isinstance(fn, ast.FunctionDef) and any(name == "connect" for name, _ in _calls(fn))
    ]
    assert [fn.name for fn in probes] == ["local_address"]
    probe_source = ast.unparse(probes[0])
    assert "SOCK_DGRAM" in probe_source
    assert "send" not in probe_source
    servers = [call for name, call in _calls(tree) if name == "create_server"]
    assert len(servers) == 1  # one listener, bound to the chosen local address
    # Nothing outside the companion modules may import it.
    for path in PACKAGE.rglob("*.py"):
        if path.name in ("companion_link.py", "companion.py"):
            continue
        assert "companion_link" not in path.read_text(encoding="utf-8"), path.name


def test_storage_stays_inside_user_files() -> None:
    """The storage module never names another location: no home folder, no Anki
    profile or collection paths, no temporary or system folders."""
    source = STORAGE_MODULE.read_text(encoding="utf-8")
    for pattern in ("expanduser", "home(", "Anki2", "collection.", "gettempdir", "environ"):
        assert pattern not in source, pattern


def test_dialog_sets_no_colors_or_styles() -> None:
    """Theme safety: everything comes from Anki's palette (light and dark)."""
    source = DIALOG_SOURCE.read_text(encoding="utf-8")
    for pattern in (r"setStyleSheet", r"QColor", r"QPalette", r"#[0-9a-fA-F]{3,6}\b", r"color\s*:"):
        assert not re.search(pattern, source), pattern
