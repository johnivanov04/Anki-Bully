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


def test_config_is_immutable() -> None:
    config = AddonConfig()
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.enabled = False  # type: ignore[misc]


def test_config_json_matches_dataclass_defaults() -> None:
    """config.json is what Anki shows users; it must agree with the code."""
    raw = json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
    assert raw == dataclasses.asdict(AddonConfig())
    assert parse_config(raw).warnings == ()
