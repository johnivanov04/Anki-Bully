# Companion link prototype (Phases 6A–6B, development only)

An isolated simulator of the desktop ↔ phone link designed in
[docs/MOBILE.md](../../docs/MOBILE.md). It isn't part of the add-on, is never
packaged (`tools/package_addon.py` ships only `anki_bully/`), and uses no
phone APIs: the "phone" produces synthetic events.

Standard library only. It needs **Python 3.13+**, for the `ssl` module's
PSK callbacks; Anki 25.07+ bundles 3.13.

```bash
# tests (111): protocol, pairing, hub (fake clock), TLS, end to end over loopback
uv run -p 3.13 --no-project --with pytest pytest mobile/prototype

# the same inside Anki's own environment, where aqt's truststore patching applies
<anki-venv>/bin/python -m pytest mobile/prototype

# scripted demo: pairing, session lifecycle, resends, revocation, ...
uv run -p 3.13 --no-project python mobile/prototype/simulate.py

# strict typing (not in the repository-wide mypy run, which targets 3.12)
mypy --strict --python-version 3.13 mobile/prototype/companion_link mobile/prototype/tests mobile/prototype/simulate.py
```

| Module | Role |
|---|---|
| `companion_link/protocol.py` | Frames and strict per-message schemas (no free text possible) |
| `companion_link/pairing.py` | QR offers, HKDF (RFC 5869), confirmation codes, device credentials |
| `companion_link/tls.py` | TLS 1.3 / 1.2 ECDHE PSK through the stdlib, robust to Anki's `ssl` patching |
| `companion_link/hub.py` | The desktop's pure state machine: dedup, timing, session gating, status |
| `companion_link/server.py` | Listener: one owner thread per connection, limits, pairing, revocation |
| `companion_link/phone_sim.py` | Simulated phone: outbox, resend, epochs, session-gated synthetic events |
| `simulate.py` | Prints a transcript of both sides |
| `spike_server.py` | The desktop side for real phone clients (Phase 6B, `mobile/spikes/`) |

Production integration is a separate, reviewed phase (6C in docs/MOBILE.md).
