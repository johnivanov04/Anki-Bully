"""Intervention messages: personalities, the built-in library and selection.

Writing rules for built-in messages (checked by tests where possible):

- **Contextually accurate.** Inactivity means only "no review activity in
  Anki for a while": the user may be thinking, so messages don't claim they
  left, picked up a phone or stared at the screen. Focus loss means only
  "Anki stopped being the active application": messages never name or guess
  what the user switched to.
- **Phase-neutral.** A message may be shown during the question or the
  answer side, so it doesn't say "flip the card" or "show the answer".
- **No repetition claims on a first incident.** Lines that mention a count
  ("That's 3 this session") come only from the escalation pool, which is
  used only from the second incident of a session. Lines that say "still"
  come only from the reminder pool, used only for persistent reminders while
  the same distraction is still going.
- **Ruthless is opt-in** and contains profanity and humorous insults about
  procrastination. It never contains slurs, insults about intelligence,
  disability or identity, threats, or anything about self-harm.

Selection uses one shuffle bag per pool, so every message in a pool is shown
once before any repeats, and the same message never appears twice in a row.
Randomness is injected for deterministic tests.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import NamedTuple

from .distraction import DistractionKind


class Personality(StrEnum):
    FRIENDLY = "friendly"
    """Encouraging reminders."""
    STRICT = "strict"
    """Direct, firm accountability."""
    RUTHLESS = "ruthless"
    """Humorous insults, profanity, aggressive reminders. Opt-in only."""
    CUSTOM = "custom"
    """Only the user's own messages (built-in Friendly ones where none apply)."""


MAX_ESCALATION_LEVEL = 3
"""Level 1 is the first incident in a session; 3 covers the third and later."""

MAX_CUSTOM_MESSAGE_LENGTH = 200
MAX_CUSTOM_MESSAGES_PER_KEY = 50

BUILT_IN_PERSONALITIES = (Personality.FRIENDLY, Personality.STRICT, Personality.RUTHLESS)

MESSAGES: Mapping[Personality, Mapping[DistractionKind, tuple[str, ...]]] = {
    Personality.FRIENDLY: {
        DistractionKind.INACTIVITY: (
            "Still with me? Your next card is ready when you are.",
            "No reviews for a little while. Take a breath and keep going.",
            "Stuck on this one? It's okay to give your best guess and move on.",
            "Gentle nudge: your reviews are waiting.",
            "A quiet moment is fine. Let's pick the pace back up.",
            "You're doing well. One more card?",
            "Let's get back to it. Small steps add up.",
            "Things have gone quiet. Ready for the next one?",
            "Need a real break? There's one in the Tools menu. Otherwise, onward!",
            "Your future self will thank you for the next card.",
            "No pressure, just a reminder that your cards are here.",
            "Let's keep the momentum going. You've got this.",
            "Lost in thought? Trust your memory and keep going.",
            "A little progress beats perfect progress. Next card?",
            "Friendly reminder: every review counts.",
            "It's been a little while since your last review. Ready to continue?",
        ),
        DistractionKind.FOCUS_LOSS: (
            "Looks like you switched away from Anki. Your cards are waiting.",
            "Anki isn't the app in front anymore. Come on back when you can.",
            "Quick detour? Your review session is right where you left it.",
            "You stepped away from Anki. No worries, just come back soon.",
            "Anki slipped into the background. Your review is still open.",
            "Psst, your review session is still open in Anki.",
            "Other things can wait a moment. Your cards are ready.",
            "Gentle reminder: you left Anki in the middle of a review.",
            "You switched apps. When you're done, your next card is right there.",
            "Hope that detour was important! Your deck is still here.",
            "Anki's still open and your reviews are waiting for you.",
            "A short trip away is fine. Let's not make it a long one.",
            "Come back to Anki when you can. Your session is still running.",
            "Your review session misses you. Come back soon.",
            "Switching tasks? Your cards will be here when you return.",
            "Focus check: your review is still open in Anki.",
        ),
    },
    Personality.STRICT: {
        DistractionKind.INACTIVITY: (
            "No review activity. Make a decision on this card.",
            "You've stalled. Next card, now.",
            "Time is passing and no reviews are happening. Get moving.",
            "This is a review session, not a waiting room.",
            "Decide and move on. Dwelling won't help.",
            "Your reviews won't do themselves. Continue.",
            "Stop stalling. Make the call.",
            "Focus. The next review is overdue.",
            "Idle time isn't study time. Back to work.",
            "You set out to review. So review.",
            "Reveal, grade, repeat. Keep the rhythm.",
            "Discipline beats motivation. Next card.",
            "The clock is running. Your reviews aren't.",
            "Momentum lost. Get it back now.",
            "No more drifting. Finish what you started.",
            "Commit to an answer. Hesitation is costing you time.",
        ),
        DistractionKind.FOCUS_LOSS: (
            "You left Anki mid-review. Return to your cards.",
            "Anki is no longer in front. Get back to your review.",
            "Whatever you switched to can wait. Your session can't.",
            "Back to Anki. Your session is still running.",
            "Switching away doesn't finish your reviews.",
            "You started this session. Come back and finish it.",
            "End the detour. Return to Anki.",
            "Your review is open and unattended. Fix that.",
            "Focus means one app. Make it Anki.",
            "That's not Anki. Back to your cards.",
            "Review first, everything else later.",
            "You're out of Anki. Get back in.",
            "Leaving the review won't make the cards go away.",
            "Return to Anki and finish the session.",
            "Discipline check: you switched away from your reviews.",
            "Your deck is waiting in Anki. Don't keep it waiting.",
        ),
    },
    Personality.RUTHLESS: {
        DistractionKind.INACTIVITY: (
            "Hello? Did you fall asleep on the damn spacebar?",
            "Your flashcards are aging faster than you are. Move it.",
            "Wow. Truly elite levels of doing absolutely nothing.",
            "Answer the card, you magnificent procrastinator.",
            "Is this a review session or a meditation retreat? Pick, damn it.",
            "Holy shit, it's one card. Make a decision.",
            "Your memory won't improve by osmosis. Get back to work.",
            "Congratulations, zero reviews in a while. Proud of yourself?",
            "Move your ass. The cards aren't going to grade themselves.",
            "I've seen glaciers with more momentum. Next card.",
            "Stop dicking around and review.",
            "What the hell are you waiting for? A formal invitation?",
            "Procrastination champion of the year, everybody.",
            "Your attention span called. It wants a refund.",
            "Less thinking about studying, more actual fucking studying.",
            "Cool, cool. Are we reviewing today or just vibing?",
        ),
        DistractionKind.FOCUS_LOSS: (
            "Oh, you left Anki? Bold move, slacker.",
            "Whatever you just switched to, it won't pass your exam for you.",
            "Get your ass back to Anki.",
            "Wow, abandoned your cards already? That was quick.",
            "Back to Anki. The other thing isn't that interesting.",
            "Did Anki do something to offend you? Get back here.",
            "Hey, deserter. Your review session is still open.",
            "Nope. Back to the cards, you absolute gremlin.",
            "Your cards are sitting there alone. Get back to them, damn it.",
            "Leaving mid-review? Classic slacker behavior.",
            "Whatever's more important than your reviews, it probably isn't. Come back.",
            "You switched away from Anki. Shocking. Nobody saw that coming.",
            "Back to Anki. Now. I don't care how fascinating the other thing is.",
            "Holy hell, you couldn't stay in Anki for one session?",
            "Stop screwing around and get back to your reviews.",
            "Anki's still open, genius. Get your butt back here.",
        ),
    },
}

