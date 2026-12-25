"""Intervention engine decisions (level-triggered) and delivery planning (pure Python)."""

from __future__ import annotations

import random

import pytest

from anki_bully.core.distraction import DistractionKind, DistractionState
from anki_bully.core.interventions import (
    DeliveryPlan,
    InterventionDecision,
    InterventionEngine,
    InterventionMemory,
    InterventionOutcome,
    InterventionSettings,
    plan_delivery,
)
from anki_bully.core.messages import (
    ESCALATION_LINES,
    MESSAGES,
    PHONE_MESSAGES,
    REMINDER_MESSAGES,
    CustomMessages,
    MessagePicker,
    Personality,
)
from tests.fakes import FakeClock

INACTIVITY = DistractionKind.INACTIVITY
FOCUS = DistractionKind.FOCUS_LOSS
INTERVENE = InterventionOutcome.INTERVENE
WAIT = InterventionOutcome.WAIT
COOLDOWN = InterventionOutcome.COOLDOWN


def state(incident: int | None, *active: DistractionKind, session: int = 1) -> DistractionState:
    return DistractionState(session, incident, tuple(active) if incident else ())


CALM = state(None)


def make_engine(
    clock: FakeClock,
    *,
    personality: Personality = Personality.FRIENDLY,
    custom: CustomMessages | None = None,
    memory: InterventionMemory | None = None,
    **settings: object,
) -> InterventionEngine:
    return InterventionEngine(
        InterventionSettings(**settings),  # type: ignore[arg-type]
        MessagePicker(personality, custom, random.Random(0)),
        clock,
        memory,
    )


def run(
    engine: InterventionEngine, clock: FakeClock, current: DistractionState, seconds: int
) -> list[InterventionDecision]:
    """Tick once a second for ``seconds``, like the poll timer; return non-WAIT decisions."""
    decisions = []
    for _ in range(seconds):
        clock.advance(1)
        decision = engine.evaluate(current)
        if decision.outcome is not WAIT or decision.resolved_unaddressed is not None:
            decisions.append(decision)
    return decisions


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


# -- First intervention per incident ------------------------------------------------------


def test_new_incident_triggers_one_intervention(clock: FakeClock) -> None:
    engine = make_engine(clock)
    decision = engine.evaluate(state(1, INACTIVITY))
    assert decision.outcome is INTERVENE
    intervention = decision.intervention
    assert intervention is not None
    assert intervention.kind is INACTIVITY
    assert (intervention.session_id, intervention.incident_id) == (1, 1)
    assert intervention.incident_count == 1
    assert intervention.escalation_level == 1
    assert intervention.reminder == 0
    assert not intervention.after_cooldown
    assert intervention.session_interventions == 1
    assert intervention.personality is Personality.FRIENDLY
    assert intervention.text in MESSAGES[Personality.FRIENDLY][INACTIVITY]
    assert not intervention.custom_message
    assert run(engine, clock, state(1, INACTIVITY), 600) == [], "no reminders by default"


def test_overlapping_detectors_share_one_intervention(clock: FakeClock) -> None:
    engine = make_engine(clock, cooldown_seconds=0)
    assert engine.evaluate(state(1, FOCUS)).outcome is INTERVENE
    assert run(engine, clock, state(1, FOCUS, INACTIVITY), 120) == []
    assert engine.session_incidents == 1


def test_calm_state_never_intervenes(clock: FakeClock) -> None:
    engine = make_engine(clock)
    assert run(engine, clock, CALM, 60) == []
    assert engine.evaluate(None).outcome is WAIT


def test_open_incident_without_active_episode_waits(clock: FakeClock) -> None:
    """E.g. inactivity reported, then an Anki dialog pauses it."""
    engine = make_engine(clock)
    assert run(engine, clock, state(1), 10) == []


