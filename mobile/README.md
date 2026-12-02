# Mobile companion apps (future)

Reserved for the Android and iOS companion apps planned for
[Phase 6](../docs/ROADMAP.md). Nothing is implemented yet.

Constraints any implementation must follow:

- Send only minimal, content-free events (event type and timestamp) to the
  desktop add-on.
- Use the local network after explicit pairing, with no mandatory cloud
  service.
- Follow the [privacy guarantees](../docs/PRIVACY.md).

Expected layout once work starts: `mobile/android/`, `mobile/ios/` and a
versioned protocol spec in `docs/`.
