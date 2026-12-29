# Mobile companion apps

- **iPhone app (Phase 7):** [`ios/`](ios/), a SwiftUI app and DeviceActivity
  monitor extension for the desktop companion; development only, not
  distributed. See [ios/README.md](ios/README.md).
- **Android:** deferred indefinitely ([roadmap](../docs/ROADMAP.md)); the
  desktop's Android support from 6C stays, but no Android app is planned yet.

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

- Send only minimal, content-free events (on iPhone: a cumulative-use
  threshold in seconds; a monitoring status from a fixed list). Never app
  names, identifiers, URLs or content.
- Monitor only in a bounded schedule the user starts during an active
  review session; never extended by the desktop.
- Use the local network after explicit pairing, with no cloud service.
- Follow the [privacy guarantees](../docs/PRIVACY.md).