GENERIC_MESSAGES: Mapping[Personality, tuple[str, ...]] = {
    # For distraction kinds without their own messages (e.g. future companion apps).
    Personality.FRIENDLY: (
        "Gentle reminder: your review session is still open.",
        "Let's get back to your cards.",
        "Your next card is ready when you are.",
        "A little focus goes a long way. Back to it?",
        "Your reviews are waiting for you.",
    ),
    Personality.STRICT: (
        "Distraction detected. Return to your review.",
        "Refocus. Your session is still running.",
        "Back to your cards.",
        "Review now, everything else later.",
        "Stay on task. Continue the session.",
    ),
    Personality.RUTHLESS: (
        "Distraction detected, slacker. Back to work.",
        "Get your ass back to your cards.",
        "Caught you. Back to reviewing, damn it.",
        "Stop screwing around and review.",
        "Your cards are waiting. Move it.",
    ),
}

ESCALATION_LINES: Mapping[Personality, Mapping[int, tuple[str, ...]]] = {
    # ``{count}`` is the number of distraction incidents so far this session (>= 2).
    Personality.FRIENDLY: {
        2: (
            "That's {count} distractions this session. You can do this.",
            "Distraction number {count} this session, but the next stretch can be your best.",
            "That makes {count} this session. Let's tighten things up together.",
        ),
        3: (
            "{count} distractions this session. Would a real break help? It's in the Tools menu.",
            "That's {count} this session. Let's aim for a longer focused stretch.",
            "We're at {count} distractions this session. Deep breath, one card at a time.",
        ),
    },
    Personality.STRICT: {
        2: (
            "That's {count} distractions this session.",
            "Distraction {count} this session. Tighten up.",
            "{count} this session. That's a pattern forming.",
        ),
        3: (
            "{count} distractions this session. This is not acceptable.",
            "That's {count} now. Commit to the session or take a proper break.",
            "{count} distractions. Stop drifting.",
        ),
    },
    Personality.RUTHLESS: {
        2: (
            "That's {count} this session. Are you collecting them?",
            "Distraction number {count}. Impressive, in the worst way.",
            "{count} distractions already. Are you even trying?",
        ),
        3: (
            "{count} distractions this session. Is this a personal record?",
            "That's {count}. At this point the distractions are studying you.",
            "{count} times this session. Unbelievable. Sit your ass down and review.",
        ),
    },
}