@pytest.mark.parametrize("kind", list(DistractionKind))
def test_message_matches_the_active_kind(clock: FakeClock, kind: DistractionKind) -> None:
    engine = make_engine(clock, personality=Personality.STRICT)
    intervention = engine.evaluate(state(1, kind)).intervention
    assert intervention is not None
    assert intervention.kind is kind
    library = MESSAGES[Personality.STRICT].get(kind) or PHONE_MESSAGES[Personality.STRICT]
    assert intervention.text in library


def test_focus_loss_is_preferred_when_both_are_active(clock: FakeClock) -> None:
    engine = make_engine(clock)
    intervention = engine.evaluate(state(1, INACTIVITY, FOCUS)).intervention
    assert intervention is not None
    assert intervention.kind is FOCUS


def test_future_kinds_are_handled_generically(clock: FakeClock) -> None:
    watch: DistractionKind = "watch"  # type: ignore[assignment]
    assert make_engine(clock).evaluate(state(1, watch)).outcome is INTERVENE


# -- Cooldown and recovery ----------------------------------------------------------------


def test_default_cooldown_is_30_seconds() -> None:
    assert InterventionSettings().cooldown_seconds == 30.0


def test_manual_testing_scenario_is_recovered_after_the_cooldown(clock: FakeClock) -> None:
    """17:25:48 inactivity intervention; 17:26:04 focus loss with 14 s cooldown left;
    the user stayed away well past the cooldown. Phase 3 never intervened."""
    engine = make_engine(clock)
    assert engine.evaluate(state(1, INACTIVITY)).outcome is INTERVENE  # 17:25:48
    clock.advance(1)
    assert engine.evaluate(CALM).outcome is WAIT  # answer revealed: incident 1 resolved
    clock.advance(15)  # 17:26:04
    decision = engine.evaluate(state(2, FOCUS))
    assert decision.outcome is COOLDOWN
    assert decision.incident_id == 2
    assert decision.cooldown_remaining == pytest.approx(14)
    clock.advance(3)  # 17:26:07: inactivity joins the same incident
    assert engine.evaluate(state(2, FOCUS, INACTIVITY)).outcome is WAIT
    start = clock.now
    delivered = []
    for _ in range(40):  # stays away until well past the cooldown
        clock.advance(1)
        decision = engine.evaluate(state(2, FOCUS, INACTIVITY))
        if decision.intervention is not None:
            delivered.append((round(clock.now - start), decision.intervention))
    assert [t for t, _ in delivered] == [11], "exactly one, when the cooldown ends (17:26:18)"
    late = delivered[0][1]
    assert late.incident_id == 2
    assert late.kind is FOCUS, "composed for what is active now"
    assert late.after_cooldown
    assert late.text in MESSAGES[Personality.FRIENDLY][FOCUS]


def test_cooldown_recovery_fires_exactly_at_expiry(clock: FakeClock) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, INACTIVITY))
    clock.advance(10)
    assert engine.evaluate(state(2, FOCUS)).outcome is COOLDOWN
    clock.advance(19.999)
    assert engine.evaluate(state(2, FOCUS)).outcome is WAIT
    clock.advance(0.001)
    assert engine.evaluate(state(2, FOCUS)).outcome is INTERVENE


def test_distraction_resolving_during_cooldown_is_never_delivered(clock: FakeClock) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, INACTIVITY))
    clock.advance(10)
    assert engine.evaluate(state(2, FOCUS)).outcome is COOLDOWN
    clock.advance(5)
    resolved = engine.evaluate(CALM)  # user came back
    assert resolved.outcome is WAIT
    assert resolved.resolved_unaddressed == 2
    assert run(engine, clock, CALM, 120) == []


def test_waiting_incident_replaced_by_a_new_one(clock: FakeClock) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, INACTIVITY))
    clock.advance(5)
    assert engine.evaluate(state(2, FOCUS)).outcome is COOLDOWN
    clock.advance(5)
    decision = engine.evaluate(state(3, FOCUS))  # returned and left again
    assert decision.outcome is COOLDOWN
    assert decision.resolved_unaddressed == 2
    decisions = run(engine, clock, state(3, FOCUS), 30)
    assert [d.intervention.incident_id for d in decisions if d.intervention] == [3]


