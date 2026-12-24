"""The model behind the settings dialog (pure Python).

:class:`SettingsSession` holds an editable draft of the configuration, made
from the same raw dict Anki stores (``config.json`` defaults merged with the
user's ``meta.json``). It validates with the same rules as
:func:`~.config.parse_config`, serializes with :func:`~.config.config_to_raw`,
keeps unknown keys from newer versions, and detects when the stored config
changed underneath it. The dialog only binds widgets to it.

:class:`MessagePreview` shows messages from the real library through the
real :class:`~.messages.MessagePicker`, with its own randomness, so previews
never touch the intervention engine.

Personality descriptions and the privacy summary live here too, as plain
data, so tests can check them against the implementation.
"""

from __future__ import annotations

import copy
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .config import (
    COMPANION_PORT_RANGE,
    KNOWN_KEYS,
    NUMBER_RANGES,
    AddonConfig,
    config_to_raw,
    custom_message_problem,
    parse_config,
)
from .distraction import DistractionKind
from .messages import (
    CUSTOM_MESSAGE_KEYS,
    MAX_CUSTOM_MESSAGES_PER_KEY,
    ComposedMessage,
    CustomMessages,
    MessagePicker,
    Personality,
)
from .voice import NaturalVoiceStatus, VoiceType

NATURAL_VOICE_DETAILS = (
    "The natural voice is AI-generated: recordings of the built-in messages, made in advance "
    "with Chatterbox Turbo, a text-to-speech model by Resemble AI, and played locally from "
    "the add-on's folder. Nothing is generated or downloaded while you study. Your own "
    "messages, lines without a recording and escalation counts above 9 use the system voice."
)
PRIVATE_VOICE_NOTE = (
    " The installed recordings are private development recordings: they aren't part of any release."
)


def voice_note(voice_type: VoiceType, status: NaturalVoiceStatus) -> str:
    """One line under the voice choice: what will be heard, and any fallback."""
    if voice_type is VoiceType.SYSTEM:
        return "Your computer's built-in voice reads every message."
    if not status.available:
        return f"Natural voice unavailable: {status.reason}. The system voice is used instead."
    if status.recorded >= status.total:
        return "AI-generated voice. Your own messages use the system voice."
    return (
        f"AI-generated voice; {status.recorded} of {status.total} messages are recorded. "
        "The rest, and your own messages, use the system voice."
    )


def voice_details(status: NaturalVoiceStatus) -> str:
    """Tooltip for the voice choice."""
    private = status.available and status.status == "private-prototype"
    return NATURAL_VOICE_DETAILS + (PRIVATE_VOICE_NOTE if private else "")


CUSTOM_CATEGORY_LABELS: Mapping[str, str] = {
    "any": "Any distraction",
    "inactivity": "Inactivity",
    "focus_loss": "Switching away (focus loss)",
    "phone": "Phone companion",
}
"""``custom_messages`` keys in display order, with their labels."""


@dataclass(frozen=True)
class PersonalityInfo:
    title: str
    summary: str
    warning: str | None = None
    tag: str | None = None
    """Short qualifier shown next to the title, e.g. "(profanity)"."""


PERSONALITY_INFO: Mapping[Personality, PersonalityInfo] = {
    Personality.FRIENDLY: PersonalityInfo(
        "Friendly", "Encouraging, gentle reminders. The default."
    ),
    Personality.STRICT: PersonalityInfo("Strict", "Direct, firm accountability. No insults."),
    Personality.RUTHLESS: PersonalityInfo(
        "Ruthless",
        "Humorous insults and aggressive reminders.",
        "Contains profanity. Only used when you select it here.",
        "(profanity)",
    ),
    Personality.CUSTOM: PersonalityInfo(
        "Custom",
        "Only your own messages (below). Friendly ones fill in where you have none.",
    ),
}

PRIVACY_POINTS: Sequence[tuple[str, str]] = (
    (
        "No camera, microphone or screen",
        "Never accessed, recorded or captured.",
    ),
    (
        "Nothing about other apps",
        "Focus detection only asks whether Anki is the active app. It never learns "
        "which app you switched to, window titles, websites, or what you type.",
    ),
    (
        "No flashcard content",
        "Only review timing is used. Card and note content, deck names and card IDs "
        "are never stored or logged, including in focus analytics.",
    ),
    (
        "No network",
        "No network requests and no cloud services. Speech uses your computer's "
        "built-in voices, or recordings that come with the add-on and play locally; "
        "nothing is generated or downloaded. Only if you turn on the phone companion does "
        "it accept connections: from your own paired phone, on your local network, while "
        "you review or pair. (Anki's own sync is separate.)",
    ),
    (
        "Phone companion (off by default)",
        "A paired phone sends only whether one of the apps you picked is open, or how much "
        "they were used this session (iPhone), and whether it can tell: never app names, "
        "websites or notifications. Nothing about your cards goes to the phone. Pairing "
        "keeps one random key for this profile on this computer; Unpair deletes it.",
    ),
    (
        "In memory by default",
        "Learned timings, the current session, breaks, the cooldown and counts are kept "
        "in memory and cleared when you switch profiles or quit.",
    ),
    (
        "Saved only if you choose",
        "Focus analytics and remembered timings are off until you turn them on (Your "
        "data tab). Then per-session totals and bare timings are kept for this profile in "
        "the add-on's folder on this computer, never synced. Delete them any time.",
    ),
    (
        "What else is saved",
        "These settings (including your custom messages), stored by Anki, and Anki's "
        "add-on log: timings, counts and event types, never message text.",
    ),
    (
        "Notifications",
        "If you turn on OS notifications, your system may keep them in its notification history.",
    ),
)
"""Shown on the Privacy tab; a test checks the add-on's code against them."""


