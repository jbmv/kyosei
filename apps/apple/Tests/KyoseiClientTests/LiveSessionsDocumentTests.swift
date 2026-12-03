import Foundation
import Testing

@testable import KyoseiClient

// KYO-1002: the document of `GET /v1/live-sessions`, and the 404 that a server older than the
// route answers. The feed's use of the route is driven in KyoseiMacTests/LiveSessionsTests.

@Test func theLiveSessionsDocumentIsReadWithARefusedProjectAsNoSessions() throws {
    let text = """
        {"ok": true, "registry": "/r", "projects": [
          {"name": "alpha", "status": 200, "problem": null, "sessions": [
            {"session_id": "s1", "live": true, "has_pane": false, "title": "A title",
             "screen_state": "idle", "background": {"running": false}, "prompts": 3}]},
          {"name": "beta", "status": 409, "problem": "the store cannot be opened",
           "reason": "store-unopenable", "sessions": null}]}
        """
    let document = Data(text.utf8)
    let projects = try ServeClient.liveSessions(in: document)
    #expect(projects.map(\.name) == ["alpha", "beta"])
    #expect(projects[0].sessions?.map(\.session_id) == ["s1"])
    #expect(projects[0].sessions?.first?.waiting == true)
    #expect(projects[1].sessions == nil && projects[1].status == 409)
    #expect(projects[1].problem == "the store cannot be opened")
}

@Test func onlyA404IsTakenForAServerWithoutTheRoute() {
    #expect(ServeClient.routeMissing(ServeError.status(404, "")))
    #expect(!ServeClient.routeMissing(ServeError.status(401, "")))
    #expect(!ServeClient.routeMissing(URLError(.timedOut)))
}
