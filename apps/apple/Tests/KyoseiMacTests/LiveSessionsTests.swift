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
    private var times: [ContinuousClock.Instant] = []
    private var listener: NWListener?
    private var port: NWEndpoint.Port?
    private let routeStatus: Int
    /// Whether project alpha has a session s1 to follow and an ended session s0 (KYO-1009).
    private let followed: Bool
    private var alphaLive = true
    /// How long the first `GET /v1/projects` is held before it is answered, which puts the
    /// feed's reads of the projects out of step with the side panel's rounds.
    private var firstProjectsDelay: Duration?
    /// Event streams, which are held open unanswered so that a followed session stays put.
    private var held: [NWConnection] = []

    /// `routeStatus` is what `GET /v1/live-sessions` is answered with: 200, 401 or 404.
    /// With `followed`, alpha's lists hold a live session s1 and an ended session s0.
    init(routeStatus: Int = 200, followed: Bool = false, firstProjectsDelay: Duration? = nil) {
        self.routeStatus = routeStatus
        self.followed = followed
        self.firstProjectsDelay = firstProjectsDelay
    }

    /// Session s1 of alpha ends: it is no longer among the live sessions, and alpha's own list
    /// shows it not live.
    func endSession() {
        lock.withLock { alphaLive = false }
    }

    /// One row of alpha's list, with fields the page draws that `SessionRow` does not decode.
    fileprivate static func row(_ id: String, live: Bool) -> String {
        #"{"session_id": "\#(id)", "live": \#(live), "has_pane": \#(live), "title": "\#(id) title", "#
            + #""first_seen": "2026-12-01T10:00:00Z", "prompts": 3}"#
    }

    var requests: [String] { lock.withLock { seen } }
    /// Each request's path and when it arrived, in order.
    var timed: [(path: String, at: ContinuousClock.Instant)] {
        lock.withLock { Array(zip(seen, times)).map { (path: $0.0, at: $0.1) } }
    }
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
        for connection in lock.withLock({ held }) { connection.cancel() }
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
            let delay: Duration? = lock.withLock {
                seen.append(path)
                times.append(.now)
                guard path == "/v1/projects", let delay = firstProjectsDelay else { return nil }
                firstProjectsDelay = nil
                return delay
            }
            if let delay {
                let (seconds, attoseconds) = delay.components
                queue.asyncAfter(
                    deadline: .now() + Double(seconds) + Double(attoseconds) / 1e18
                ) { [self] in answer(connection, path) }
            } else {
                answer(connection, path)
            }
        }
    }

    private func answer(_ connection: NWConnection, _ path: String) {
        var status = "200 OK"
        var body = #"{"ok": true, "sessions": []}"#
        let live = lock.withLock { alphaLive }
        if followed && path.hasSuffix("/events") {
            lock.withLock { held.append(connection) }
            return
        }
        switch path {
        case "/v1/live-sessions" where followed:
            body = """
                {"ok": true, "projects": [
                  {"name": "alpha", "status": 200, "problem": null,
                   "sessions": [\(live ? Self.row("s1", live: true) : "")]},
                  {"name": "beta", "status": 403, "problem": "not opted in", "sessions": null}]}
                """
        case "/v1/projects/alpha/sessions" where followed:
            body = """
                {"ok": true, "problem": null,
                 "sessions": [\(Self.row("s1", live: live)), \(Self.row("s0", live: false))]}
                """
        case "/v1/projects/alpha/sessions/s1/changes" where followed:
            body = #"{"ok": true, "added": 1, "removed": 0, "untracked": {"files": 0}}"#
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

// KYO-1009: the side panel's list. Its live rows are those of the read of every project's live
// sessions; its rows that are not live come from the project's own list, which is read when a
// session starts or ends and otherwise once in six rounds.

private func json(_ text: String) -> [Any] {
    (try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [Any]) ?? []
}

private func listed(_ data: Data?) -> [[String: Any]] {
    guard let data,
        let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    else { return [] }
    return object["sessions"] as? [[String: Any]] ?? []
}

@Suite struct SidePanelListTests {
    private let list = Data(
        """
        {"ok": true, "problem": null, "sessions": [\(LiveServe.row("s2", live: true)),
          \(LiveServe.row("s1", live: true)), \(LiveServe.row("s0", live: false))]}
        """.utf8)

    /// The live rows are those of the live read, whole, and the rows that are not live keep
    /// their place after them.
    @Test func theLiveRowsAreTheLiveReadsAndTheRestTheLists() {
        let live = json(
            #"[{"session_id": "s2", "live": true, "has_pane": true, "title": "renamed", "#
                + #""first_seen": "2026-12-01T10:00:00Z", "prompts": 9, "screen_state": "idle"}, "#
                + LiveServe.row("s1", live: true) + "]")
        let rows = listed(SessionFeed.sidePanelList(live: live, list: list))
        #expect(rows.map { $0["session_id"] as? String } == ["s2", "s1", "s0"])
        #expect(rows[0]["title"] as? String == "renamed")
        #expect(rows[0]["prompts"] as? Int == 9)
        #expect(rows[0]["screen_state"] as? String == "idle")
        #expect(rows[2]["live"] as? Bool == false)
        #expect(rows[2]["first_seen"] as? String == "2026-12-01T10:00:00Z")
    }

    /// A session that has started or ended since the list was read is not made up from the
    /// list: the list is read again.
    @Test func aChangeInWhichSessionsAreLiveHasTheListReadAgain() {
        let ended = json("[" + LiveServe.row("s2", live: true) + "]")
        let started = json(
            "[" + LiveServe.row("s3", live: true) + ", " + LiveServe.row("s2", live: true) + ", "
                + LiveServe.row("s1", live: true) + "]")
        let reordered = json(
            "[" + LiveServe.row("s1", live: true) + ", " + LiveServe.row("s2", live: true) + "]")
        #expect(SessionFeed.sidePanelList(live: ended, list: list) == nil)
        #expect(SessionFeed.sidePanelList(live: started, list: list) == nil)
        #expect(SessionFeed.sidePanelList(live: reordered, list: list) == nil)
    }
}

#if KYOSEI_CHECK
// These start a feed on a project, which reads the device token; only a build made with the
// `KYOSEI_CHECK` condition reads it from the run's environment and not the person's keychain:
//
//   swift test --scratch-path .build/check -Xswiftc -DKYOSEI_CHECK --filter SidePanelReadTests

private let alphaList = "/v1/projects/alpha/sessions"
private let alphaChanges = "/v1/projects/alpha/sessions/s1/changes"

@Suite(.serialized) struct SidePanelReadTests {
    /// Once the side panel has its list, two more rounds of its refresh read neither the
    /// project's whole list nor more than one of the followed session's changes, where each
    /// round read both before KYO-1009.
    @Test(.timeLimit(.minutes(1)))
    @MainActor
    func roundsWithTheLiveSessionsUnchangedReadNoListAndChangesEveryOtherRound() async throws {
        let server = LiveServe(followed: true)
        try await server.start()
        defer { server.stop() }
        let feed = SessionFeed(
            client: ServeClient(base: server.base, token: "kyo_token"), project: "alpha")
        feed.start()
        // The feed has followed s1 and the side panel has read its changes once.
        #expect(await eventually(within: .seconds(8)) {
            server.requests.contains(alphaChanges)
                && server.requests.filter { $0 == "/v1/live-sessions" }.count >= 2
        })
        let before = server.requests
        try await Task.sleep(for: .seconds(10.5))
        let after = Array(server.requests.dropFirst(before.count))
        #expect(after.filter { $0 == "/v1/live-sessions" }.count >= 2)
        #expect(!after.contains(alphaList))
        #expect(after.filter { $0 == alphaChanges }.count <= 1)
    }

    /// A session that ends is in the next read of the live sessions, and the whole list is
    /// read at once then, and not at the side panel's next round. The first read of the
    /// projects is held for two and a half seconds, so that the reads of the live sessions
    /// fall halfway between the side panel's rounds.
    @Test(.timeLimit(.minutes(1)))
    @MainActor
    func aSessionThatEndsHasTheListReadAtOnceByTheReadOfTheLiveSessions() async throws {
        let server = LiveServe(followed: true, firstProjectsDelay: .seconds(2.5))
        try await server.start()
        defer { server.stop() }
        let feed = SessionFeed(
            client: ServeClient(base: server.base, token: "kyo_token"), project: "alpha")
        feed.start()
        #expect(await eventually(within: .seconds(10)) {
            server.requests.contains(alphaChanges)
                && server.requests.filter { $0 == "/v1/live-sessions" }.count >= 2
        })
        // Settle past any read the start made, then end the session.
        try await Task.sleep(for: .seconds(1))
        let before = server.requests.count
        server.endSession()
        #expect(await eventually(within: .seconds(7)) {
            server.requests.dropFirst(before).contains(alphaList)
        })
        let after = server.timed.dropFirst(before)
        let liveRead = try #require(after.first { $0.path == "/v1/live-sessions" })
        let listRead = try #require(after.first { $0.path == alphaList })
        #expect(listRead.at > liveRead.at)
        #expect(listRead.at - liveRead.at < .seconds(1))
    }
}
#endif