@pytest.mark.parametrize("end", ["session_end", "break_or_no_session"])
def test_waiting_incident_dropped_when_session_ends_or_break_starts(
    clock: FakeClock, end: str
) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, INACTIVITY))
    clock.advance(5)
    engine.evaluate(state(2, FOCUS))
    if end == "session_end":
        assert engine.end_session() == 2
    else:
        assert engine.evaluate(None).resolved_unaddressed == 2
    assert run(engine, clock, CALM, 60) == []


def test_paused_distraction_is_delivered_only_once_active_again(clock: FakeClock) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, INACTIVITY))
    clock.advance(1)
    engine.evaluate(CALM)
    clock.advance(4)
    assert engine.evaluate(state(2, INACTIVITY)).outcome is COOLDOWN
    assert run(engine, clock, state(2), 60) == [], "paused by an Anki dialog: nothing"
    clock.advance(1)
    assert engine.evaluate(state(2, INACTIVITY)).outcome is INTERVENE


@pytest.mark.parametrize(
    ("gap", "outcome"),
    [(0.0, COOLDOWN), (29.999, COOLDOWN), (30.0, INTERVENE), (30.001, INTERVENE)],
)
def test_cooldown_boundary(clock: FakeClock, gap: float, outcome: InterventionOutcome) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, INACTIVITY))
    engine.evaluate(CALM)
    clock.advance(gap)
    assert engine.evaluate(state(2, FOCUS)).outcome is outcome


def test_waiting_does_not_extend_the_cooldown(clock: FakeClock) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, INACTIVITY))
    clock.advance(20)
    assert engine.evaluate(state(2, INACTIVITY)).outcome is COOLDOWN
    clock.advance(10)
    assert engine.evaluate(state(2, INACTIVITY)).outcome is INTERVENE


def test_cooldown_is_global_across_kinds_and_sessions(clock: FakeClock) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, FOCUS))
    engine.end_session()
    clock.advance(5)
    assert engine.evaluate(state(1, INACTIVITY, session=2)).outcome is COOLDOWN


def test_zero_cooldown_allows_every_new_incident(clock: FakeClock) -> None:
    engine = make_engine(clock, cooldown_seconds=0)
    outcomes = [engine.evaluate(state(i, INACTIVITY)).outcome for i in range(1, 6)]
    assert outcomes == [INTERVENE] * 5


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf")])
def test_invalid_cooldown_is_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="cooldown"):
        InterventionSettings(cooldown_seconds=bad)


@pytest.mark.parametrize("bad", [9.9, 0.0, float("nan")])
def test_invalid_reminder_interval_is_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="reminder_interval"):
        InterventionSettings(reminder_interval_seconds=bad)


# -- Persistent reminders -----------------------------------------------------------------


def ticks_with_interventions(
    engine: InterventionEngine, clock: FakeClock, current: DistractionState, seconds: int
) -> list[tuple[int, int]]:
    """(seconds since start, reminder number) for each intervention while ticking."""
    start = clock.now
    found = []
    for _ in range(seconds):
        clock.advance(1)
        decision = engine.evaluate(current)
        if decision.intervention is not None:
            found.append((round(clock.now - start), decision.intervention.reminder))
    return found


def test_reminders_are_off_by_default(clock: FakeClock) -> None:
    engine = make_engine(clock)
    engine.evaluate(state(1, FOCUS))
    assert ticks_with_interventions(engine, clock, state(1, FOCUS), 300) == []


def test_reminders_repeat_while_the_distraction_continues(clock: FakeClock) -> None:
    engine = make_engine(clock, persistent_reminders=True)
    first = engine.evaluate(state(1, FOCUS)).intervention
    assert first is not None
    found = ticks_with_interventions(engine, clock, state(1, FOCUS, INACTIVITY), 95)
    assert found == [(30, 1), (60, 2), (90, 3)]


