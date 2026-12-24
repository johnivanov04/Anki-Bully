"""Typed add-on configuration.

Anki hands add-ons their configuration as an untyped ``dict`` (``config.json``
defaults merged with the user's edits). This module turns that dict into an
immutable, validated :class:`AddonConfig`. Invalid values never raise: they
fall back to the default and are reported as warnings, so a hand-edited config
can't break Anki's startup.

Warnings may quote invalid setting values, except custom messages: their
text is never included in a warning (or anywhere else in the log).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Any

from .interventions import (
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_REMINDER_INTERVAL_SECONDS,
    MIN_REMINDER_INTERVAL_SECONDS,
    InterventionSettings,
)
from .messages import (
    CUSTOM_MESSAGE_KEYS,
    MAX_CUSTOM_MESSAGE_LENGTH,
    MAX_CUSTOM_MESSAGES_PER_KEY,
    CustomMessages,
    Personality,
)
from .voice import VoiceType

MIN_INACTIVITY_THRESHOLD_SECONDS = 5.0
MAX_INACTIVITY_THRESHOLD_SECONDS = 3600.0
MIN_FOCUS_GRACE_SECONDS = 1.0
MAX_FOCUS_GRACE_SECONDS = 300.0
MIN_COOLDOWN_SECONDS = 0.0
MAX_COOLDOWN_SECONDS = 3600.0
MAX_REMINDER_INTERVAL_SECONDS = 3600.0
DEFAULT_COMPANION_PORT = 47800
COMPANION_PORT_RANGE = (1024, 65535)
"""Unprivileged ports only. A whole number; the paired phone remembers it."""


@dataclass(frozen=True)
class AddonConfig:
    """Validated add-on configuration. Defaults must match ``config.json``."""

    enabled: bool = True
    inactivity_threshold_seconds: float = 60.0
    """Fixed threshold; also used while adaptive detection lacks enough history."""
    adaptive_inactivity: bool = True
    focus_loss_detection: bool = True
    focus_loss_grace_seconds: float = 5.0
    # Phase 3: interventions.
    interventions_enabled: bool = True
    personality: Personality = Personality.FRIENDLY
    intervention_cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS
    escalation: bool = False
    # Phase 3.1: reminders while a distraction continues.
    persistent_reminders: bool = False
    reminder_interval_seconds: float = DEFAULT_REMINDER_INTERVAL_SECONDS
    visual_notifications: bool = True
    system_notifications: bool = False
    """Experimental: OS notifications while Anki is in the background."""
    voice_interventions: bool = False
    voice_volume: float = 0.8
    voice_type: VoiceType = VoiceType.SYSTEM
    """Phase 5.2B: ``natural`` plays bundled recordings where installed (system voice otherwise)."""
    custom_messages: CustomMessages = field(default_factory=CustomMessages)
    # Phase 5: local data, both opt-in and independent of each other.
    analytics_enabled: bool = False
    """Save per-session focus analytics for this profile on this computer."""
    persist_adaptive_history: bool = False
    """Keep learned timings across Anki restarts (otherwise they stay in memory)."""
    # Phase 6C: optional phone companion (experimental), off by default.
    mobile_companion: bool = False
    """Accept a paired phone's reports on the local network, only while reviewing or
    pairing. Off: no listener, no socket, nothing on the network."""
    mobile_companion_port: int = DEFAULT_COMPANION_PORT

    def intervention_settings(self) -> InterventionSettings:
        return InterventionSettings(
            enabled=self.interventions_enabled,
            cooldown_seconds=self.intervention_cooldown_seconds,
            escalation=self.escalation,
            persistent_reminders=self.persistent_reminders,
            reminder_interval_seconds=self.reminder_interval_seconds,
            visual=self.visual_notifications,
            system_notifications=self.system_notifications,
            voice=self.voice_interventions,
        )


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
        inactivity_threshold_seconds=_parse_number(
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
        focus_loss_grace_seconds=_parse_number(
            raw,
            "focus_loss_grace_seconds",
            defaults.focus_loss_grace_seconds,
            MIN_FOCUS_GRACE_SECONDS,
            MAX_FOCUS_GRACE_SECONDS,
            warnings,
        ),
        interventions_enabled=_parse_bool(
            raw, "interventions_enabled", defaults.interventions_enabled, warnings
        ),
        personality=_parse_personality(raw, defaults.personality, warnings),
        intervention_cooldown_seconds=_parse_number(
            raw,
            "intervention_cooldown_seconds",
            defaults.intervention_cooldown_seconds,
            MIN_COOLDOWN_SECONDS,
            MAX_COOLDOWN_SECONDS,
            warnings,
        ),
        escalation=_parse_bool(raw, "escalation", defaults.escalation, warnings),
        persistent_reminders=_parse_bool(
            raw, "persistent_reminders", defaults.persistent_reminders, warnings
        ),
        reminder_interval_seconds=_parse_number(
            raw,
            "reminder_interval_seconds",
            defaults.reminder_interval_seconds,
            MIN_REMINDER_INTERVAL_SECONDS,
            MAX_REMINDER_INTERVAL_SECONDS,
            warnings,
        ),
        visual_notifications=_parse_bool(
            raw, "visual_notifications", defaults.visual_notifications, warnings
        ),
        system_notifications=_parse_bool(
            raw, "system_notifications", defaults.system_notifications, warnings
        ),
        voice_interventions=_parse_bool(
            raw, "voice_interventions", defaults.voice_interventions, warnings
        ),
        voice_volume=_parse_number(raw, "voice_volume", defaults.voice_volume, 0.0, 1.0, warnings),
        voice_type=_parse_voice_type(raw, defaults.voice_type, warnings),
        custom_messages=_parse_custom_messages(raw, warnings),
        analytics_enabled=_parse_bool(
            raw, "analytics_enabled", defaults.analytics_enabled, warnings
        ),
        persist_adaptive_history=_parse_bool(
            raw, "persist_adaptive_history", defaults.persist_adaptive_history, warnings
        ),
        mobile_companion=_parse_bool(raw, "mobile_companion", defaults.mobile_companion, warnings),
        mobile_companion_port=_parse_port(raw, defaults.mobile_companion_port, warnings),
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


def _parse_number(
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


def _parse_port(raw: Mapping[str, Any], default: int, warnings: list[str]) -> int:
    value = raw.get("mobile_companion_port", default)
    low, high = COMPANION_PORT_RANGE
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        warnings.append(
            f"'mobile_companion_port' must be a whole number from {low} to {high}, "
            f"got {_short_repr(value)}; using default."
        )
        return default
    return value


def _parse_personality(
    raw: Mapping[str, Any], default: Personality, warnings: list[str]
) -> Personality:
    value = raw.get("personality", default)
    if isinstance(value, str):
        try:
            return Personality(value.strip().lower())
        except ValueError:
            pass
    choices = ", ".join(repr(p.value) for p in Personality)
    warnings.append(
        f"'personality' must be one of {choices}, got {_short_repr(value)}; using default."
    )
    return default


def _parse_voice_type(raw: Mapping[str, Any], default: VoiceType, warnings: list[str]) -> VoiceType:
    value = raw.get("voice_type", default)
    if isinstance(value, str):
        try:
            return VoiceType(value.strip().lower())
        except ValueError:
            pass
    choices = ", ".join(repr(v.value) for v in VoiceType)
    warnings.append(
        f"'voice_type' must be one of {choices}, got {_short_repr(value)}; using default."
    )
    return default


def _parse_custom_messages(raw: Mapping[str, Any], warnings: list[str]) -> CustomMessages:
    """Validate ``custom_messages``. Warnings never contain message text."""
    value = raw.get("custom_messages")
    if value is None:
        return CustomMessages()
    if not isinstance(value, Mapping):
        warnings.append(
            "'custom_messages' must be an object with 'inactivity', 'focus_loss', "
            "'any' and 'phone' lists; ignoring custom messages."
        )
        return CustomMessages()
    unknown = sorted(str(key) for key in value if key not in CUSTOM_MESSAGE_KEYS)
    if unknown:
        warnings.append(
            f"Ignoring {len(unknown)} unknown 'custom_messages' key(s) "
            f"({', '.join(_short_repr(k) for k in unknown)}); expected "
            f"{', '.join(repr(k) for k in CUSTOM_MESSAGE_KEYS)}."
        )
    parsed: dict[str, tuple[str, ...]] = {}
    for key, field_name in CUSTOM_MESSAGE_KEYS.items():
        messages = value.get(key, [])
        if not isinstance(messages, list):
            warnings.append(f"'custom_messages.{key}' must be a list of strings; ignoring it.")
            continue
        kept: list[str] = []
        dropped = 0
        for message in messages:
            if isinstance(message, str) and custom_message_problem(message) is None:
                kept.append(message.strip())
            else:
                dropped += 1
        if dropped:
            warnings.append(
                f"Ignoring {dropped} 'custom_messages.{key}' entr{'y' if dropped == 1 else 'ies'}: "
                f"each must be non-empty text of at most {MAX_CUSTOM_MESSAGE_LENGTH} characters."
            )
        if len(kept) > MAX_CUSTOM_MESSAGES_PER_KEY:
            warnings.append(
                f"'custom_messages.{key}' has {len(kept)} messages; "
                f"using the first {MAX_CUSTOM_MESSAGES_PER_KEY}."
            )
            kept = kept[:MAX_CUSTOM_MESSAGES_PER_KEY]
        parsed[field_name] = tuple(kept)
    return CustomMessages(**parsed)


def _short_repr(value: object, limit: int = 40) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


# -- Shared with the settings dialog (Phase 4) ---------------------------------------------

NUMBER_RANGES: Mapping[str, tuple[float, float]] = {
    "inactivity_threshold_seconds": (
        MIN_INACTIVITY_THRESHOLD_SECONDS,
        MAX_INACTIVITY_THRESHOLD_SECONDS,
    ),
    "focus_loss_grace_seconds": (MIN_FOCUS_GRACE_SECONDS, MAX_FOCUS_GRACE_SECONDS),
    "intervention_cooldown_seconds": (MIN_COOLDOWN_SECONDS, MAX_COOLDOWN_SECONDS),
    "reminder_interval_seconds": (MIN_REMINDER_INTERVAL_SECONDS, MAX_REMINDER_INTERVAL_SECONDS),
    "voice_volume": (0.0, 1.0),
}
"""Accepted range of every numeric setting: the parser enforces these, and the
settings dialog uses the same ones, so there are no UI-only limits."""

KNOWN_KEYS = frozenset(f.name for f in fields(AddonConfig))

TRACKING_FIELDS = frozenset(
    {
        "enabled",
        "inactivity_threshold_seconds",
        "adaptive_inactivity",
        "focus_loss_detection",
        "focus_loss_grace_seconds",
    }
)
"""Settings the session tracker is built from. Changing any of them restarts
tracking; every other setting can be applied to a running session. The
Phase 5 data settings aren't among them: turning analytics or saved timings
on or off never restarts a review session. Nor are the phone companion's:
its listener starts and stops without touching the tracker (``addon.py``)."""


def requires_tracking_restart(old: AddonConfig, new: AddonConfig) -> bool:
    return any(getattr(old, name) != getattr(new, name) for name in TRACKING_FIELDS)


def config_to_raw(config: AddonConfig) -> dict[str, Any]:
    """Serialize to the JSON shape Anki stores (the inverse of :func:`parse_config`).

    Key order matches ``config.json``. Whole-number floats are written as
    integers, as in ``config.json``, so the JSON editor shows ``60``, not ``60.0``.
    """
    raw: dict[str, Any] = {}
    for f in fields(AddonConfig):
        value = getattr(config, f.name)
        if isinstance(value, CustomMessages):
            value = {key: list(getattr(value, name)) for key, name in CUSTOM_MESSAGE_KEYS.items()}
        elif isinstance(value, Personality | VoiceType):
            value = value.value
        elif isinstance(value, float) and value.is_integer():
            value = int(value)
        raw[f.name] = value
    return raw


def custom_message_problem(text: str) -> str | None:
    """Why a custom message would be rejected, or ``None`` if it's fine.

    The message text itself is never part of the result.
    """
    stripped = text.strip()
    if not stripped:
        return "is empty"
    if len(stripped) > MAX_CUSTOM_MESSAGE_LENGTH:
        return f"is longer than {MAX_CUSTOM_MESSAGE_LENGTH} characters ({len(stripped)})"
    return None
