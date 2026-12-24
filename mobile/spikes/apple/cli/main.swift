// Phase 6B spike: macOS command-line client (same Network.framework code as the iOS app).
//
//   swiftc -O ../Shared/*.swift main.swift -o companion-cli
//   ./companion-cli <pairing URI> [variant]          # the interop script
//   ./companion-cli --probe <pairing URI> [variant]  # one pairing handshake only

import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
var args = Array(CommandLine.arguments.dropFirst())
let probe = args.first == "--probe"
if probe { args.removeFirst() }
guard let uri = args.first else {
    print("usage: companion-cli [--probe] <ankibully://pair?...> [variant]")
    exit(2)
}
let variant = args.count > 1 ? TlsVariant(rawValue: args[1]) ?? .defaults : .defaults

if probe {
    do {
        let ticket = try Ticket.parse(uri)
        let link = Link(host: ticket.host, port: ticket.port, identity: ticket.offer,
                        psk: tlsPSK(ticket.secret), variant: variant)
        try link.open()
        print("PROBE \(variant.rawValue): connected \(link.version) \(link.cipher)")
        link.close()
    } catch {
        print("PROBE \(variant.rawValue): failed \(error)")
    }
    exit(0)
}

let ok = InteropScript(uri: uri, variant: variant) { print($0) }.run()
exit(ok ? 0 : 1)
