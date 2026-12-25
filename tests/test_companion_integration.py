"""Phase 6C end to end through the add-on with fake Anki and a fake link: lifecycle,
pairing, credential storage, Android episodes, iPhone thresholds, breaks, settings
restarts, profile isolation, updates, removal, analytics and privacy.

The link's threads are stood in for by the test thread (``tests/companion_fakes``);
pairing confirmation blocks a "link thread", so those tests use a real thread.
"""

from __future__ import annotations

import functools
import html
import json
import logging
import stat
import sys
import threading
import time
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.analytics import Category
from anki_bully.core.breaks import BreakTimer
from anki_bully.core.companion_hub import Monitoring, Platform
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.interventions import InterventionMemory
from anki_bully.core.messages import PHONE_MESSAGES, PHONE_REMINDERS, Personality
from anki_bully.core.report import DateRange
from anki_bully.core.storage import (
    ANALYTICS_FILE,
    COMPANION_FILE,
    AnalyticsStore,
    profile_dir,
)
from anki_bully.integration import addon
from anki_bully.integration.companion import CompanionError, CompanionService, PairingState
from tests.companion_fakes import LAN_ADDRESS, FakeLink
from tests.fakes import FakeAnki, FakeCard

MODULE = "anki_bully"
CARD = FakeCard(1_700_000_000_123)
CARD_2 = FakeCard(1_700_000_000_456)
PHONE = DistractionKind.PHONE
ALL = DateRange(None, date(2100, 1, 1))
CONFIG = {
    "enabled": True,
    "inactivity_threshold_seconds": 60,
    "adaptive_inactivity": False,
    "focus_loss_grace_seconds": 5,
    "intervention_cooldown_seconds": 30,
    "personality": "friendly",
    "mobile_companion": True,
}


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(addon, "_next_session_id", 1)
    monkeypatch.setattr(addon, "_history", TimingHistory())
    monkeypatch.setattr(addon, "_breaks", BreakTimer())
    monkeypatch.setattr(addon, "_intervention_memory", InterventionMemory())
    monkeypatch.setattr(
        addon,
        "_companion_factory",
        functools.partial(
            CompanionService, link_factory=FakeLink, address_finder=lambda: LAN_ADDRESS
        ),
    )
    monkeypatch.setattr(FakeLink, "instances", [])
    monkeypatch.setattr(FakeLink, "fail_start", None)
    monkeypatch.setattr(FakeLink, "fail_listen", False)
    yield
    addon.teardown()


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


def start(monkeypatch: pytest.MonkeyPatch, **config: Any) -> FakeAnki:
    anki = FakeAnki(monkeypatch, {**CONFIG, **config})
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    return anki


def link() -> FakeLink:
    assert FakeLink.instances, "no link was created"
    return FakeLink.instances[-1]


def service() -> CompanionService:
    found = addon.companion()
    assert found is not None, "the companion isn't running"
    return found


def folder(anki: FakeAnki, profile: str = "User 1") -> Path | None:
    root = Path(anki.mw.addonManager.addonsFolder(MODULE)) / "user_files"
    return profile_dir(root, profile, create=False)


def credential_file(anki: FakeAnki, profile: str = "User 1") -> Path | None:
    found = folder(anki, profile)
    if found is None:
        return None
    path = found / COMPANION_FILE
    return path if path.exists() else None


def _wait(condition: Any, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.002)
    return bool(condition())


def pair(anki: FakeAnki, *, confirm: bool = True) -> bool:
    """Show an offer, let a phone scan it, and answer the code comparison."""
    addon.begin_companion_pairing()
    result: list[bool] = []
    thread = threading.Thread(target=lambda: result.append(link().pair()))
    thread.start()
    assert _wait(lambda: service().status().pairing is PairingState.CONFIRM)
    status = service().status()
    assert status.code is not None
    assert len(status.code.replace(" ", "")) == 6
    addon.answer_companion_confirmation(confirm)
    thread.join(5)
    anki.mw.taskman.run_pending()
    return result == [True]


def review(anki: FakeAnki) -> None:
    anki.move_to_state("review", first_card=CARD)


def phone_tooltips(anki: FakeAnki) -> list[str]:
    pool = [html.escape(m) for m in PHONE_MESSAGES[Personality.FRIENDLY]]
    return [t.html for t in anki.tooltips if any(m in t.html for m in pool)]