REMINDER_MESSAGES: Mapping[Personality, Mapping[DistractionKind, tuple[str, ...]]] = {
    # Persistent reminders: the same distraction is still going.
    Personality.FRIENDLY: {
        DistractionKind.INACTIVITY: (
            "Still there? Your next card is waiting.",
            "Still no reviews. Whenever you're ready, one card at a time.",
            "Just checking in: your review is still waiting.",
            "Still mulling it over? A best guess is fine.",
            "Another gentle nudge: let's keep going.",
            "Your cards are still waiting for you.",
        ),
        DistractionKind.FOCUS_LOSS: (
            "You're still away from Anki. Your cards miss you.",
            "Still in another app? Come back when you can.",
            "Just a reminder: your review is still open in Anki.",
            "Still away? Let's get back to the deck soon.",
            "Anki's still waiting for you to come back.",
            "Gentle reminder: you haven't come back to Anki yet.",
        ),
    },
    Personality.STRICT: {
        DistractionKind.INACTIVITY: (
            "Still no reviews. Continue now.",
            "Reminder: you're still stalled.",
            "Still waiting on you. Make a decision.",
            "No progress since the last warning. Move on.",
            "You're still idle. Get back to work.",
            "Still stuck. Commit to an answer.",
        ),
        DistractionKind.FOCUS_LOSS: (
            "You're still out of Anki. Return now.",
            "Still away from your review. Come back.",
            "Reminder: your session is still open and unattended.",
            "Still not back in Anki. That's enough.",
            "You haven't returned yet. Back to your cards.",
            "Still away. Your reviews aren't finishing themselves.",
        ),
    },
    Personality.RUTHLESS: {
        DistractionKind.INACTIVITY: (
            "Still nothing? Unbelievable.",
            "Hello again. Still doing absolutely nothing, I see.",
            "Still idle. Move your ass.",
            "Still no reviews. Waiting for the cards to answer themselves?",
            "Wow, still stalling. Truly committed to procrastination.",
            "Still nothing. What the hell is the holdup?",
        ),
        DistractionKind.FOCUS_LOSS: (
            "Still gone? Get your ass back to Anki.",
            "You're still away. Shocking.",
            "Still not back? Your cards are getting lonely, damn it.",
            "Still out there? Anki's waiting, slacker.",
            "Still away from Anki. Seriously, come back.",
            "Still gone. The other thing can wait, you gremlin.",
        ),
    },
}

GENERIC_REMINDERS: Mapping[Personality, tuple[str, ...]] = {
    Personality.FRIENDLY: (
        "Still distracted? Your review is waiting.",
        "Just a reminder: your session is still open.",
        "Still there? Let's get back to it.",
    ),
    Personality.STRICT: (
        "Still distracted. Return to your review.",
        "Reminder: your session is still waiting.",
        "Still off task. Back to your cards.",
    ),
    Personality.RUTHLESS: (
        "Still distracted, slacker. Back to work.",
        "Still at it? Get your ass back to the cards.",
        "Still not reviewing. Unreal.",
    ),
}


@dataclass(frozen=True, repr=False)
class CustomMessages:
    """User-provided messages, validated by :mod:`.config`.

    In ``config.json`` they live under ``custom_messages`` with the keys
    ``inactivity``, ``focus_loss`` and ``any`` (``any_kind`` here).
    """

    inactivity: tuple[str, ...] = ()
    focus_loss: tuple[str, ...] = ()
    any_kind: tuple[str, ...] = ()
    """Used for every kind of distraction."""

    def for_kind(self, kind: DistractionKind) -> tuple[str, ...]:
        specific = {
            DistractionKind.INACTIVITY: self.inactivity,
            DistractionKind.FOCUS_LOSS: self.focus_loss,
        }.get(kind, ())
        return specific + self.any_kind

    @property
    def total(self) -> int:
        return len(self.inactivity) + len(self.focus_loss) + len(self.any_kind)

    def __repr__(self) -> str:
        # Never expose the user's text, e.g. if a config object ends up in a log.
        return (
            f"CustomMessages(inactivity={len(self.inactivity)}, "
            f"focus_loss={len(self.focus_loss)}, any={len(self.any_kind)})"
        )


CUSTOM_MESSAGE_KEYS: Mapping[str, str] = {
    "inactivity": "inactivity",
    "focus_loss": "focus_loss",
    "any": "any_kind",
}
"""``config.json`` key -> :class:`CustomMessages` field."""


