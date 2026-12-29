// Anki Bully companion: diagnostics that can't leak anything.
//
// The only logging API takes a fixed event and, at most, a small number. There is no
// way to pass a string, so pairing codes, keys, device identifiers, addresses, session
// tokens and app selections can't reach the system log. (Tested.)

import Foundation
import os

public enum LogEvent: String, CaseIterable {
    case paired, pairingFailed, pairingCancelled, unpaired, unpairNotDelivered
    case monitoringStarted, monitoringStopped, monitoringEnded, monitoringStartFailed
    case blockStarted, blockStopped, blockEnded, blockStartFailed, shieldsLiftedOrphaned
    case thresholdReached, thresholdDelivered, thresholdDropped, thresholdIgnored
    case statusDelivered, statusNotDelivered
    case authorizationApproved, authorizationDenied, authorizationFailed, authorizationLost
    case reconciled
}

public enum Log {
    private static let logger = Logger(subsystem: "ankibully.companion", category: "companion")

    /// `value` is a count, a threshold in seconds, or a fixed outcome code; never an identifier.
    public static func event(_ event: LogEvent, _ value: Int? = nil) {
        if let value {
            logger.info("\(event.rawValue, privacy: .public) \(value, privacy: .public)")
        } else {
            logger.info("\(event.rawValue, privacy: .public)")
        }
    }
}