def test_reminder_messages_say_still_and_keep_the_incident_count(clock: FakeClock) -> None:
    engine = make_engine(clock, persistent_reminders=True, escalation=True)
    engine.evaluate(state(1, FOCUS))
    clock.advance(30)
    reminder = engine.evaluate(state(1, FOCUS)).intervention
    assert reminder is not None
    assert reminder.text in REMINDER_MESSAGES[Personality.FRIENDLY][FOCUS]
    assert reminder.reminder == 1
    assert reminder.incident_count == 1, "incidents and interventions are counted apart"
    assert reminder.session_interventions == 2
    assert reminder.escalation_level == 1


def test_reminders_follow_the_active_kind(clock: FakeClock) -> None:
    engine = make_engine(clock, persistent_reminders=True)
    engine.evaluate(state(1, INACTIVITY))
    clock.advance(30)
    reminder = engine.evaluate(state(1, INACTIVITY, FOCUS)).intervention
    assert reminder is not None
    assert reminder.kind is FOCUS


def test_reminders_respect_the_cooldown(clock: FakeClock) -> None:
    engine = make_engine(clock, persistent_reminders=True, reminder_interval_seconds=10)
    engine.evaluate(state(1, FOCUS))
    found = ticks_with_interventions(engine, clock, state(1, FOCUS), 65)
    assert found == [(30, 1), (60, 2)]


def test_reminders_respect_a_longer_interval(clock: FakeClock) -> None:
    engine = make_engine(clock, persistent_reminders=True, reminder_interval_seconds=45)
    engine.evaluate(state(1, FOCUS))
    assert ticks_with_interventions(engine, clock, state(1, FOCUS), 95) == [(45, 1), (90, 2)]


@pytest.mark.parametrize("resolution", ["calm", "new_incident", "no_session"])
def test_reminders_stop_when_the_distraction_resolves(clock: FakeClock, resolution: str) -> None:
    engine = make_engine(clock, persistent_reminders=True)
    engine.evaluate(state(1, FOCUS))
    clock.advance(10)
    after = {"calm": CALM, "new_incident": state(2, INACTIVITY), "no_session": None}[resolution]
    engine.evaluate(after)
    clock.advance(60)
    engine.evaluate(after)
    if resolution == "new_incident":
        # The new incident gets its own first intervention, never a reminder of incident 1.
        assert engine.memory.incident_id == 2
        assert engine.memory.incident_interventions == 1
    else:
        assert engine.memory.incident_interventions == 0


def test_first_intervention_after_cooldown_then_reminders(clock: FakeClock) -> None:
    engine = make_engine(clock, persistent_reminders=True)
    engine.evaluate(state(1, INACTIVITY))
    engine.evaluate(CALM)
    clock.advance(10)
    assert engine.evaluate(state(2, FOCUS)).outcome is COOLDOWN
    found = ticks_with_interventions(engine, clock, state(2, FOCUS), 55)
    assert found == [(20, 0), (50, 1)]


# -- Escalation ---------------------------------------------------------------------------


def first_interventions(
    engine: InterventionEngine, clock: FakeClock, incidents: range, session: int = 1
) -> list[int]:
    levels = []
    for i in incidents:
        clock.advance(60)
        intervention = engine.evaluate(state(i, INACTIVITY, session=session)).intervention
        assert intervention is not None
        levels.append(intervention.escalation_level)
        engine.evaluate(state(None, session=session))
    return levels


def test_escalation_is_off_by_default(clock: FakeClock) -> None:
    assert first_interventions(make_engine(clock), clock, range(1, 6)) == [1] * 5


def test_escalation_levels_rise_and_cap(clock: FakeClock) -> None:
    engine = make_engine(clock, escalation=True)
    assert first_interventions(engine, clock, range(1, 7)) == [1, 2, 3, 3, 3, 3]


def test_escalated_messages_mention_the_incident_count(clock: FakeClock) -> None:
    engine = make_engine(clock, escalation=True, personality=Personality.STRICT)
    engine.evaluate(state(1, INACTIVITY))
    engine.evaluate(CALM)
    clock.advance(60)
    second = engine.evaluate(state(2, INACTIVITY)).intervention
    assert second is not None
    tier2 = {line.format(count=2) for line in ESCALATION_LINES[Personality.STRICT][2]}
    assert any(second.text.endswith(line) for line in tier2)


