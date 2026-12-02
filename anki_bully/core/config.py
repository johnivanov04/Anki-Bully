"""Typed add-on configuration.

Anki hands add-ons their configuration as an untyped ``dict`` (``config.json``
defaults merged with the user's edits). This module turns that dict into an
immutable, validated :class:`AddonConfig`. Invalid values never raise: they
fall back to the default and are reported as warnings, so a hand-edited config
can't break Anki's startup.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Any

MIN_INACTIVITY_THRESHOLD_SECONDS = 5.0
MAX_INACTIVITY_THRESHOLD_SECONDS = 3600.0
MIN_FOCUS_GRACE_SECONDS = 1.0
MAX_FOCUS_GRACE_SECONDS = 300.0


@dataclass(frozen=True)
class AddonConfig:
    """Validated add-on configuration. Defaults must match ``config.json``."""

    enabled: bool = True
    inactivity_threshold_seconds: float = 60.0
    """Fixed threshold; also used while adaptive detection lacks enough history."""
    adaptive_inactivity: bool = True
    focus_loss_detection: bool = True
    focus_loss_grace_seconds: float = 5.0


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

    config = AddonConfig(
        enabled=_parse_bool(raw, "enabled", defaults.enabled, warnings),
        inactivity_threshold_seconds=_parse_seconds(
            raw,
            "inactivity_threshold_seconds",
            defaults.inactivity_threshold_seconds,
            MIN_INACTIVITY_THRESHOLD_SECONDS,
            MAX_INACTIVITY_THRESHOLD_SECONDS,
            warnings,
        ),
        adaptive_inactivity=_parse_bool(
            raw, "adaptive_inactivity", defaults.adaptive_inactivity, warnings
        ),
        focus_loss_detection=_parse_bool(
            raw, "focus_loss_detection", defaults.focus_loss_detection, warnings
        ),
        focus_loss_grace_seconds=_parse_seconds(
            raw,
            "focus_loss_grace_seconds",
            defaults.focus_loss_grace_seconds,
            MIN_FOCUS_GRACE_SECONDS,
            MAX_FOCUS_GRACE_SECONDS,
            warnings,
        ),
    )
    known = {f.name for f in fields(AddonConfig)}
    warnings.extend(f"Ignoring unknown config key {key!r}." for key in sorted(set(raw) - known))
    return ConfigParseResult(config, tuple(warnings))


def _parse_bool(raw: Mapping[str, Any], key: str, default: bool, warnings: list[str]) -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        warnings.append(f"'{key}' must be true or false, got {value!r}; using default.")
        return default
    return value


def _parse_seconds(
    raw: Mapping[str, Any],
    key: str,
    default: float,
    minimum: float,
    maximum: float,
    warnings: list[str],
) -> float:
    value = raw.get(key, default)
    # bool is a subclass of int; reject it explicitly.
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or not minimum <= value <= maximum
    ):
        warnings.append(
            f"'{key}' must be a number from {minimum:g} to {maximum:g}, "
            f"got {value!r}; using default."
        )
        return default
    return float(value)
