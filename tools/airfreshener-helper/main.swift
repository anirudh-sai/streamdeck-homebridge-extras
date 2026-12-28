// Local HTTP -> Bluetooth bridge for the Godrej Aer Smart Matic.
//   GET  /status  last result, battery and timer as last read; no Bluetooth traffic
//   POST /check   read the battery and timer now, no spray
//   POST /refill  tell the unit a new refill is in (its spray count starts again), no spray
//   POST /spray   spray once; 200 only when the unit acknowledges it
// POSTs need the header "X-Air-Freshener: 1", which a web page can only send after a preflight:
// that is answered only for a local page (the Stream Deck plugin: Origin null or file://).
import CoreBluetooth
import Foundation
import Network

let port: NWEndpoint.Port = 8766
let serviceID = CBUUID(string: "6E400000-B5A3-F393-E0A9-E50E24DCCA9E")
let ackID = CBUUID(string: "6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
let commandID = CBUUID(string: "6E400003-B5A3-F393-E0A9-E50E24DCCA9E")
let sprayCommand = Data([0xbf, 0x62, 0x6d, 0x54, 0x18, 0x68, 0x62, 0x6d, 0x4e, 0x18, 0x9a, 0x62, 0x72, 0x49, 0x00, 0xff])
let refillCommand = Data([0xbf, 0x62, 0x6d, 0x54, 0x18, 0x69, 0x62, 0x6d, 0x4e, 0x18, 0x9b, 0x62, 0x72, 0x52, 0xf5, 0xff]) // 105 {rR: true}
let statusCommand = Data([0xbf, 0x62, 0x6d, 0x54, 0x18, 0x6b, 0x62, 0x6d, 0x4e, 0x18, 0x9d, 0xff]) // read only

func log(_ s: String) { print("\(ISO8601DateFormatter().string(from: Date())) \(s)"); fflush(stdout) }

/// One CBOR value of the kinds the unit sends. nil from parse: not complete (or not CBOR).
struct CBOR {
    private let bytes: [UInt8]
    private var at = 0
    private struct Stop: Error {}
    private enum End { case end }

    static func parse(_ data: Data) -> [String: Any]? {
        var c = CBOR(bytes: [UInt8](data))
        return (try? c.value(0)) as? [String: Any]
    }
    private init(bytes: [UInt8]) { self.bytes = bytes }

    private mutating func take(_ n: Int) throws -> ArraySlice<UInt8> {
        guard n >= 0, n <= bytes.count - at else { throw Stop() }
        defer { at += n }
        return bytes[at..<at + n]
    }
    private mutating func value(_ depth: Int) throws -> Any {
        guard depth < 8 else { throw Stop() }
        let head = try take(1).first!
        let major = head >> 5, info = Int(head & 31)
        if major == 7 { return info == 31 ? End.end : info == 21 }
        var n = info
        if info >= 24 && info < 27 { n = try take(1 << (info - 24)).reduce(0) { $0 << 8 | Int($1) } }
        else if info == 31 && (major == 4 || major == 5) { n = -1 }
        else if info >= 27 { throw Stop() }
        switch major {
        case 0: return n
        case 1: return -1 - n
        case 2: return Data(try take(n))
        case 3: return String(decoding: try take(n), as: UTF8.self)
        case 4, 5:
            var items: [Any] = []
            let want = n < 0 ? Int.max : n * (major == 5 ? 2 : 1)
            while items.count < want {
                let v = try value(depth + 1)
                if v is End { break }
                items.append(v)
            }
            if major == 4 { return items }
            var map: [String: Any] = [:]
            for p in stride(from: 0, to: items.count - 1, by: 2) { if let key = items[p] as? String { map[key] = items[p + 1] } }
            return map
        default: throw Stop()
        }
    }
}

/// The unit's timer interval in minutes by its status code; any other code: off.
let timerMinutes = [112: 10, 121: 10, 131: 10, 113: 20, 122: 20, 132: 20, 114: 40, 123: 40, 133: 40]

/// The sprays counted since the refill was reset: every number in the status's sC, however nested.
func sprayCount(_ v: Any?) -> Int {
    if let n = v as? Int { return n }
    if let a = v as? [Any] { return a.reduce(0) { $0 + sprayCount($1) } }
    if let m = v as? [String: Any] { return m.values.reduce(0) { $0 + sprayCount($1) } }
    return 0
}

final class Freshener: NSObject, CBCentralManagerDelegate, CBPeripheralDelegate {
    typealias Done = (Int, String) -> Void
    enum Job: String { case check, spray, refill }
    private enum Phase { case idle, connecting, sending, reading }
    private var central: CBCentralManager!
    private var peripheral: CBPeripheral?
    private var command: CBCharacteristic?
    private var done: Done?
    private var phase = Phase.idle
    private var want = Job.check
    private var buffer = Data()
    private var job = 0
    private(set) var last = "none"
    /// batteryMv, timerMin (0: off), sprays (since the refill was reset) and readAt (epoch seconds), as last read; kept over a restart.
    private(set) var device = UserDefaults.standard.dictionary(forKey: "device") ?? [:]

    override init() { super.init(); central = CBCentralManager(delegate: self, queue: .main) }

    var bluetooth: String {
        switch central.state {
        case .poweredOn: return "on"
        case .poweredOff: return "off"
        case .unauthorized: return "not allowed"
        default: return "not ready"
        }
    }

    func run(_ want: Job, done: @escaping Done) {
        guard phase == .idle else { return done(409, "busy") }
        guard central.state == .poweredOn else { return done(503, "bluetooth \(bluetooth)") }
        self.done = done; self.want = want; phase = .connecting; command = nil; buffer = Data(); job += 1
        after(18) { $0.finish(504, $0.phase == .sending ? "sent, but no acknowledgement" : "could not reach the freshener") }
        if let s = UserDefaults.standard.string(forKey: "peripheral"), let u = UUID(uuidString: s),
           let p = central.retrievePeripherals(withIdentifiers: [u]).first {
            connect(p)
        } else {
            central.scanForPeripherals(withServices: nil)
        }
    }

    /// Runs later, unless this job is over by then.
    private func after(_ seconds: Double, _ body: @escaping (Freshener) -> Void) {
        let id = job
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [weak self] in
            if let self, self.job == id, self.phase != .idle { body(self) }
        }
    }

    private func connect(_ p: CBPeripheral) { peripheral = p; p.delegate = self; central.connect(p) }

    private func answer(_ code: Int, _ text: String) {
        guard let d = done else { return }
        done = nil
        last = "\(ISO8601DateFormatter().string(from: Date())) \(want.rawValue): \(text)"
        log("\(code) \(want.rawValue): \(text)")
        d(code, text)
    }

    private func finish(_ code: Int, _ text: String) {
        guard phase != .idle else { return }
        // Not reached: scan by name next time, in case its ID changed.
        if phase == .connecting && code != 503 { UserDefaults.standard.removeObject(forKey: "peripheral") }
        phase = .idle
        let p = peripheral
        peripheral = nil; command = nil
        if central.state == .poweredOn {
            central.stopScan()
            if let p { central.cancelPeripheralConnection(p) }
        }
        answer(code, text)
    }

    /// Asks for the battery and timer (read only), after a spray or for a check.
    private func readDevice() {
        guard let p = peripheral, let cmd = command else { return }
        phase = .reading; buffer = Data()
        p.writeValue(statusCommand, for: cmd, type: .withoutResponse)
        after(6) { if $0.phase == .reading { $0.finish(504, "no status from the freshener") } }
    }

    func centralManagerDidUpdateState(_ c: CBCentralManager) {
        log("bluetooth \(bluetooth)")
        if c.state != .poweredOn { finish(503, "\(phase == .sending ? "sent, but " : "")bluetooth \(bluetooth)") }
    }
    func centralManager(_ c: CBCentralManager, didDiscover p: CBPeripheral, advertisementData a: [String: Any], rssi: NSNumber) {
        let name = a[CBAdvertisementDataLocalNameKey] as? String ?? p.name
        guard name == "Smart Matic", phase == .connecting, peripheral == nil else { return }
        c.stopScan(); connect(p)
    }
    func centralManager(_ c: CBCentralManager, didConnect p: CBPeripheral) {
        guard p === peripheral else { return }
        p.discoverServices([serviceID])
    }
    func centralManager(_ c: CBCentralManager, didFailToConnect p: CBPeripheral, error: Error?) {
        if p === peripheral { finish(502, "connection failed") }
    }
    func centralManager(_ c: CBCentralManager, didDisconnectPeripheral p: CBPeripheral, error: Error?) {
        if p === peripheral { finish(502, phase == .sending ? "sent, but disconnected before acknowledgement" : "disconnected") }
    }
    func peripheral(_ p: CBPeripheral, didDiscoverServices error: Error?) {
        guard p === peripheral else { return }
        guard let s = p.services?.first(where: { $0.uuid == serviceID }) else { return finish(502, "service not found") }
        p.discoverCharacteristics([ackID, commandID], for: s)
    }
    func peripheral(_ p: CBPeripheral, didDiscoverCharacteristicsFor s: CBService, error: Error?) {
        guard p === peripheral else { return }
        guard let cmd = s.characteristics?.first(where: { $0.uuid == commandID }),
              let ack = s.characteristics?.first(where: { $0.uuid == ackID }) else { return finish(502, "characteristic not found") }
        UserDefaults.standard.set(p.identifier.uuidString, forKey: "peripheral")
        command = cmd
        p.setNotifyValue(true, for: ack)
    }
    // The unit reports an error for this subscription but still notifies, so send either way.
    func peripheral(_ p: CBPeripheral, didUpdateNotificationStateFor ch: CBCharacteristic, error: Error?) {
        guard p === peripheral, ch.uuid == ackID, phase == .connecting, let cmd = command else { return }
        guard want != .check else { return readDevice() }
        phase = .sending // never re-sent within a job: one request is at most one spray
        p.writeValue(want == .spray ? sprayCommand : refillCommand, for: cmd, type: .withoutResponse)
    }
    func peripheral(_ p: CBPeripheral, didUpdateValueFor ch: CBCharacteristic, error: Error?) {
        guard p === peripheral, ch.uuid == ackID, let v = ch.value else { return }
        // A reply may come in several parts.
        buffer.append(v)
        guard let m = CBOR.parse(buffer) else { if buffer.count > 512 { buffer = Data() }; return }
        buffer = Data()
        if phase == .sending, m["mT"] as? Int == (want == .spray ? 154 : 155) {
            guard m["ack"] as? Int == 200 else { return finish(502, "refused by the freshener") }
            answer(200, want == .spray ? "sprayed" : "refill reset")
            readDevice()
        } else if phase == .reading, m["mT"] as? Int == 157 {
            if let mv = m["bV"] as? Int {
                device = ["batteryMv": mv, "timerMin": timerMinutes[m["cS"] as? Int ?? 0] ?? 0, "readAt": Date().timeIntervalSince1970]
                if let count = m["sC"] { device["sprays"] = sprayCount(count) }
                UserDefaults.standard.set(device, forKey: "device")
                log("battery \(mv) mV, timer \(device["timerMin"]!) min, \(device["sprays"] ?? "?") sprays on this refill")
            }
            finish(200, "reachable")
        }
    }
}

