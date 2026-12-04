"""Personality library, content rules, shuffle bags and message selection."""

from __future__ import annotations

import itertools
import random
import re
from collections import Counter

import pytest

from anki_bully.core.distraction import DistractionKind
from anki_bully.core.messages import (
    BUILT_IN_PERSONALITIES,
    ESCALATION_LINES,
    GENERIC_MESSAGES,
    GENERIC_REMINDERS,
    MESSAGES,
    REMINDER_MESSAGES,
    CustomMessages,
    MessagePicker,
    Personality,
    ShuffleBag,
)

KINDS = tuple(DistractionKind)


def all_lines(personality: Personality) -> list[str]:
    lines = [m for kind in KINDS for m in MESSAGES[personality][kind]]
    lines += GENERIC_MESSAGES[personality]
    lines += [m for tier in ESCALATION_LINES[personality].values() for m in tier]
    return lines


def contains(pattern: str, text: str) -> bool:
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


# -- Library size and shape -------------------------------------------------------------


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
@pytest.mark.parametrize("kind", KINDS)
def test_at_least_15_unique_messages_per_personality_and_kind(
    personality: Personality, kind: DistractionKind
) -> None:
    messages = MESSAGES[personality][kind]
    assert len(messages) >= 15
    assert len(set(messages)) == len(messages)


def test_no_message_is_shared_between_personalities_or_kinds() -> None:
    counts = Counter(m for p in BUILT_IN_PERSONALITIES for k in KINDS for m in MESSAGES[p][k])
    assert [m for m, n in counts.items() if n > 1] == []


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_messages_are_short_single_lines(personality: Personality) -> None:
    for line in all_lines(personality):
        assert line == line.strip()
        assert "\n" not in line
        assert len(line.format(count=99)) <= 100, line


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_escalation_lines_mention_the_count(personality: Personality) -> None:
    tiers = ESCALATION_LINES[personality]
    assert set(tiers) == {2, 3}
    for tier in tiers.values():
        assert len(tier) >= 3
        for line in tier:
            assert "{count}" in line
            assert "7" in line.format(count=7)


# -- Content rules ------------------------------------------------------------------------

PROFANITY = r"\b(damn|hell|shit|ass|fuck\w*|dicking|crap|butt)\b"
# Ableist/intelligence insults, threats and self-harm. Slurs aren't listed here
# (the library is reviewed by hand); these catch the likeliest slips.
FORBIDDEN = (
    r"\b(idiot|moron|retard\w*|stupid|dumb\w*|crazy|insane|psycho|lame|loser|ugly|fat)\b",
    r"\b(kill|die|dead|death|suicide|hurt|harm|bleed|cut yourself|punch|hit you|beat you)\b",
    r"\b(or else|i will find|i'll find|i know where)\b",
)
# Focus loss only tells us Anki isn't the active application.
CLAIMS_ABOUT_OTHER_APPS = (
    r"\b(phone|instagram|tiktok|youtube|reddit|twitter|facebook|netflix|social media"
    r"|browser|game|games|gaming|scroll\w*|text(ing)?|email|chat\w*|video)\b"
)
# Inactivity only tells us there was no review activity.
INACTIVITY_OVERCLAIMS = (
    r"\b(left|switch\w*|away|back from|other app|another app|window|tab|staring|phone)\b"
)
NOT_PHASE_NEUTRAL = r"\b(flip|show the answer|reveal the answer|this question|this answer)\b"
REPEAT_CLAIMS = r"\b(again|another|still distracted|keep getting|every time|times)\b|\{"


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_no_slurs_threats_or_self_harm(personality: Personality) -> None:
    for line in all_lines(personality):
        for pattern in FORBIDDEN:
            assert not contains(pattern, line), line


@pytest.mark.parametrize("personality", [Personality.FRIENDLY, Personality.STRICT])
def test_profanity_only_in_ruthless(personality: Personality) -> None:
    for line in all_lines(personality):
        assert not contains(PROFANITY, line), line