class SettingsError(ValueError):
    """The draft can't be saved; ``problems`` explains why (never with message text)."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = tuple(problems)


class SettingsSession:
    """An editable draft of the add-on configuration."""

    def __init__(self, raw: Mapping[str, Any] | None) -> None:
        self._original = _snapshot(raw)
        result = parse_config(raw)
        self.loaded = result.config
        self.load_warnings = tuple(
            w for w in result.warnings if not w.startswith("Ignoring unknown config key")
        )
        self._draft = result.config
        self._custom = _lists(result.config.custom_messages)

    # -- Plain settings --------------------------------------------------------------------

    @property
    def draft(self) -> AddonConfig:
        """The draft settings (custom messages as last validated; see :meth:`custom`)."""
        return self._draft

    def set(self, **changes: Any) -> None:
        """Change draft settings. Values must be valid (as the parser would accept)."""
        for name, value in changes.items():
            if name not in KNOWN_KEYS or name == "custom_messages":
                raise KeyError(name)
            if name in NUMBER_RANGES:
                low, high = NUMBER_RANGES[name]
                if (
                    isinstance(value, bool)
                    or not isinstance(value, int | float)
                    or not math.isfinite(value)
                    or not low <= value <= high
                ):
                    raise ValueError(f"{name} must be from {low:g} to {high:g}")
                changes[name] = float(value)
            elif name == "mobile_companion_port":
                low, high = COMPANION_PORT_RANGE
                if (
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or not low <= value <= high
                ):
                    raise ValueError(f"{name} must be a whole number from {low} to {high}")
            elif name == "personality":
                changes[name] = Personality(value)
            elif name == "voice_type":
                changes[name] = VoiceType(value)
            elif not isinstance(value, bool):
                raise ValueError(f"{name} must be true or false")
        self._draft = replace(self._draft, **changes)

    def restore_defaults(self) -> None:
        """Reset the draft to the defaults (takes effect only when saved)."""
        self._draft = AddonConfig()
        self._custom = _lists(CustomMessages())

    # -- Custom messages -----------------------------------------------------------------

    def custom(self, key: str) -> list[str]:
        return list(self._custom[_check_key(key)])

    def add_custom(self, key: str, text: str) -> int:
        self._custom[_check_key(key)].append(text)
        return len(self._custom[key]) - 1

    def edit_custom(self, key: str, index: int, text: str) -> None:
        self._custom[_check_key(key)][index] = text

    def remove_custom(self, key: str, index: int) -> None:
        del self._custom[_check_key(key)][index]

    def custom_messages(self) -> CustomMessages:
        """The custom messages as they would be saved (blank entries dropped)."""
        return CustomMessages(
            **{
                CUSTOM_MESSAGE_KEYS[key]: tuple(t.strip() for t in texts if t.strip())
                for key, texts in self._custom.items()
            }
        )

    # -- Validation and saving --------------------------------------------------------------

    def problems(self) -> list[str]:
        """Everything that prevents saving. Blank custom entries are simply dropped."""
        problems = []
        for key, label in CUSTOM_CATEGORY_LABELS.items():
            texts = [t for t in self._custom[key] if t.strip()]
            for number, text in enumerate(texts, start=1):
                problem = custom_message_problem(text)
                if problem is not None:
                    problems.append(f"{label} message {number} {problem}.")
            if len(texts) > MAX_CUSTOM_MESSAGES_PER_KEY:
                problems.append(
                    f"{label} has {len(texts)} messages; the limit is "
                    f"{MAX_CUSTOM_MESSAGES_PER_KEY}."
                )
        return problems

    def build_config(self) -> AddonConfig:
        problems = self.problems()
        if problems:
            raise SettingsError(problems)
        return replace(self._draft, custom_messages=self.custom_messages())

    @property
    def modified(self) -> bool:
        """The draft differs from what was loaded (invalid drafts count as modified)."""
        try:
            return self.build_config() != self.loaded
        except SettingsError:
            return True

    def build_raw(self) -> dict[str, Any]:
        """The dict to store: the draft plus any unknown keys from the loaded config."""
        config = self.build_config()
        raw = {k: copy.deepcopy(v) for k, v in self._original.items() if k not in KNOWN_KEYS}
        raw.update(config_to_raw(config))
        reparsed = parse_config(raw)
        unexpected = [
            w for w in reparsed.warnings if not w.startswith("Ignoring unknown config key")
        ]
        if reparsed.config != config or unexpected:  # pragma: no cover - defensive
            raise SettingsError(["The settings couldn't be converted for saving."])
        return raw

    def changed_externally(self, current_raw: Mapping[str, Any] | None) -> bool:
        """The stored config no longer matches what this session loaded."""
        return _snapshot(current_raw) != self._original


class MessagePreview:
    """Sample messages from the real library, without touching live interventions."""

    def __init__(
        self,
        personality: Personality,
        custom: CustomMessages | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._picker = MessagePicker(personality, custom, rng or random.Random())

    def samples(self, kind: DistractionKind, count: int = 3) -> list[ComposedMessage]:
        """Up to ``count`` different messages; repeated calls continue through the pool."""
        found: list[ComposedMessage] = []
        for _ in range(count * 4):
            message = self._picker.compose(kind)
            if message not in found:
                found.append(message)
            if len(found) == count:
                break
        return found


def _snapshot(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    return copy.deepcopy(dict(raw)) if raw is not None else {}


def _lists(custom: CustomMessages) -> dict[str, list[str]]:
    return {key: list(getattr(custom, CUSTOM_MESSAGE_KEYS[key])) for key in CUSTOM_CATEGORY_LABELS}


def _check_key(key: str) -> str:
    if key not in CUSTOM_CATEGORY_LABELS:
        raise KeyError(key)
    return key