class ShuffleBag[T]:
    """Draws every item once, in random order, before reshuffling.

    The first draw after a reshuffle is never the item drawn just before it,
    so the same item can't appear twice in a row (unless there is only one).
    """

    def __init__(self, items: Sequence[T], rng: random.Random) -> None:
        if not items:
            raise ValueError("a shuffle bag needs at least one item")
        self._items = tuple(items)
        self._rng = rng
        self._bag: list[T] = []
        self._last: T | None = None

    def __len__(self) -> int:
        return len(self._items)

    def draw(self) -> T:
        if not self._bag:
            self._bag = list(self._items)
            self._rng.shuffle(self._bag)
            # Items are drawn from the end; don't start a new round with the last one.
            if len(self._bag) > 1 and self._bag[-1] == self._last:
                self._bag[0], self._bag[-1] = self._bag[-1], self._bag[0]
        item = self._bag.pop()
        self._last = item
        return item


class _Line(NamedTuple):
    text: str
    custom: bool


class SpokenPart(NamedTuple):
    """One piece of a composed message, as the voice channel sees it."""

    text: str
    tone: Personality | None
    """The built-in personality whose line this is; ``None`` for the user's own text,
    which is never pre-recorded (see :mod:`.voice`)."""


@dataclass(frozen=True)
class ComposedMessage:
    text: str
    custom: bool
    """The main message is one of the user's own (never log ``text`` then)."""
    parts: tuple[SpokenPart, ...] = ()
    """``text`` split into the main message and any escalation line, in order."""


class MessagePicker:
    """Chooses a message for a distraction, without immediate repeats."""

    def __init__(
        self,
        personality: Personality = Personality.FRIENDLY,
        custom: CustomMessages | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._personality = personality
        self._custom = custom or CustomMessages()
        self._rng = rng or random.Random()
        self._bags: dict[Hashable, ShuffleBag[_Line]] = {}

    @property
    def personality(self) -> Personality:
        return self._personality

    def compose(
        self, kind: DistractionKind, *, escalation_level: int = 1, count: int = 1
    ) -> ComposedMessage:
        """A message for a new distraction incident.

        ``escalation_level`` >= 2 appends a line mentioning ``count``, the
        number of distraction incidents so far in the session.
        """
        base = self._draw(("base", kind), lambda: self._pool(kind))
        tone = self._builtin_personality()
        text = base.text
        parts = [SpokenPart(base.text, None if base.custom else tone)]
        level = min(escalation_level, MAX_ESCALATION_LEVEL)
        if level >= 2:
            line = self._draw(
                ("escalation", level),
                lambda: [_Line(t, False) for t in ESCALATION_LINES[tone][level]],
            )
            escalation = line.text.format(count=count)
            text = f"{text} {escalation}"
            parts.append(SpokenPart(escalation, tone))
        return ComposedMessage(text, base.custom, tuple(parts))

    def compose_reminder(self, kind: DistractionKind) -> ComposedMessage:
        """A message for a distraction that is still going after an intervention.

        The Custom personality reuses the user's own messages for the kind;
        built-in personalities use their reminder lines.
        """
        line = self._draw(("reminder", kind), lambda: self._reminder_pool(kind))
        tone = None if line.custom else self._builtin_personality()
        return ComposedMessage(line.text, line.custom, (SpokenPart(line.text, tone),))

    def _reminder_pool(self, kind: DistractionKind) -> list[_Line]:
        if self._personality is Personality.CUSTOM:
            custom = self._custom.for_kind(kind)
            if custom:
                return _unique([_Line(text, True) for text in custom])
        tone = self._builtin_personality()
        lines = REMINDER_MESSAGES[tone].get(kind) or GENERIC_REMINDERS[tone]
        return [_Line(text, False) for text in lines]

    def _builtin_personality(self) -> Personality:
        if self._personality is Personality.CUSTOM:
            return Personality.FRIENDLY
        return self._personality

    def _pool(self, kind: DistractionKind) -> list[_Line]:
        custom = [_Line(text, True) for text in self._custom.for_kind(kind)]
        if self._personality is Personality.CUSTOM and custom:
            return _unique(custom)
        tone = self._builtin_personality()
        builtin = MESSAGES[tone].get(kind) or GENERIC_MESSAGES[tone]
        return _unique([_Line(text, False) for text in builtin] + custom)

    def _draw(self, key: Hashable, pool: Callable[[], list[_Line]]) -> _Line:
        bag = self._bags.get(key)
        if bag is None:
            bag = self._bags[key] = ShuffleBag(pool(), self._rng)
        return bag.draw()


def _unique(lines: list[_Line]) -> list[_Line]:
    seen: set[str] = set()
    unique: list[_Line] = []
    for line in lines:
        if line.text not in seen:
            seen.add(line.text)
            unique.append(line)
    return unique
