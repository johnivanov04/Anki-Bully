# Mobile companion apps (future)

Reserved for the Android and iOS companion apps planned for
[Phases 6–8](../docs/ROADMAP.md). No app exists yet.

- **Design and feasibility:** [docs/MOBILE.md](../docs/MOBILE.md) (Phase 6A):
  Android and iOS findings, transport, pairing, protocol v1, threat model,
  privacy contract, and desktop integration plan.
- **Prototype:** [`prototype/`](prototype/) is a development-only,
  standard-library simulator of the desktop ↔ phone link with synthetic
  events. It isn't part of the add-on and is never packaged.
- **Device spikes (Phase 6B):** [`spikes/`](spikes/) holds throwaway native
  clients (Swift, Kotlin) and drivers; results in
  [docs/MOBILE-6B.md](../docs/MOBILE-6B.md).

Constraints any implementation must follow:

- Send only minimal, content-free events (a phone-use episode started or
  ended, with a relative time, and a monitoring status from a fixed list).
  Never app names, identifiers, URLs or content.
- Monitor only while the desktop reports an active study session.
- Use the local network after explicit pairing, with no cloud service.
- Follow the [privacy guarantees](../docs/PRIVACY.md).

Expected layout once app work starts: `mobile/android/` and `mobile/ios/`.