def test_incidents_waiting_for_the_cooldown_still_count(clock: FakeClock) -> None:
    engine = make_engine(clock, escalation=True)
    engine.evaluate(state(1, INACTIVITY))
    engine.evaluate(CALM)
    clock.advance(5)
    engine.evaluate(state(2, FOCUS))  # waits ...
    engine.evaluate(CALM)  # ... and resolves unaddressed
    clock.advance(30)
    intervention = engine.evaluate(state(3, FOCUS)).intervention
    assert intervention is not None
    assert intervention.incident_count == 3
    assert intervention.escalation_level == 3
    assert intervention.session_interventions == 2


def test_escalation_never_changes_personality(clock: FakeClock) -> None:
    engine = make_engine(clock, escalation=True, persistent_reminders=True)
    for i in range(1, 6):
        clock.advance(60)
        intervention = engine.evaluate(state(i, FOCUS)).intervention
        assert intervention is not None
        assert intervention.personality is Personality.FRIENDLY
        assert any(intervention.text.startswith(m) for m in MESSAGES[Personality.FRIENDLY][FOCUS])


def test_ending_a_session_resets_escalation(clock: FakeClock) -> None:
    engine = make_engine(clock, escalation=True)
    assert first_interventions(engine, clock, range(1, 4)) == [1, 2, 3]
    engine.end_session()
    assert engine.session_incidents == 0
    assert first_interventions(engine, clock, range(1, 3), session=2) == [1, 2]


def test_a_new_session_id_resets_escalation(clock: FakeClock) -> None:
    engine = make_engine(clock, escalation=True)
    first_interventions(engine, clock, range(1, 4))
    assert first_interventions(engine, clock, range(1, 2), session=2) == [1]


# -- Memory across reconfiguration --------------------------------------------------------


def test_reconfiguration_keeps_cooldown_and_escalation(clock: FakeClock) -> None:
    memory = InterventionMemory()
    old = make_engine(clock, escalation=True, memory=memory)
    first_interventions(old, clock, range(1, 3))  # 2 incidents, last at t
    old.end_session(carry_over=True)  # config saved mid-review
    new = make_engine(
        clock, escalation=True, memory=memory, personality=Personality.STRICT, cooldown_seconds=90
    )
    clock.advance(30)
    assert new.cooldown_remaining() == pytest.approx(60), "same timestamp, new duration"
    assert new.evaluate(state(1, INACTIVITY, session=2)).outcome is COOLDOWN
    clock.advance(60)
    intervention = new.evaluate(state(1, INACTIVITY, session=2)).intervention
    assert intervention is not None
    assert intervention.incident_count == 3, "escalation continues across the save"
    assert intervention.escalation_level == 3
    assert intervention.personality is Personality.STRICT, "new settings apply"
    assert intervention.text.startswith(tuple(MESSAGES[Personality.STRICT][INACTIVITY]))


def test_carry_over_applies_only_to_the_next_session(clock: FakeClock) -> None:
    memory = InterventionMemory()
    engine = make_engine(clock, escalation=True, memory=memory)
    first_interventions(engine, clock, range(1, 3))
    engine.end_session(carry_over=True)
    engine.end_session()  # the continued session ended normally before any tick
    assert first_interventions(engine, clock, range(1, 2), session=3) == [1]


def test_reconfiguration_does_not_repeat_an_intervention(clock: FakeClock) -> None:
    memory = InterventionMemory()
    old = make_engine(clock, memory=memory)
    old.evaluate(state(1, FOCUS))
    old.end_session(carry_over=True)
    new = make_engine(clock, memory=memory)
    # The new tracker numbers incidents from 1 again; that's a new incident,
    # and it still has to wait out the preserved cooldown.
    assert new.evaluate(state(1, FOCUS, session=2)).outcome is COOLDOWN


