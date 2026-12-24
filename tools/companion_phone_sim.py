"""A simulated phone for testing the desktop phone companion by hand (development only).

There's no phone app yet (Phases 7-8). This stands in for one, using the same
simulated phone as the automated tests (``tests/companion_phone.py``): it
pairs with Anki Bully, reconnects whenever the desktop listens, and sends
synthetic events you type. It reads nothing from your phone or computer.

It needs Python 3.13 for TLS-PSK (as bundled with Anki 25.07+), run from the
repository root::

    uv run -p 3.13 --no-project python tools/companion_phone_sim.py --android
    uv run -p 3.13 --no-project python tools/companion_phone_sim.py --iphone

Then type ``help``. Never part of the add-on package.
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from anki_bully.core.companion_protocol import UNAVAILABLE_REASONS
from tests.companion_phone import (
    ANDROID_CAPS,
    IPHONE_CAPS,
    SimulatedPhone,
    manual_ticket,
    parse_uri,
)

HELP = """\
pair <ankibully://pair?...>        pair with a link copied from the pairing window
code <code> <address>              pair with the typed code and address the window shows
                                   (e.g. code ABCD-EFGH-... 192.168.1.20:47800)
pick                               Android: a picked app came to the front (after its grace period)
drop                               Android: it left the front ("cleared")
usage <seconds>                    iPhone: picked apps reached this cumulative total this session
dormant | active                   report the screen off / monitoring again
unavailable [reason]               report monitoring unavailable (e.g. permission_revoked)
unpair                             ask the desktop to forget this phone
offline | online                   stop / resume connecting (like losing Wi-Fi)
state                              show what the phone knows
quit"""

REASONS = UNAVAILABLE_REASONS


class Runner:
    def __init__(self, phone: SimulatedPhone) -> None:
        self.phone = phone
        self.online = True
        self.connected = False
        self.running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        last_beat = 0.0
        inbox: queue.Queue[object] | None = None
        while self.running:
            if not self.connected:
                if self.online and self.phone.credential is not None:
                    try:
                        self.phone.connect()
                    except OSError:
                        time.sleep(2)  # the desktop isn't listening (not studying or pairing)
                        continue
                    inbox = self.phone.received  # type: ignore[assignment]
                    self.connected = True
                    _say("connected")
                else:
                    time.sleep(0.5)
                continue
            assert inbox is not None
            if not self.online:
                self.phone.drop_connection()
                self.connected = False
                _say("went offline")
                continue
            try:
                msg = inbox.get(timeout=1)
            except queue.Empty:
                if time.monotonic() - last_beat > 10:
                    self.phone.heartbeat()
                    last_beat = time.monotonic()
                continue
            if msg is None:
                self.phone.drop_connection()
                self.connected = False
                _say("disconnected (the desktop closed the connection)")
                time.sleep(2)
            elif getattr(msg, "type", "") == "study":
                state = self.phone.study_state
                _say(
                    f"desktop says: {state}"
                    + (" (monitoring allowed)" if state == "studying" else "")
                )
            elif getattr(msg, "type", "") == "bye":
                _say(f"desktop says bye: {msg['reason']}")  # type: ignore[index]

    def command(self, line: str) -> bool:
        words = line.split()
        if not words:
            return True
        name, args = words[0].lower(), words[1:]
        phone = self.phone
        if name in ("quit", "exit"):
            self.running = False
            phone.close()
            return False
        if name == "help":
            print(HELP)
        elif name == "pair" and len(args) == 1:
            self._pair(lambda: parse_uri(args[0]))
        elif name == "code" and len(args) == 2:
            self._pair(lambda: _manual(args[0], args[1]))
        elif name in ("pick", "drop") and not args:
            sent = phone.pick_up() if name == "pick" else phone.put_down()
            _say("sent" if sent else "not sent: the desktop isn't in a study session")
        elif name == "usage" and len(args) == 1 and args[0].isdigit():
            sent = phone.usage(int(args[0]))
            _say("sent" if sent else "not sent: the desktop isn't in a study session")
        elif name in ("dormant", "active") and not args:
            phone.report_status(name)
            _say("sent")
        elif name == "unavailable" and len(args) <= 1:
            reason = args[0] if args else "permission_revoked"
            if reason not in REASONS:
                _say("reason must be one of: " + ", ".join(REASONS))
            else:
                phone.report_status("unavailable", reason)
                _say("sent")
        elif name == "unpair" and not args:
            phone.unpair()
            _say("sent")
        elif name in ("offline", "online") and not args:
            self.online = name == "online"
            _say(name)
        elif name == "state" and not args:
            _say(
                f"paired={phone.credential is not None} connected={self.connected} "
                f"study={phone.study_state} monitoring_allowed={phone.monitoring_allowed()} "
                f"unacknowledged={phone.unacked()}"
            )
        else:
            _say("unknown command; type help")
        return True

    def _pair(self, ticket_of: object) -> None:
        try:
            ticket = ticket_of()  # type: ignore[operator]
        except (AssertionError, KeyError, ValueError):
            _say("that isn't a valid pairing link or code")
            return
        _say("pairing… compare the code on the desktop:")
        result: list[bool] = []
        worker = threading.Thread(target=lambda: result.append(self.phone.pair(ticket, wait=65)))
        worker.start()
        while worker.is_alive() and self.phone.shown_code is None:
            time.sleep(0.05)
        if self.phone.shown_code:
            _say(f"code on this phone: {self.phone.shown_code}")
        worker.join()
        _say("paired" if result and result[0] else "pairing refused or failed")


def _manual(code: str, address: str):  # type: ignore[no-untyped-def]
    host, _, port = address.rpartition(":")
    return manual_ticket(code, host.strip("[]"), int(port))


def _say(text: str) -> None:
    print(f"[phone] {text}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    kind = parser.add_mutually_exclusive_group(required=True)
    kind.add_argument("--android", action="store_true", help="report phone-use episodes")
    kind.add_argument("--iphone", action="store_true", help="report cumulative usage totals")
    options = parser.parse_args()
    phone = SimulatedPhone(ANDROID_CAPS if options.android else IPHONE_CAPS)
    runner = Runner(phone)
    print("Simulated", "Android" if options.android else "iPhone", "companion. Type help.")
    while True:
        try:
            line = input("> ")
        except (EOFError, KeyboardInterrupt):
            line = "quit"
        if not runner.command(line):
            return 0


if __name__ == "__main__":
    sys.exit(main())