let freshener = Freshener()

func reply(_ c: NWConnection, _ code: Int, _ obj: [String: Any]) {
    let body = try! JSONSerialization.data(withJSONObject: obj, options: .sortedKeys)
    let head = "HTTP/1.1 \(code) \(code == 200 ? "OK" : "Error")\r\nContent-Type: application/json\r\nContent-Length: \(body.count)\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n"
    c.send(content: Data(head.utf8) + body, completion: .contentProcessed { _ in c.cancel() })
}

func receive(_ c: NWConnection, _ buffer: Data) {
    c.receive(minimumIncompleteLength: 1, maximumLength: 8192) { data, _, ended, error in
        let all = buffer + (data ?? Data())
        guard let end = all.range(of: Data("\r\n\r\n".utf8)) else {
            if ended || error != nil || all.count > 16384 { c.cancel() } else { receive(c, all) }
            return
        }
        let lines = String(decoding: all[..<end.lowerBound], as: UTF8.self).lowercased().components(separatedBy: "\r\n")
        let request = lines[0].split(separator: " ").prefix(2).joined(separator: " ")
        let allowed = lines.contains { $0.replacingOccurrences(of: " ", with: "") == "x-air-freshener:1" }
        switch request {
        case "options /spray", "options /check", "options /refill":
            let origin = lines.first { $0.hasPrefix("origin:") }?.dropFirst(7).trimmingCharacters(in: .whitespaces) ?? ""
            guard origin == "null" || origin.hasPrefix("file://") else { return reply(c, 403, ["error": "origin not allowed"]) }
            let head = "HTTP/1.1 204 No Content\r\nAccess-Control-Allow-Origin: *\r\nAccess-Control-Allow-Methods: POST\r\nAccess-Control-Allow-Headers: X-Air-Freshener\r\nAccess-Control-Allow-Private-Network: true\r\nConnection: close\r\n\r\n"
            c.send(content: Data(head.utf8), completion: .contentProcessed { _ in c.cancel() })
        case "get /status": reply(c, 200, ["bluetooth": freshener.bluetooth, "last": freshener.last, "device": freshener.device])
        case "post /spray", "post /check", "post /refill":
            guard allowed else { return reply(c, 403, ["error": "missing header"]) }
            freshener.run(Freshener.Job(rawValue: String(request.dropFirst(6)))!) { code, text in reply(c, code, ["result": text]) }
        default: reply(c, 404, ["error": "not found"])
        }
    }
}

let params = NWParameters.tcp
params.allowLocalEndpointReuse = true
params.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: port)
let listener = try NWListener(using: params)
listener.newConnectionHandler = { c in c.start(queue: .main); receive(c, Data()) }
listener.stateUpdateHandler = { s in
    log("listener \(s)")
    if case .failed = s { exit(1) }
}
listener.start(queue: .main)
RunLoop.main.run()