def test_a_phone_episode_handed_across_a_restart_continues_its_incident(clock: FakeClock) -> None:
    memory = InterventionMemory()
    old = make_engine(clock, escalation=True, memory=memory)
    assert old.evaluate(state(1, DistractionKind.PHONE)).outcome is INTERVENE
    clock.advance(10)
    old.end_session(carry_over=True)  # a detection setting saved mid-episode
    new = make_engine(clock, escalation=True, memory=memory)
    handed = state(1, DistractionKind.PHONE, session=2)
    new.continue_incident(handed)
    assert run(new, clock, handed, 120) == [], "no second message for the same episode"
    assert memory.session_incidents == 1, "the same incident: no extra escalation step"


def test_a_handed_over_phone_episode_keeps_its_reminder_schedule(clock: FakeClock) -> None:
    memory = InterventionMemory()
    old = make_engine(clock, memory=memory, persistent_reminders=True, reminder_interval_seconds=60)
    old.evaluate(state(1, DistractionKind.PHONE))  # first message at t = 0
    clock.advance(10)
    old.end_session(carry_over=True)
    new = make_engine(clock, memory=memory, persistent_reminders=True, reminder_interval_seconds=60)
    handed = state(1, DistractionKind.PHONE, session=2)
    new.continue_incident(handed)
    assert run(new, clock, handed, 49) == []  # t = 11 … 59
    (due,) = run(new, clock, handed, 1)  # t = 60
    assert due.intervention is not None
    assert due.intervention.reminder == 1


def test_a_handed_over_episode_without_its_message_yet_still_gets_one(clock: FakeClock) -> None:
    memory = InterventionMemory()
    old = make_engine(clock, memory=memory)
    old.evaluate(state(1, FOCUS))
    assert old.evaluate(state(2, DistractionKind.PHONE)).outcome is COOLDOWN
    old.end_session(carry_over=True)
    new = make_engine(clock, memory=memory)
    handed = state(1, DistractionKind.PHONE, session=2)
    new.continue_incident(handed)  # nothing to continue: it never had a message
    decisions = run(new, clock, handed, 31)
    assert [d.outcome for d in decisions] == [COOLDOWN, INTERVENE]


def test_memory_reset_forgets_everything(clock: FakeClock) -> None:
    engine = make_engine(clock, escalation=True)
    first_interventions(engine, clock, range(1, 3))
    engine.memory.reset()
    assert engine.memory == InterventionMemory()
    assert engine.cooldown_remaining() == 0.0


# -- Disabled and custom ------------------------------------------------------------------


def test_disabled_engine_never_intervenes_or_changes_state(clock: FakeClock) -> None:
    engine = make_engine(clock, enabled=False, escalation=True, persistent_reminders=True)
    for i in range(1, 4):
        decision = engine.evaluate(state(i, FOCUS))
        assert decision.outcome is InterventionOutcome.DISABLED
        assert decision.intervention is None
    assert engine.memory == InterventionMemory()


def test_custom_message_is_flagged(clock: FakeClock) -> None:
    engine = make_engine(
        clock, personality=Personality.CUSTOM, custom=CustomMessages(any_kind=("Mine.",))
    )
    intervention = engine.evaluate(state(1, INACTIVITY)).intervention
    assert intervention is not None
    assert intervention.text == "Mine."
    assert intervention.custom_message
    assert intervention.personality is Personality.CUSTOM


def test_custom_personality_reminders_use_custom_messages(clock: FakeClock) -> None:
    engine = make_engine(
        clock,
        personality=Personality.CUSTOM,
        custom=CustomMessages(focus_loss=("Mine.",)),
        persistent_reminders=True,
    )
    engine.evaluate(state(1, FOCUS))
    clock.advance(30)
    reminder = engine.evaluate(state(1, FOCUS)).intervention
    assert reminder is not None
    assert reminder.text == "Mine."
    assert reminder.custom_message


# -- Delivery planning --------------------------------------------------------------------


