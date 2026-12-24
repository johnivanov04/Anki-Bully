from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from anki_bully.core.config import AddonConfig, parse_config
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.messages import CUSTOM_MESSAGE_KEYS, CustomMessages, Personality

CONFIG_JSON = Path(__file__).resolve().parents[1] / "anki_bully" / "config.json"


def test_none_returns_defaults_with_warning() -> None:
    result = parse_config(None)
    assert result.config == AddonConfig()
    assert len(result.warnings) == 1


def test_valid_config_is_parsed_without_warnings() -> None:
    result = parse_config({"enabled": False})
    assert result.config == AddonConfig(enabled=False)
    assert result.warnings == ()


@pytest.mark.parametrize("bad_value", ["yes", 1, None, [], {}])
def test_invalid_enabled_falls_back_to_default(bad_value: object) -> None:
    result = parse_config({"enabled": bad_value})
    assert result.config.enabled is AddonConfig().enabled
    assert any("enabled" in w for w in result.warnings)


def test_unknown_keys_are_ignored_with_warning() -> None:
    result = parse_config({"enabled": True, "from_the_future": 1})
    assert result.config == AddonConfig(enabled=True)
    assert result.warnings == ("Ignoring unknown config key 'from_the_future'.",)


@pytest.mark.parametrize(
    ("value", "expected"), [(5, 5.0), (60, 60.0), (90.5, 90.5), (3600, 3600.0)]
)
def test_valid_threshold(value: float, expected: float) -> None:
    result = parse_config({"inactivity_threshold_seconds": value})
    assert result.config.inactivity_threshold_seconds == expected
    assert isinstance(result.config.inactivity_threshold_seconds, float)
    assert result.warnings == ()


@pytest.mark.parametrize(
    "bad_value", [True, False, "60", None, [], 4.999, 3600.001, 0, -10, float("nan"), float("inf")]
)
def test_invalid_threshold_falls_back_to_default(bad_value: object) -> None:
    result = parse_config({"inactivity_threshold_seconds": bad_value})
    assert result.config.inactivity_threshold_seconds == AddonConfig().inactivity_threshold_seconds
    assert len(result.warnings) == 1
    assert "inactivity_threshold_seconds" in result.warnings[0]


def test_default_threshold_is_60_seconds() -> None:
    assert AddonConfig().inactivity_threshold_seconds == 60.0


def test_config_is_immutable() -> None:
    config = AddonConfig()
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.enabled = False  # type: ignore[misc]


def test_config_json_matches_dataclass_defaults() -> None:
    """config.json is what Anki shows users; it must agree with the code."""
    raw = json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
    defaults = AddonConfig()
    assert list(raw) == [f.name for f in dataclasses.fields(AddonConfig)]
    for f in dataclasses.fields(AddonConfig):
        if f.name != "custom_messages":
            assert raw[f.name] == getattr(defaults, f.name), f.name
    assert raw["custom_messages"] == {key: [] for key in CUSTOM_MESSAGE_KEYS}
    result = parse_config(raw)
    assert result.config == defaults
    assert result.warnings == ()


# -- Phase 3: intervention settings ---------------------------------------------------


def test_phase2_config_still_loads_with_phase3_defaults() -> None:
    """Backwards compatibility: a config saved before Phase 3 gets the new defaults."""
    phase2 = {
        "enabled": True,
        "inactivity_threshold_seconds": 45,
        "adaptive_inactivity": False,
        "focus_loss_detection": True,
        "focus_loss_grace_seconds": 10,
    }
    result = parse_config(phase2)
    assert result.warnings == ()
    config = result.config
    assert config.inactivity_threshold_seconds == 45.0
    assert config.adaptive_inactivity is False
    assert config.focus_loss_grace_seconds == 10.0
    assert config.interventions_enabled is True
    assert config.personality is Personality.FRIENDLY
    assert config.intervention_cooldown_seconds == 30.0
    assert config.escalation is False
    assert config.persistent_reminders is False
    assert config.reminder_interval_seconds == 30.0
    assert config.visual_notifications is True
    assert config.system_notifications is False
    assert config.voice_interventions is False
    assert config.custom_messages == CustomMessages()


def test_defaults_are_friendly_visual_only_and_voice_off() -> None:
    settings = AddonConfig().intervention_settings()
    assert AddonConfig().personality is Personality.FRIENDLY
    assert settings.enabled
    assert settings.visual
    assert not settings.voice
    assert not settings.system_notifications
    assert not settings.escalation
    assert settings.cooldown_seconds == 30.0