def test_ruthless_actually_contains_profanity() -> None:
    profane = [line for line in all_lines(Personality.RUTHLESS) if contains(PROFANITY, line)]
    assert len(profane) >= 10


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_focus_loss_messages_never_guess_what_the_user_switched_to(
    personality: Personality,
) -> None:
    for line in MESSAGES[personality][DistractionKind.FOCUS_LOSS] + GENERIC_MESSAGES[personality]:
        assert not contains(CLAIMS_ABOUT_OTHER_APPS, line), line


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_inactivity_messages_dont_claim_the_user_left_anki(personality: Personality) -> None:
    for line in MESSAGES[personality][DistractionKind.INACTIVITY]:
        assert not contains(INACTIVITY_OVERCLAIMS, line), line
        assert not contains(CLAIMS_ABOUT_OTHER_APPS, line), line


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_focus_loss_messages_are_about_leaving_anki(personality: Personality) -> None:
    about_leaving = (
        r"\b(anki|switch\w*|left|leav\w*|away|back|return\w*|detour|stepped|open"
        r"|other|else|abandon\w*)\b"
    )
    for line in MESSAGES[personality][DistractionKind.FOCUS_LOSS]:
        assert contains(about_leaving, line), line


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_base_messages_are_phase_neutral_and_make_no_repeat_claims(
    personality: Personality,
) -> None:
    for kind in KINDS:
        for line in MESSAGES[personality][kind]:
            assert not contains(NOT_PHASE_NEUTRAL, line), line
            assert not contains(REPEAT_CLAIMS, line), line
    for line in GENERIC_MESSAGES[personality]:
        assert not contains(REPEAT_CLAIMS, line), line


# -- Shuffle bag ------------------------------------------------------------------------


def test_shuffle_bag_draws_each_item_once_per_round() -> None:
    items = list(range(7))
    bag = ShuffleBag(items, random.Random(1))
    for _ in range(5):
        assert sorted(bag.draw() for _ in items) == items


@pytest.mark.parametrize("seed", range(200))
def test_shuffle_bag_never_repeats_across_rounds(seed: int) -> None:
    bag = ShuffleBag(["a", "b", "c"], random.Random(seed))
    draws = [bag.draw() for _ in range(30)]
    assert all(x != y for x, y in itertools.pairwise(draws))


def test_single_item_bag_repeats_that_item() -> None:
    bag = ShuffleBag(["only"], random.Random(0))
    assert [bag.draw() for _ in range(3)] == ["only"] * 3


def test_empty_bag_is_rejected() -> None:
    with pytest.raises(ValueError, match="at least one"):
        ShuffleBag([], random.Random(0))


def test_shuffle_bag_order_depends_on_injected_randomness() -> None:
    items = list(range(20))
    first = [ShuffleBag(items, random.Random(5)).draw() for _ in range(1)]
    again = [ShuffleBag(items, random.Random(5)).draw() for _ in range(1)]
    assert first == again
    runs = {tuple(_draw_round(items, seed)) for seed in range(5)}
    assert len(runs) > 1


def _draw_round(items: list[int], seed: int) -> list[int]:
    bag = ShuffleBag(items, random.Random(seed))
    return [bag.draw() for _ in items]


# -- Message picker -----------------------------------------------------------------------


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
@pytest.mark.parametrize("kind", KINDS)
def test_picker_uses_the_personality_and_kind_library(
    personality: Personality, kind: DistractionKind
) -> None:
    picker = MessagePicker(personality, rng=random.Random(3))
    library = MESSAGES[personality][kind]
    picked = [picker.compose(kind).text for _ in library]
    assert sorted(picked) == sorted(library), "a full round shows every message once"


def test_picker_is_deterministic_with_seeded_randomness() -> None:
    def picks(seed: int) -> list[str]:
        picker = MessagePicker(Personality.STRICT, rng=random.Random(seed))
        return [picker.compose(DistractionKind.INACTIVITY).text for _ in range(10)]

    assert picks(42) == picks(42)
    assert picks(42) != picks(43)


