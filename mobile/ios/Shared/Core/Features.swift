// Anki Bully companion: release-scope switches, fixed at build time.

/// What this build offers. Kept as compile-time constants so that a disabled feature has
/// no path in at runtime (no setting, launch argument or message can turn it on).
public enum Features {
    /// Strict focus: phone-only app blocking. Off in the initial beta (Card Bully 0.4.0),
    /// because blocking clean-up hasn't been verified on a physical iPhone with this app
    /// (mobile/ios/release/TESTFLIGHT.md §4). The code stays, for a later release: build
    /// with the `ANKIBULLY_STRICT_FOCUS` compilation condition to include it. Clean-up of
    /// a block left by an earlier build (Stop, the schedule's end, reconciliation) is
    /// always compiled in.
    #if ANKIBULLY_STRICT_FOCUS
    public static let strictFocus = true
    #else
    public static let strictFocus = false
    #endif
}