def phone_reminders(anki: FakeAnki) -> list[str]:
    pool = [html.escape(m) for m in PHONE_REMINDERS[Personality.FRIENDLY]]
    return [t.html for t in anki.tooltips if any(m in t.html for m in pool)]


def usage_tooltips(anki: FakeAnki) -> list[str]:
    return [t.html for t in anki.tooltips if "this session" in t.html.lower()]


# -- Off by default, and lifecycle ------------------------------------------------------------


def test_nothing_runs_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = FakeAnki(monkeypatch, {"enabled": True})
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    review(anki)
    anki.wait(5)
    assert addon.companion() is None
    assert FakeLink.instances == []
    assert addon.companion_status() is None
    with pytest.raises(CompanionError):
        addon.begin_companion_pairing()


def test_turned_on_it_listens_only_while_reviewing(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    assert link().started
    assert not link().listening  # on, but not studying or pairing
    review(anki)
    assert link().listening
    assert service().status().monitoring is Monitoring.NO_PHONE
    anki.move_to_state("overview")
    assert not link().listening


def test_switching_it_off_stops_it_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    first = link()
    anki.mw.addonManager.save_config_in_editor(MODULE, {**CONFIG, "mobile_companion": False})
    assert first.stopped
    assert not first.listening
    assert addon.companion() is None
    anki.mw.addonManager.save_config_in_editor(MODULE, {**CONFIG, "enabled": False})
    assert addon.companion() is None


def test_disabling_anki_bully_stops_the_companion(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    first = link()
    addon.set_enabled(False)
    assert first.stopped
    assert addon.companion() is None
    addon.set_enabled(True)
    assert addon.companion() is not None
    assert link() is not first


def test_a_new_port_restarts_only_the_companion(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    first = link()
    session = anki_session(anki)
    anki.mw.addonManager.save_config_in_editor(MODULE, {**CONFIG, "mobile_companion_port": 50123})
    assert first.stopped
    assert link().port == 50123
    assert link().listening  # still reviewing
    assert anki_session(anki) == session  # the review session didn't restart


def anki_session(anki: FakeAnki) -> int | None:
    controller = addon.active_controller()
    return None if controller is None else controller.tracker.session_id


def test_teardown_update_and_removal_stop_it(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    first = link()
    anki.hooks.addon_manager_will_install_addon(object(), MODULE)
    assert first.stopped
    assert addon.companion() is None
    anki.hooks.addon_manager_did_install_addon(object(), MODULE)
    assert addon.companion() is not None
    second = link()
    assert second.listening  # still reviewing
    anki.hooks.addons_dialog_will_delete_addons(object(), [MODULE])
    assert second.stopped
    assert addon.companion() is None


def test_a_profile_has_its_own_phone(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    assert pair(anki)
    assert service().status().paired
    first = link()
    anki.switch_profile("User 2")
    assert first.stopped
    assert not service().status().paired  # User 2 has no phone
    assert credential_file(anki, "User 2") is None
    anki.switch_profile("User 1")
    assert service().status().paired


def test_closing_the_profile_closes_the_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    first = link()
    anki.close_profile()
    assert first.stopped
    assert addon.companion() is None


def test_a_link_that_cant_start_reports_a_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FakeLink, "fail_start", RuntimeError("boom"))
    anki = start(monkeypatch)
    review(anki)
    anki.wait(3)
    status = service().status()
    assert status.problem is not None
    assert not status.listening
    with pytest.raises(CompanionError):
        addon.begin_companion_pairing()
    assert anki_session(anki) is not None  # review tracking is unaffected


def test_a_port_in_use_doesnt_affect_review(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FakeLink, "fail_listen", True)
    anki = start(monkeypatch)
    review(anki)
    anki.wait(3)
    assert service().status().problem is not None
    assert "port" in (service().status().problem or "")
    assert anki_session(anki) is not None


# -- Pairing and the stored key ----------------------------------------------------------------


def test_pairing_saves_a_private_key_file(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    assert pair(anki)
    path = credential_file(anki)
    assert path is not None
    record = json.loads(path.read_text(encoding="utf-8"))
    assert set(record) == {"v", "device", "key"}
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # Never in Anki's config, never in the log.
    assert all("key" not in json.dumps(w) or record["key"] not in json.dumps(w)
               for w in anki.mw.addonManager.writes)  # fmt: skip
    for secret in (record["key"], record["device"]):
        assert secret not in log.text
    status = service().status()
    assert status.paired
    assert status.pairing is PairingState.PAIRED
    assert not link().listening  # the offer is used up and nobody is studying


def test_declining_the_code_pairs_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    assert not pair(anki, confirm=False)
    assert credential_file(anki) is None
    assert service().status().pairing is PairingState.FAILED
    assert not service().status().paired


def test_the_offer_shows_an_address_and_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    addon.begin_companion_pairing()
    status = service().status()
    assert status.offer is not None
    assert status.address == f"{LAN_ADDRESS}:47800"
    assert status.offer.to_uri().startswith("ankibully://pair?v=1&k=")
    assert status.offer_remaining == 120
    anki.clock.advance(121)
    assert service().status().pairing is PairingState.EXPIRED
    assert service().status().offer is None


def test_cancelling_pairing_closes_the_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    start(monkeypatch)
    addon.begin_companion_pairing()
    assert link().listening
    addon.cancel_companion_pairing()
    assert not link().listening
    assert service().status().pairing is PairingState.NONE


def test_the_saved_pairing_is_loaded_next_time(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    assert pair(anki)
    addon.teardown()
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    assert service().status().paired


def test_a_damaged_key_file_means_pair_again(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    assert pair(anki)
    path = credential_file(anki)
    assert path is not None
    path.write_text('{"v": 1, "device": "nope", "key": "x"}', encoding="utf-8")
    addon.teardown()
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    assert not service().status().paired
    assert "pair again" in log.text


def test_unpairing_deletes_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    assert pair(anki)
    review(anki)
    link().connect()
    addon.unpair_companion()
    assert credential_file(anki) is None
    assert not service().status().paired
    assert link().device is None  # the live connection was closed


def test_the_phone_can_unpair_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    assert pair(anki)
    review(anki)
    link().connect()
    link().send("unpair")
    anki.mw.taskman.run_pending()
    assert credential_file(anki) is None
    assert not service().status().paired


# -- Android episodes ------------------------------------------------------------------------------


def android(anki: FakeAnki) -> FakeLink:
    assert pair(anki)
    review(anki)
    phone = link()
    phone.connect()
    phone.send("status", monitoring="active")
    anki.mw.taskman.run_pending()
    return phone


def test_an_android_episode_is_an_incident_with_a_phone_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    phone = android(anki)
    status = service().status()
    assert status.platform is Platform.ANDROID
    assert status.monitoring is Monitoring.ACTIVE
    anki.wait(2)
    phone.send("distraction", age_ms=1000)
    anki.wait(1)
    tracker = addon.active_controller().tracker  # type: ignore[union-attr]
    state = tracker.distraction_state()
    assert state is not None
    assert PHONE in state.active
    assert len(phone_tooltips(anki)) == 1
    # Grading a card doesn't end a phone episode; only the phone can.
    anki.show_answer(CARD)
    anki.answer(CARD)
    assert tracker.distraction_state() is not None
    assert PHONE in tracker.distraction_state().active  # type: ignore[union-attr]
    phone.send("cleared")
    anki.wait(1)
    assert tracker.distraction_state() is None or not tracker.distraction_state().active  # type: ignore[union-attr]


def test_phone_and_focus_loss_together_are_one_incident_and_one_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    phone = android(anki)
    anki.switch_away()
    anki.wait(6)  # focus loss detected after the 5 s grace: one message
    before = len(anki.tooltips)
    phone.send("distraction")
    anki.wait(10)
    state = addon.active_controller().tracker.distraction_state()  # type: ignore[union-attr]
    assert state is not None
    assert set(state.active) == {DistractionKind.FOCUS_LOSS, PHONE}
    assert len(anki.tooltips) == before  # joined the same incident; cooldown holds
    assert state.incident_id == 1


def test_monitoring_unavailable_ends_the_episode_as_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    phone = android(anki)
    phone.send("distraction")
    anki.wait(1)
    phone.send("status", monitoring="unavailable", reason="permission_revoked")
    anki.wait(1)
    tracker = addon.active_controller().tracker  # type: ignore[union-attr]
    assert not tracker.external_active(PHONE)
    status = service().status()
    assert status.monitoring is Monitoring.UNAVAILABLE
    assert status.reason == "permission_revoked"


def test_a_lost_link_ends_the_episode(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    phone = android(anki)
    phone.send("distraction")
    anki.wait(1)
    phone._drop()
    anki.clock.advance(46)
    phone.tick()
    anki.wait(1)
    tracker = addon.active_controller().tracker  # type: ignore[union-attr]
    assert not tracker.external_active(PHONE)
    assert service().status().monitoring is Monitoring.UNAVAILABLE


def test_a_break_drops_signals_that_arrived_just_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    phone = android(anki)
    phone.send("distraction")  # queued for the main thread ...
    addon.start_break(300)  # ... but a break starts first
    anki.mw.taskman.run_pending()
    tracker = addon.active_controller().tracker  # type: ignore[union-attr]
    assert not tracker.external_active(PHONE)
    assert phone_tooltips(anki) == []
    assert not link().listening  # the listener closes on a break


def test_a_settings_restart_keeps_the_phone_session_and_its_episode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    phone = android(anki)
    token = phone.session
    phone.send("distraction")
    anki.wait(1)
    first_session = anki_session(anki)
    # A tracking setting: the review session restarts (Phase 3.1 carry-over).
    anki.mw.addonManager.save_config_in_editor(
        MODULE, {**CONFIG, "inactivity_threshold_seconds": 90}
    )
    assert anki_session(anki) != first_session
    assert phone.session == token  # the phone's events still count
    assert link() is phone
    tracker = addon.active_controller().tracker  # type: ignore[union-attr]
    assert tracker.external_active(PHONE)  # handed to the new tracker
    assert len(phone_tooltips(anki)) == 1  # no second message for the same episode
    anki.wait(40)  # past the cooldown, which held a second message before the fix
    assert len(phone_tooltips(anki)) == 1
    assert addon._intervention_memory.session_incidents == 1  # no extra escalation step


def test_after_a_settings_restart_reminders_keep_the_episodes_schedule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reminders = {"persistent_reminders": True, "reminder_interval_seconds": 60}
    anki = start(monkeypatch, **reminders)
    phone = android(anki)
    phone.send("distraction")
    anki.wait(1)  # the first message
    anki.wait(10)
    anki.mw.addonManager.save_config_in_editor(
        MODULE, {**CONFIG, **reminders, "inactivity_threshold_seconds": 90}
    )
    anki.wait(45)  # about 56 s after the first message: nothing new yet
    assert len(phone_tooltips(anki)) == 1
    assert phone_reminders(anki) == []
    anki.wait(10)  # the reminder, 60 s after the first message
    assert len(phone_tooltips(anki)) == 1
    assert len(phone_reminders(anki)) == 1


def test_leaving_review_ends_the_phone_session(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    phone = android(anki)
    token = phone.session
    anki.move_to_state("overview")
    assert phone.session is None
    review(anki)
    assert phone.session not in (None, token)


# -- iPhone thresholds ---------------------------------------------------------------------------


def iphone(anki: FakeAnki) -> FakeLink:
    assert pair(anki)
    review(anki)
    phone = link()
    phone.connect(("usage_threshold",))
    anki.mw.taskman.run_pending()
    return phone


def test_an_iphone_threshold_is_one_reminder_about_cumulative_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    phone = iphone(anki)
    anki.wait(2)
    phone.send("usage", used_s=30)
    anki.mw.taskman.run_pending()
    assert len(usage_tooltips(anki)) == 1
    text = anki.tooltips[-1].html
    assert "30 seconds" in text
    assert "this session" in text.lower()
    tracker = addon.active_controller().tracker  # type: ignore[union-attr]
    state = tracker.distraction_state()
    assert state is not None
    assert state.incident_id is None  # no incident, no episode, no duration
    assert state.active == ()
    assert service().status().platform is Platform.IPHONE


def test_iphone_thresholds_in_the_cooldown_are_dropped_not_queued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    phone = iphone(anki)
    phone.send("usage", used_s=10)
    anki.mw.taskman.run_pending()
    phone.send("usage", used_s=30)  # within the 30 s cooldown
    phone.send("usage", used_s=30)  # a duplicate
    anki.wait(40)
    assert len(usage_tooltips(anki)) == 1  # never delivered later
    phone.send("usage", used_s=60)
    anki.mw.taskman.run_pending()
    assert len(usage_tooltips(anki)) == 2


def test_an_iphone_threshold_during_an_open_incident_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    phone = iphone(anki)
    anki.switch_away()
    anki.wait(6)
    assert len(anki.tooltips) == 0  # Anki is in the background: the message is held
    phone.send("usage", used_s=10)
    anki.wait(1)
    anki.come_back()
    texts = [t.html for t in anki.tooltips]
    assert not any("this session" in t.lower() for t in texts)


def test_a_threshold_from_before_a_break_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    phone = iphone(anki)
    phone.send("usage", used_s=10)
    addon.start_break(60)
    anki.mw.taskman.run_pending()
    assert usage_tooltips(anki) == []


# -- Analytics -----------------------------------------------------------------------------------


def _rows(anki: FakeAnki) -> list[Any]:
    found = folder(anki)
    return [] if found is None else AnalyticsStore(found / ANALYTICS_FILE).sessions(ALL)


def test_phone_metrics_are_recorded_separately(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    phone = android(anki)
    anki.wait(10)
    phone.send("distraction")
    anki.wait(20)
    phone.send("cleared")
    anki.wait(10)
    anki.move_to_state("overview")
    (row,) = _rows(anki)
    assert row.distracted_by_kind[PHONE] == 20
    assert row.episodes[PHONE] == 1
    assert row.phone_monitored_seconds == row.total_seconds
    assert row.phone_thresholds == 0
    assert sum(row.seconds.values()) == row.total_seconds  # nothing double-counted
    assert row.seconds[Category.DISTRACTED] == 20


def test_returning_to_anki_keeps_counting_the_phone_episode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    phone = android(anki)
    phone.send("distraction")
    anki.wait(5)
    anki.switch_away()
    anki.wait(10)
    anki.come_back()
    anki.wait(10)  # back in Anki, but the picked app is still open on the phone
    tracker = addon.active_controller().tracker  # type: ignore[union-attr]
    assert tracker.external_active(PHONE)
    phone.send("cleared")
    anki.wait(5)
    anki.move_to_state("overview")
    (row,) = _rows(anki)
    assert row.episodes[PHONE] == 1
    assert row.incidents == 1
    assert row.seconds[Category.DISTRACTED] == 25  # never counted as focus
    assert sum(row.seconds.values()) == row.total_seconds


def test_a_settings_restart_after_returning_doesnt_count_the_phone_episode_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    phone = android(anki)
    phone.send("distraction")
    anki.wait(5)
    anki.switch_away()
    anki.wait(10)
    anki.come_back()
    anki.wait(2)
    anki.mw.addonManager.save_config_in_editor(
        MODULE, {**CONFIG, "analytics_enabled": True, "inactivity_threshold_seconds": 90}
    )
    anki.wait(10)
    phone.send("cleared")
    anki.wait(5)
    anki.move_to_state("overview")
    (row,) = _rows(anki)
    assert row.episodes[PHONE] == 1
    assert row.incidents == 1


def test_iphone_thresholds_are_counts_not_durations(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    phone = iphone(anki)
    phone.send("usage", used_s=10)
    anki.wait(40)
    phone.send("usage", used_s=60)
    anki.wait(5)
    anki.move_to_state("overview")
    (row,) = _rows(anki)
    assert row.phone_thresholds == 2
    assert row.phone_max_used_seconds == 60
    assert row.phone_nudges == 2
    assert row.interventions == 0  # nudges are counted on their own
    assert row.distracted_by_kind[PHONE] == 0
    assert row.phone_monitored_seconds == 0  # an iPhone can't confirm it's watching
    assert row.seconds[Category.DISTRACTED] == 0


def test_with_analytics_off_nothing_is_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    phone = android(anki)
    phone.send("distraction")
    anki.wait(5)
    anki.move_to_state("overview")
    found = folder(anki)
    assert found is not None  # only the pairing key lives there
    assert sorted(p.name for p in found.iterdir()) == [COMPANION_FILE]


# -- Privacy -------------------------------------------------------------------------------------


def test_logs_hold_no_keys_codes_or_addresses(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    addon.begin_companion_pairing()
    offer = service().status().offer
    assert offer is not None
    secrets = [offer.to_uri(), offer.manual_code(), offer.offer_id]
    addon.cancel_companion_pairing()
    phone = android(anki)
    phone.send("distraction")
    anki.wait(3)
    assert phone.session is not None
    secrets.append(phone.session)
    for secret in secrets:
        assert secret not in log.text
    assert LAN_ADDRESS not in log.text