def test_picker_keeps_separate_bags_per_kind() -> None:
    picker = MessagePicker(Personality.FRIENDLY, rng=random.Random(0))
    inactivity = MESSAGES[Personality.FRIENDLY][DistractionKind.INACTIVITY]
    focus = MESSAGES[Personality.FRIENDLY][DistractionKind.FOCUS_LOSS]
    seen_i, seen_f = [], []
    for _ in range(len(inactivity)):
        seen_i.append(picker.compose(DistractionKind.INACTIVITY).text)
        seen_f.append(picker.compose(DistractionKind.FOCUS_LOSS).text)
    assert sorted(seen_i) == sorted(inactivity)
    assert sorted(seen_f) == sorted(focus)


def test_no_immediate_repeats_over_many_incidents() -> None:
    picker = MessagePicker(Personality.RUTHLESS, rng=random.Random(9))
    texts = [picker.compose(DistractionKind.FOCUS_LOSS).text for _ in range(200)]
    assert all(a != b for a, b in itertools.pairwise(texts))


def test_unknown_future_kind_uses_generic_messages() -> None:
    picker = MessagePicker(Personality.STRICT, rng=random.Random(0))
    phone: DistractionKind = "phone"  # type: ignore[assignment]  # a future kind
    message = picker.compose(phone)
    assert message.text in GENERIC_MESSAGES[Personality.STRICT]


# -- Custom messages ------------------------------------------------------------------------

CUSTOM = CustomMessages(
    inactivity=("Mine: idle.",), focus_loss=("Mine: left.",), any_kind=("Mine: any.",)
)


def test_custom_messages_are_mixed_into_builtin_personalities() -> None:
    picker = MessagePicker(Personality.FRIENDLY, CUSTOM, random.Random(0))
    library = MESSAGES[Personality.FRIENDLY][DistractionKind.INACTIVITY]
    texts = [picker.compose(DistractionKind.INACTIVITY) for _ in range(len(library) + 2)]
    custom = {m.text for m in texts if m.custom}
    assert custom == {"Mine: idle.", "Mine: any."}
    assert "Mine: left." not in {m.text for m in texts}, "kind-specific messages stay put"


def test_custom_personality_uses_only_custom_messages() -> None:
    picker = MessagePicker(Personality.CUSTOM, CUSTOM, random.Random(0))
    texts = {picker.compose(DistractionKind.FOCUS_LOSS).text for _ in range(10)}
    assert texts == {"Mine: left.", "Mine: any."}


def test_custom_personality_falls_back_to_friendly_where_no_custom_message_applies() -> None:
    picker = MessagePicker(
        Personality.CUSTOM, CustomMessages(inactivity=("Mine.",)), random.Random(0)
    )
    focus = picker.compose(DistractionKind.FOCUS_LOSS)
    assert not focus.custom
    assert focus.text in MESSAGES[Personality.FRIENDLY][DistractionKind.FOCUS_LOSS]
    assert picker.compose(DistractionKind.INACTIVITY) == picker.compose(
        DistractionKind.INACTIVITY
    )  # single custom message repeats


def test_custom_personality_without_any_custom_messages_is_friendly() -> None:
    picker = MessagePicker(Personality.CUSTOM, None, random.Random(0))
    message = picker.compose(DistractionKind.INACTIVITY)
    assert message.text in MESSAGES[Personality.FRIENDLY][DistractionKind.INACTIVITY]


def test_custom_text_is_used_verbatim_not_formatted() -> None:
    picker = MessagePicker(
        Personality.CUSTOM, CustomMessages(any_kind=("Braces {count} {0} stay.",)), random.Random(0)
    )
    assert picker.compose(DistractionKind.INACTIVITY, escalation_level=1).text == (
        "Braces {count} {0} stay."
    )


def test_duplicate_custom_messages_are_drawn_once_per_round() -> None:
    builtin = MESSAGES[Personality.STRICT][DistractionKind.INACTIVITY][0]
    picker = MessagePicker(
        Personality.STRICT,
        CustomMessages(inactivity=(builtin, "Extra."), any_kind=("Extra.",)),
        random.Random(0),
    )
    pool_size = len(MESSAGES[Personality.STRICT][DistractionKind.INACTIVITY]) + 1
    texts = [picker.compose(DistractionKind.INACTIVITY).text for _ in range(pool_size)]
    assert len(set(texts)) == pool_size


