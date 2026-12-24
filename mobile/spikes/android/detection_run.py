"""Phase 6B: scripted Android detection measurements over adb (development only).

    ADB=/path/to/adb python detection_run.py <adb serial> <out dir>

Runs ``mobile/prototype/spike_server.py`` on 127.0.0.1 (the emulator reaches it
at 10.0.2.2), pairs the spike app, arms monitoring with Settings as the only
selected app and a 10 s grace period, then drives the phone with adb and
measures, on this computer's clock, how long each signal takes to reach the
desktop. Every step's outcome is written to ``<out>/results.json``.

What adb can drive here: app switches, screen off/on, usage access
(``appops``), Wi-Fi/data off/on, Doze (``deviceidle force-idle``), killing the
app. On an emulator these are realistic for the app's logic and Android's
policies, not for radio behaviour or battery drain (see the report).
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = "dev.ankibully.spike"
SELECTED = "com.android.settings"
SELECTED_ACTIVITY = "com.android.settings/.Settings"
OTHER_ACTIVITY = "com.google.android.deskclock/com.android.deskclock.DeskClock"
GRACE = 10
PORT = 47820


class Run:
    def __init__(self, serial: str, out: Path) -> None:
        self.serial, self.out = serial, out
        self.adb_tool = os.environ.get("ADB", "adb")
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.all_events: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []
        self.server: subprocess.Popen[str] | None = None

    # -- helpers ---------------------------------------------------------------------

    def adb(self, *args: str) -> str:
        done = subprocess.run(
            [self.adb_tool, "-s", self.serial, *args], capture_output=True, text=True, timeout=60
        )
        return done.stdout

    def shell(self, command: str) -> str:
        return self.adb("shell", command)

    def start_server(self) -> None:
        self.server = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "mobile/prototype/spike_server.py"),
                "--host",
                "127.0.0.1",
                "--port",
                str(PORT),
                "--auto-confirm",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        log = (self.out / "server.jsonl").open("a")

        def read(proc: subprocess.Popen[str]) -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                log.write(line)
                log.flush()
                event = json.loads(line)
                self.all_events.append(event)
                self.events.put(event)

        threading.Thread(target=read, args=(self.server,), daemon=True).start()
        self.wait_event(lambda e: e["event"] == "ready", 10)

    def command(self, text: str) -> None:
        assert self.server is not None
        assert self.server.stdin is not None
        self.server.stdin.write(text + "\n")
        self.server.stdin.flush()

    def drain(self) -> None:
        while not self.events.empty():
            self.events.get_nowait()

    def wait_event(self, match: Any, timeout: float) -> dict[str, Any] | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                event = self.events.get(timeout=0.2)
            except queue.Empty:
                continue
            if match(event):
                return event
        return None

    def wait_signal(
        self, kind: str, timeout: float, reason: str | None = None
    ) -> dict[str, Any] | None:
        return self.wait_event(
            lambda e: (
                e["event"] == "signal"
                and e["kind"] == kind
                and (reason is None or e.get("reason") == reason)
            ),
            timeout,
        )

    def signals_during(self, seconds: float) -> list[str]:
        """Signals that arrive in the next `seconds` (used to show that nothing arrives)."""
        seen = []
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                event = self.events.get(timeout=0.2)
            except queue.Empty:
                continue
            if event["event"] == "signal":
                seen.append(f"{event['kind']}:{event.get('reason')}")
        return seen

    def record(self, name: str, ok: bool, **data: Any) -> None:
        entry = {"step": name, "ok": ok, **data}
        self.results.append(entry)
        print(("PASS " if ok else "FAIL ") + name + " " + json.dumps(data), flush=True)

    def home(self) -> None:
        self.shell("input keyevent KEYCODE_HOME")

    def wake(self) -> None:
        self.shell("input keyevent KEYCODE_WAKEUP")
        time.sleep(0.5)
        self.shell("wm dismiss-keyguard")

    def cpu_ticks(self) -> int:
        pid = self.shell(f"pidof {PACKAGE}").strip()
        if not pid:
            return -1
        fields = self.shell(f"cat /proc/{pid}/stat").split(")")[-1].split()
        return int(fields[11]) + int(fields[12])  # utime + stime (after the name)

    def service_running(self) -> bool:
        return "MonitorService" in self.shell(f"dumpsys activity services {PACKAGE}")

    def arm(self) -> None:
        self.shell(
            f"am start --activity-clear-top --activity-single-top -n {PACKAGE}/.MainActivity "
            f"--ez arm true "
            f"--es select {SELECTED} --es grace {GRACE}"
        )

    # -- the run ---------------------------------------------------------------------

    def steps_on_the_phone(self) -> None:
        # Detection latency (selected app, grace 10 s).
        latencies, clear_latencies = [], []
        for _i in range(3):
            self.drain()
            t0 = time.time()
            self.shell(f"am start -n {SELECTED_ACTIVITY}")
            hit = self.wait_signal("phone_distraction", GRACE + 15)
            if hit:
                latencies.append(round(hit["t"] - t0 - GRACE, 3))
            time.sleep(1)
            t1 = time.time()
            self.home()
            cleared = self.wait_signal("phone_cleared", 10)
            if cleared:
                clear_latencies.append(round(cleared["t"] - t1, 3))
            time.sleep(2)
        self.record(
            "selected app for 10 s+ -> distraction",
            len(latencies) == 3,
            seconds_after_grace=latencies,
        )
        self.record("leaving it -> cleared", len(clear_latencies) == 3, seconds=clear_latencies)

        # No false positives: short visits and apps that aren't selected.
        self.drain()
        self.shell(f"am start -n {SELECTED_ACTIVITY}")
        time.sleep(GRACE - 4)
        self.home()
        short = self.signals_during(GRACE + 4)
        self.record(
            "selected app for 6 s (under the grace period) -> nothing", not short, signals=short
        )
        self.shell(f"am start -n {OTHER_ACTIVITY}")
        other = self.signals_during(GRACE + 10)
        self.home()
        self.record("an app that isn't selected for 20 s -> nothing", not other, signals=other)
        time.sleep(1)

        # Screen off while distracted: cleared (screen_off) then dormant; screen on: active.
        self.drain()
        self.shell(f"am start -n {SELECTED_ACTIVITY}")
        self.wait_signal("phone_distraction", GRACE + 15)
        t0 = time.time()
        self.shell("input keyevent KEYCODE_SLEEP")
        cleared = self.wait_signal("phone_cleared", 10, reason="screen_off")
        dormant = self.wait_signal("monitoring_dormant", 10)
        self.record(
            "screen off during phone use -> cleared + dormant",
            cleared is not None and dormant is not None,
            seconds=round(dormant["t"] - t0, 3) if dormant else None,
        )
        self.wake()
        t0 = time.time()
        back = self.wait_signal("monitoring_active", 10)
        self.record(
            "screen on -> active",
            back is not None,
            seconds=round(back["t"] - t0, 3) if back else None,
        )
        self.home()
        time.sleep(1)

        # Usage access withdrawn and restored.
        self.drain()
        t0 = time.time()
        self.shell(f"appops set {PACKAGE} GET_USAGE_STATS deny")
        revoked = self.wait_signal("monitoring_unavailable", 10, reason="permission_revoked")
        self.record(
            "usage access withdrawn -> unavailable (permission_revoked)",
            revoked is not None,
            seconds=round(revoked["t"] - t0, 3) if revoked else None,
        )
        self.shell(f"appops set {PACKAGE} GET_USAGE_STATS allow")
        self.record(
            "usage access restored -> active", self.wait_signal("monitoring_active", 10) is not None
        )

        # CPU while monitoring, screen on, nothing happening (60 s).
        before, t0 = self.cpu_ticks(), time.time()
        time.sleep(60)
        after, t1 = self.cpu_ticks(), time.time()
        tick_hz = 100
        cpu = (after - before) / tick_hz / (t1 - t0) * 100 if before >= 0 else None
        self.record(
            "CPU while monitoring (screen on, idle, 60 s)",
            cpu is not None,
            cpu_percent_of_one_core=round(cpu, 3) if cpu is not None else None,
        )

        # Doze: screen off, unplugged, forced idle for 150 s.
        self.drain()
        self.shell("input keyevent KEYCODE_SLEEP")
        self.wait_signal("monitoring_dormant", 10)
        self.shell("dumpsys battery unplug")
        state = self.shell("dumpsys deviceidle force-idle").strip()
        t0 = time.time()
        during = self.signals_during(150)
        mon = self.shell(f"run-as {PACKAGE} cat files/monitor.log")
        hb_lines = [
            line for line in mon.splitlines() if "disconnected" in line or "connect" in line
        ]
        self.shell("dumpsys deviceidle unforce")
        self.shell("dumpsys battery reset")
        self.wake()
        restored = self.wait_signal("monitoring_active", 20)
        self.record(
            "Doze (forced idle, 150 s, screen off)",
            True,
            deviceidle=state,
            signals_during=during,
            connection_log_tail=hb_lines[-4:],
            active_after_wake=restored is not None,
            seconds_dozing=round(time.time() - t0, 1),
        )
        self.home()

    def run(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        self.shell(f"am force-stop {PACKAGE}")
        self.shell(f"run-as {PACKAGE} rm -f files/monitor.log files/activity.log")
        self.shell(f"pm clear {PACKAGE}")  # no credential, no selection: a fresh install
        self.shell(f"appops reset {PACKAGE}")  # pm clear keeps app-op grants
        self.shell("dumpsys battery reset")
        self.shell("settings put global stay_on_while_plugged_in 7")
        self.start_server()

        # Usage access is off until the user grants it.
        ops = self.shell(f"appops get {PACKAGE} GET_USAGE_STATS").strip()
        self.record("usage access is not granted at install", "allow" not in ops, appops=ops)
        self.shell(f"appops set {PACKAGE} GET_USAGE_STATS allow")

        # Pair.
        self.command("pair")
        offer = self.wait_event(lambda e: e["event"] == "offer", 5)
        assert offer is not None
        uri = offer["uri"].replace("&h=127.0.0.1", "&h=10.0.2.2")
        self.shell(
            f"am start --activity-clear-top --activity-single-top -n {PACKAGE}/.MainActivity "
            f"--es pair '{uri}'"
        )
        confirm = self.wait_event(lambda e: e["event"] == "confirm", 20)
        self.record("paired", confirm is not None)
        time.sleep(1.5)

        # The desktop can't start monitoring: nothing happens until the user arms it.
        self.command("study")
        self.drain()
        arrived = self.signals_during(8)
        self.record(
            "no monitoring before the user arms it",
            not arrived and not self.service_running(),
            signals=arrived,
        )
        self.arm()
        active = self.wait_signal("monitoring_active", 20)
        self.record("armed from the activity: monitoring active", active is not None)
        self.home()
        time.sleep(2)

        if os.environ.get("ONLY") != "network":  # ONLY=network: just the outage and lease steps
            self.steps_on_the_phone()

        # Network loss: Wi-Fi and data off for 70 s, with phone use while offline.
        self.drain()
        self.shell("svc wifi disable")
        self.shell("svc data disable")
        t0 = time.time()
        time.sleep(3)
        self.shell(f"am start -n {SELECTED_ACTIVITY}")
        lost = self.wait_signal("monitoring_unavailable", 70, reason="link_lost")
        self.record(
            "network off -> desktop says unavailable (link_lost), never 'focused'",
            lost is not None,
            seconds=round(lost["t"] - t0, 1) if lost else None,
        )
        self.home()
        self.shell("svc wifi enable")
        self.shell("svc data enable")
        t1 = time.time()
        back = self.wait_event(lambda e: e["event"] == "handshake" and e["kind"] == "device", 60)
        later = self.signals_during(8)
        self.record(
            "network back -> reconnects; the offline episode arrives and is closed",
            back is not None and any(x.startswith("phone_cleared") for x in later),
            reconnect_seconds=round(back["t"] - t1, 1) if back else None,
            signals=later,
        )

        # Killing the app: no silent restart; the desktop sees the link lost.
        self.drain()
        self.shell(f"am force-stop {PACKAGE}")
        t0 = time.time()
        lost = self.wait_signal("monitoring_unavailable", 70, reason="link_lost")
        time.sleep(5)
        self.record(
            "app force-stopped -> link lost, service not restarted",
            lost is not None and not self.service_running(),
            seconds=round(lost["t"] - t0, 1) if lost else None,
        )

        # Session end stops the service.
        self.arm()
        self.wait_signal("monitoring_active", 20)
        self.home()
        self.command("idle")
        time.sleep(3)
        self.record(
            "session end (idle) -> the phone stops monitoring and its service",
            not self.service_running(),
        )

        # Desktop disappears without a word: the lease runs out on the phone.
        self.command("study")
        self.arm()
        self.wait_signal("monitoring_active", 20)
        self.home()
        assert self.server is not None
        kill_ms = int(self.shell("date +%s%3N").strip())  # the phone's own wall clock
        self.server.kill()
        t0 = time.time()
        expired = None
        while time.time() - t0 < 80:
            for line in self.shell(f"run-as {PACKAGE} cat files/monitor.log").splitlines():
                stamp = line.split(" ", 1)[0]
                if "lease expired" in line and stamp.isdigit() and int(stamp) > kill_ms:
                    expired = (int(stamp) - kill_ms) / 1000
                    break
            if expired is not None:
                break
            time.sleep(2)
        self.record(
            "desktop killed -> phone stops monitoring when the lease runs out",
            expired is not None,
            seconds=round(expired, 1) if expired else None,
        )
        self.shell(
            f"am start --activity-clear-top --activity-single-top -n {PACKAGE}/.MainActivity"
        )
        self.shell(f"am startservice -n {PACKAGE}/.MonitorService -a dev.ankibully.spike.STOP")

        (self.out / "monitor.log").write_text(self.shell(f"run-as {PACKAGE} cat files/monitor.log"))
        (self.out / "results.json").write_text(json.dumps(self.results, indent=1))
        passed = sum(r["ok"] for r in self.results)
        print(f"SUMMARY {passed}/{len(self.results)}", flush=True)


if __name__ == "__main__":
    Run(sys.argv[1], Path(sys.argv[2])).run()
