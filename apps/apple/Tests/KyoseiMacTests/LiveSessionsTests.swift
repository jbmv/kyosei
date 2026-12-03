import Foundation
import KyoseiClient
import Network
import Testing

@testable import KyoseiMac

// KYO-1002: the feed reads the live sessions of every project in one request, where it read
// each project's session list in turn every five seconds. These drive the feed against a
// stand-in for `kyo serve` that records the path of every request. The window shows no
// project, so the feed reads nothing but the projects and their live sessions, and never
// the device token saved on this machine.

/// A stand-in for `kyo serve` that answers the projects list, the live sessions route (or
/// 404 for it, as a server older than the route does) and each project's own session list.
private final class LiveServe: @unchecked Sendable {
    private let queue = DispatchQueue(label: "live-serve")
    private let lock = NSLock()
    private var seen: [String] = []
    private var listener: NWListener?
    private var port: NWEndpoint.Port?
    private let routeStatus: Int

    /// `routeStatus` is what `GET /v1/live-sessions` is answered with: 200, 401 or 404.
    init(routeStatus: Int = 200) {
        self.routeStatus = routeStatus
    }

    var requests: [String] { lock.withLock { seen } }
    var base: URL { URL(string: "http://127.0.0.1:\(lock.withLock { port!.rawValue })")! }

    func start() async throws {
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
        let listener = try NWListener(using: parameters)
        listener.newConnectionHandler = { [self] connection in
            connection.start(queue: queue)
            receive(connection, Data())
        }
        let ready = Ready()
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            listener.stateUpdateHandler = { state in
                switch state {
                case .ready, .failed, .cancelled: ready.once { continuation.resume() }
                default: break
                }
            }
            listener.start(queue: queue)
        }
        lock.withLock {
            self.listener = listener
            port = listener.port
        }
    }

    func stop() {
        lock.withLock { listener }?.cancel()
    }

    private func receive(_ connection: NWConnection, _ buffer: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) {
            [self] data, _, complete, error in
            var buffer = buffer
            if let data { buffer.append(data) }
            let text = String(decoding: buffer, as: UTF8.self)
            guard let end = text.range(of: "\r\n\r\n") else {
                if !complete && error == nil { receive(connection, buffer) }
                return
            }
            let line = text[..<end.lowerBound].components(separatedBy: "\r\n")[0]
            let target = String(line.split(separator: " ").dropFirst().first ?? "")
            let path = String(target.split(separator: "?").first ?? "")
            lock.withLock { seen.append(path) }
            answer(connection, path)
        }
    }

    private func answer(_ connection: NWConnection, _ path: String) {
        var status = "200 OK"
        var body = #"{"ok": true, "sessions": []}"#
        switch path {
        case "/v1/projects":
            body = """
                {"ok": true, "projects": [{"name": "alpha", "can_open": true, "problem": null},
                  {"name": "beta", "can_open": true, "problem": null}]}
                """
        case "/v1/live-sessions" where routeStatus == 404:
            status = "404 Not Found"
            body = #"{"ok": false, "error": "GET /v1/live-sessions is not a route"}"#
        case "/v1/live-sessions" where routeStatus == 401:
            status = "401 Unauthorized"
            body = #"{"ok": false, "error": "no token", "reason": "no-token"}"#
        case "/v1/live-sessions":
            body = """
                {"ok": true, "projects": [
                  {"name": "alpha", "status": 200, "problem": null,
                   "sessions": [{"session_id": "s1", "live": true, "has_pane": true}]},
                  {"name": "beta", "status": 403, "problem": "not opted in", "sessions": null}]}
                """
        default: break
        }
        let text =
            "HTTP/1.1 \(status)\r\nContent-Type: application/json\r\n"
            + "Content-Length: \(body.utf8.count)\r\nConnection: close\r\n\r\n" + body
        connection.send(
            content: Data(text.utf8), contentContext: .finalMessage, isComplete: true,
            completion: .contentProcessed { _ in connection.cancel() })
    }
}

private final class Ready: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false

    func once(_ body: () -> Void) {
        let first = lock.withLock {
            defer { done = true }
            return !done
        }
        if first { body() }
    }
}

private let eachList = ["/v1/projects/alpha/sessions", "/v1/projects/beta/sessions"]

@MainActor
private func feed(_ server: LiveServe) -> SessionFeed {
    SessionFeed(client: ServeClient(base: server.base, token: "kyo_token"), project: "")
}

@Suite(.serialized) struct LiveSessionsTests {
    /// One request for every project's live sessions, and no project's own list, over two
    /// rounds of the five-second refresh.
    @Test(.timeLimit(.minutes(1)))
    @MainActor
    func theFeedReadsEveryProjectsLiveSessionsInOneRequest() async throws {
        let server = LiveServe()
        try await server.start()
        defer { server.stop() }
        feed(server).start()
        #expect(await eventually(within: .seconds(12)) {
            server.requests.filter { $0 == "/v1/live-sessions" }.count >= 2
        })
        #expect(server.requests.first == "/v1/projects")
        #expect(!server.requests.contains { eachList.contains($0) })
    }

    /// A server older than the route answers it 404. The feed then reads each project's own
    /// list, and asks for the route again only when it next reads the server's projects.
    @Test(.timeLimit(.minutes(1)))
    @MainActor
    func aServerWithoutTheRouteHasEachProjectsListRead() async throws {
        let server = LiveServe(routeStatus: 404)
        try await server.start()
        defer { server.stop() }
        feed(server).start()
        #expect(await eventually(within: .seconds(12)) {
            server.requests.filter { $0 == eachList[0] }.count >= 2
        })
        let requests = server.requests
        #expect(requests.filter { $0 == "/v1/live-sessions" }.count == 1)
        #expect(Array(requests.prefix(4)) == ["/v1/projects", "/v1/live-sessions"] + eachList)
    }

    /// The route is a session read: a refusal for want of a token is said in the status bar.
    @Test(.timeLimit(.minutes(1)))
    @MainActor
    func aRouteRefusedForWantOfATokenSaysSo() async throws {
        let server = LiveServe(routeStatus: 401)
        try await server.start()
        defer { server.stop() }
        let feed = feed(server)
        feed.start()
        #expect(await eventually(within: .seconds(5)) {
            await feed.tokenNeeded?.hasPrefix("A device token is needed") == true
        })
        #expect(!server.requests.contains { eachList.contains($0) })
    }
}
