"""Typed add-on configuration.

Anki hands add-ons their configuration as an untyped ``dict`` (``config.json``
defaults merged with the user's edits). This module turns that dict into an
immutable, validated :class:`AddonConfig`. Invalid values never raise: they
fall back to the default and are reported as warnings, so a hand-edited config
can't break Anki's startup.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AddonConfig:
    """Validated add-on configuration. Defaults must match ``config.json``."""

    enabled: bool = True


@dataclass(frozen=True)
class ConfigParseResult:
    config: AddonConfig
    warnings: tuple[str, ...] = field(default_factory=tuple)


def parse_config(raw: Mapping[str, Any] | None) -> ConfigParseResult:
    """Build an :class:`AddonConfig` from Anki's raw config dict.

    ``raw`` may be ``None`` (Anki returns ``None`` when ``config.json`` is
    missing). Unknown keys are ignored with a warning so that configs written
    by newer versions of the add-on still load.
    """
    defaults = AddonConfig()
    if raw is None:
        return ConfigParseResult(defaults, ("No configuration found; using defaults.",))

    warnings: list[str] = []

    enabled = raw.get("enabled", defaults.enabled)
    if not isinstance(enabled, bool):
        warnings.append(f"'enabled' must be true or false, got {enabled!r}; using default.")
        enabled = defaults.enabled

    known = {"enabled"}
    warnings.extend(f"Ignoring unknown config key {key!r}." for key in sorted(set(raw) - known))

    return ConfigParseResult(AddonConfig(enabled=enabled), tuple(warnings))