def plan(
    *,
    visual: bool = True,
    system: bool = False,
    voice: bool = False,
    anki_active: bool = True,
    audio: bool = False,
    system_available: bool = True,
) -> DeliveryPlan:
    return plan_delivery(
        InterventionSettings(visual=visual, system_notifications=system, voice=voice),
        anki_active=anki_active,
        card_audio_playing=audio,
        system_notifications_available=system_available,
    )


def test_in_app_while_anki_is_active() -> None:
    assert plan() == DeliveryPlan(in_app=True)


def test_background_without_system_notifications_defers() -> None:
    assert plan(anki_active=False) == DeliveryPlan(defer_in_app=True)


def test_background_with_system_notifications() -> None:
    assert plan(anki_active=False, system=True) == DeliveryPlan(system=True)


def test_background_with_unavailable_system_notifications_defers() -> None:
    result = plan(anki_active=False, system=True, system_available=False)
    assert result == DeliveryPlan(defer_in_app=True)


def test_system_notifications_are_never_used_while_anki_is_active() -> None:
    assert plan(system=True) == DeliveryPlan(in_app=True)


def test_visual_off_means_no_visual_channel() -> None:
    for anki_active in (True, False):
        result = plan(visual=False, system=True, anki_active=anki_active)
        assert not result.visual


def test_speech_when_enabled_regardless_of_focus() -> None:
    assert plan(voice=True).speak
    assert plan(voice=True, anki_active=False).speak


def test_speech_skipped_while_card_audio_plays() -> None:
    result = plan(voice=True, audio=True)
    assert not result.speak
    assert result.in_app


def test_speech_off_by_default() -> None:
    assert not plan_delivery(
        InterventionSettings(),
        anki_active=True,
        card_audio_playing=False,
        system_notifications_available=True,
    ).speak


# -- iPhone usage thresholds: one-off reminders (Phase 6C) -----------------------------------

DROPPED = InterventionOutcome.DROPPED


def test_a_usage_threshold_reminds_once_in_the_users_tone(clock: FakeClock) -> None:
    engine = make_engine(clock)
    decision = engine.nudge(CALM, 90)
    assert decision.outcome is INTERVENE
    nudge = decision.intervention
    assert nudge is not None
    assert nudge.nudge
    assert nudge.kind is DistractionKind.PHONE
    assert nudge.phone_usage_seconds == 90
    assert "1 minute 30 seconds" in nudge.text
    assert nudge.escalation_level == 1
    assert nudge.incident_id == 0
    assert engine.memory.session_interventions == 0  # not an incident's intervention
    assert engine.cooldown_remaining() == 30  # but it does start the shared cooldown


def test_a_usage_threshold_in_the_cooldown_is_dropped_for_good(clock: FakeClock) -> None:
    engine = make_engine(clock)
    assert engine.evaluate(state(1, INACTIVITY)).outcome is INTERVENE
    engine.evaluate(CALM)
    clock.advance(10)
    assert engine.nudge(CALM, 30).outcome is DROPPED
    clock.advance(30)
    assert engine.evaluate(CALM).outcome is WAIT  # nothing was queued for later


def test_a_usage_threshold_during_an_incident_is_dropped(clock: FakeClock) -> None:
    engine = make_engine(clock, cooldown_seconds=0)
    assert engine.nudge(state(1, FOCUS), 30).outcome is DROPPED


def test_a_usage_threshold_outside_a_session_or_when_disabled(clock: FakeClock) -> None:
    assert make_engine(clock).nudge(None, 30).outcome is DROPPED
    disabled = make_engine(clock, enabled=False)
    assert disabled.nudge(CALM, 30).outcome is InterventionOutcome.DISABLED


def test_a_usage_reminder_delays_the_next_desktop_message(clock: FakeClock) -> None:
    engine = make_engine(clock)
    assert engine.nudge(CALM, 10).outcome is INTERVENE
    clock.advance(5)
    assert engine.evaluate(state(1, INACTIVITY)).outcome is COOLDOWN  # one shared channel
