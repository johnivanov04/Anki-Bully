from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from anki_bully.core.config import AddonConfig, parse_config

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
    assert raw == dataclasses.asdict(AddonConfig())
    assert parse_config(raw).warnings == ()