# -- Escalation lines -----------------------------------------------------------------------


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_level_one_has_no_escalation_line(personality: Personality) -> None:
    picker = MessagePicker(personality, rng=random.Random(0))
    text = picker.compose(DistractionKind.INACTIVITY, escalation_level=1, count=1).text
    assert text in MESSAGES[personality][DistractionKind.INACTIVITY]


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
@pytest.mark.parametrize(("level", "count"), [(2, 2), (3, 3), (3, 7), (9, 12)])
def test_escalation_appends_a_tiered_line_with_the_count(
    personality: Personality, level: int, count: int
) -> None:
    picker = MessagePicker(personality, rng=random.Random(0))
    text = picker.compose(DistractionKind.FOCUS_LOSS, escalation_level=level, count=count).text
    base = next(m for m in MESSAGES[personality][DistractionKind.FOCUS_LOSS] if text.startswith(m))
    suffix = text[len(base) + 1 :]
    tier = ESCALATION_LINES[personality][min(level, 3)]
    assert suffix in {line.format(count=count) for line in tier}
    assert str(count) in suffix


def test_custom_personality_escalates_with_friendly_lines() -> None:
    picker = MessagePicker(Personality.CUSTOM, CUSTOM, random.Random(0))
    message = picker.compose(DistractionKind.INACTIVITY, escalation_level=2, count=2)
    assert message.custom
    friendly = {line.format(count=2) for line in ESCALATION_LINES[Personality.FRIENDLY][2]}
    assert any(message.text.endswith(" " + line) for line in friendly)


# -- Reminder lines (Phase 3.1) ----------------------------------------------------------


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_reminder_pools_are_sized_and_safe(personality: Personality) -> None:
    pools = [*REMINDER_MESSAGES[personality].values(), GENERIC_REMINDERS[personality]]
    assert set(REMINDER_MESSAGES[personality]) == set(KINDS)
    for pool in pools:
        assert len(pool) >= 3
        assert len(set(pool)) == len(pool)
        for line in pool:
            assert len(line) <= 100, line
            for pattern in FORBIDDEN:
                assert not contains(pattern, line), line
            if personality is not Personality.RUTHLESS:
                assert not contains(PROFANITY, line), line
    for kind in KINDS:
        assert len(REMINDER_MESSAGES[personality][kind]) >= 6


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_reminder_lines_are_contextually_accurate(personality: Personality) -> None:
    continuing = r"\b(still|yet|again|another|reminder|since the last)\b"
    for line in REMINDER_MESSAGES[personality][DistractionKind.INACTIVITY]:
        assert contains(continuing, line), line
        assert not contains(INACTIVITY_OVERCLAIMS, line), line
        assert not contains(NOT_PHASE_NEUTRAL, line), line
    for line in REMINDER_MESSAGES[personality][DistractionKind.FOCUS_LOSS]:
        assert contains(continuing, line), line
        assert not contains(CLAIMS_ABOUT_OTHER_APPS, line), line


def test_reminders_cycle_without_immediate_repeats() -> None:
    picker = MessagePicker(Personality.STRICT, rng=random.Random(4))
    texts = [picker.compose_reminder(DistractionKind.FOCUS_LOSS).text for _ in range(60)]
    assert set(texts) == set(REMINDER_MESSAGES[Personality.STRICT][DistractionKind.FOCUS_LOSS])
    assert all(a != b for a, b in itertools.pairwise(texts))


def test_reminders_for_future_kinds_are_generic() -> None:
    picker = MessagePicker(Personality.RUTHLESS, rng=random.Random(0))
    phone: DistractionKind = "phone"  # type: ignore[assignment]
    assert picker.compose_reminder(phone).text in GENERIC_REMINDERS[Personality.RUTHLESS]


def test_custom_personality_without_custom_lines_uses_friendly_reminders() -> None:
    picker = MessagePicker(Personality.CUSTOM, CustomMessages(), random.Random(0))
    message = picker.compose_reminder(DistractionKind.INACTIVITY)
    assert not message.custom
    assert message.text in REMINDER_MESSAGES[Personality.FRIENDLY][DistractionKind.INACTIVITY]
