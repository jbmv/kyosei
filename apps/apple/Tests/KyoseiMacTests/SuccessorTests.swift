import KyoseiClient
import Testing

@testable import KyoseiMac

// KYO-991: a client that followed a live session and read the project again after it ended,
// with another session already live, shows that one. A session a person chose from History
// is not left for a live one.

private func row(_ id: String, live: Bool, pane: Bool = true) -> SessionRow {
    SessionRow(session_id: id, live: live, has_pane: pane && live)
}

@Test func aFollowedSessionThatEndedIsLeftForTheLiveOne() {
    let rows = [row("new", live: true), row("old", live: false)]
    #expect(SessionFeed.successor(ofFollowed: "old", in: rows) == "new")
}

@Test func theLiveSessionWithAPaneComesFirst() {
    let rows = [
        row("headless", live: true, pane: false), row("pane", live: true), row("old", live: false),
    ]
    #expect(SessionFeed.successor(ofFollowed: "old", in: rows) == "pane")
}

/// What `select(session:)` leaves: nothing is held as followed, so the chosen ended session
/// stays while another is live.
@Test func aSessionChosenFromHistoryIsNotLeft() {
    let rows = [row("new", live: true), row("old", live: false)]
    #expect(SessionFeed.successor(ofFollowed: nil, in: rows) == nil)
}

@Test func aFollowedSessionStillLiveIsKept() {
    let rows = [row("new", live: true), row("old", live: true)]
    #expect(SessionFeed.successor(ofFollowed: "old", in: rows) == nil)
}

@Test func nothingIsChosenWhenNothingElseIsLive() {
    #expect(SessionFeed.successor(ofFollowed: "old", in: [row("old", live: false)]) == nil)
}