def test_intervention_settings_mirror_config() -> None:
    config = parse_config(
        {
            "interventions_enabled": False,
            "intervention_cooldown_seconds": 0,
            "escalation": True,
            "visual_notifications": False,
            "system_notifications": True,
            "voice_interventions": True,
        }
    ).config
    settings = config.intervention_settings()
    assert not settings.enabled
    assert settings.cooldown_seconds == 0.0
    assert settings.escalation
    assert settings.system_notifications
    assert settings.voice
    assert not settings.visual


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("friendly", Personality.FRIENDLY),
        ("strict", Personality.STRICT),
        ("ruthless", Personality.RUTHLESS),
        ("custom", Personality.CUSTOM),
        (" Ruthless ", Personality.RUTHLESS),
    ],
)
def test_valid_personality(value: str, expected: Personality) -> None:
    result = parse_config({"personality": value})
    assert result.config.personality is expected
    assert result.warnings == ()


@pytest.mark.parametrize("bad_value", ["savage", "", None, 2, True, ["ruthless"]])
def test_invalid_personality_falls_back_to_friendly(bad_value: object) -> None:
    """Ruthless is opt-in: nothing but an explicit 'ruthless' selects it."""
    result = parse_config({"personality": bad_value})
    assert result.config.personality is Personality.FRIENDLY
    assert len(result.warnings) == 1
    assert "personality" in result.warnings[0]


@pytest.mark.parametrize(
    ("key", "bad_value"),
    [
        ("intervention_cooldown_seconds", -1),
        ("intervention_cooldown_seconds", 3601),
        ("intervention_cooldown_seconds", "30"),
        ("intervention_cooldown_seconds", float("nan")),
        ("voice_volume", 1.5),
        ("voice_volume", -0.1),
        ("voice_volume", True),
        ("interventions_enabled", "yes"),
        ("escalation", 1),
        ("persistent_reminders", "on"),
        ("reminder_interval_seconds", 9.9),
        ("reminder_interval_seconds", 3601),
        ("reminder_interval_seconds", None),
        ("visual_notifications", None),
        ("system_notifications", "true"),
        ("voice_interventions", 0),
    ],
)
def test_invalid_intervention_settings_fall_back(key: str, bad_value: object) -> None:
    result = parse_config({key: bad_value})
    assert getattr(result.config, key) == getattr(AddonConfig(), key)
    assert len(result.warnings) == 1
    assert key in result.warnings[0]


def test_custom_messages_are_validated_per_key() -> None:
    result = parse_config(
        {
            "custom_messages": {
                "inactivity": ["  Back to work.  ", "", "   ", 42, None, "x" * 201, "x" * 200],
                "focus_loss": ["Come back."],
                "any": ["Focus!"],
            }
        }
    )
    messages = result.config.custom_messages
    assert messages.inactivity == ("Back to work.", "x" * 200)
    assert messages.focus_loss == ("Come back.",)
    assert messages.any_kind == ("Focus!",)
    assert messages.for_kind(DistractionKind.INACTIVITY) == ("Back to work.", "x" * 200, "Focus!")
    assert result.warnings == (
        "Ignoring 5 'custom_messages.inactivity' entries: each must be non-empty text "
        "of at most 200 characters.",
    )


def test_custom_messages_are_capped_per_key() -> None:
    result = parse_config({"custom_messages": {"any": [f"m{i}" for i in range(60)]}})
    assert len(result.config.custom_messages.any_kind) == 50
    assert len(result.warnings) == 1


@pytest.mark.parametrize("bad_value", ["Do your cards!", ["Do your cards!"], 3, True])
def test_custom_messages_must_be_an_object(bad_value: object) -> None:
    result = parse_config({"custom_messages": bad_value})
    assert result.config.custom_messages == CustomMessages()
    assert len(result.warnings) == 1
    assert "Do your cards" not in result.warnings[0]


def test_custom_message_warnings_never_contain_message_text() -> None:
    secret = "my private mantra about my exam"
    result = parse_config(
        {
            "custom_messages": {
                "inactivity": secret,
                "focus_loss": [secret * 10],
                "commute": [secret],  # an unknown key ("phone" became a real one in 6C)
            }
        }
    )
    assert len(result.warnings) == 3
    for warning in result.warnings:
        assert "mantra" not in warning
    assert "mantra" not in repr(result.config)
    assert "mantra" not in str(result.config)


def test_unknown_custom_message_keys_are_reported() -> None:
    result = parse_config({"custom_messages": {"watch": [], "inactivity": ["ok"]}})
    assert result.config.custom_messages.inactivity == ("ok",)
    assert result.warnings == (
        "Ignoring 1 unknown 'custom_messages' key(s) ('watch'); "
        "expected 'inactivity', 'focus_loss', 'any', 'phone'.",
    )


def test_every_distraction_kind_has_a_custom_messages_key() -> None:
    assert set(CUSTOM_MESSAGE_KEYS) - {"any"} == {kind.value for kind in DistractionKind}


def test_reminder_settings_are_parsed_and_passed_on() -> None:
    result = parse_config({"persistent_reminders": True, "reminder_interval_seconds": 45})
    assert result.warnings == ()
    settings = result.config.intervention_settings()
    assert settings.persistent_reminders
    assert settings.reminder_interval_seconds == 45.0
