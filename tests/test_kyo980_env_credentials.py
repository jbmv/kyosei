"""KYO-980: a session that answers is not logged out for a login `claude auth status` cannot see.

`claude auth status` reports the login stored in a configuration directory. A session can
hold credentials of its own in its environment, such as an API key set in its pane, and answer
while that command, run in `kyo serve`'s environment, reports `loggedIn: false`. The evidence
that overrides that reading is a reply the model wrote with no refused request after it
(`SessionTranscript.latest_answer`). A session that has really lost its login records a
refused request at its next send, which clears that evidence, so the override cannot hide a
real logout for longer than one refused send.

The served half, the field in a session's facts and stream, is in
``tests/test_kyo_serve_sessions.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from kyosei.harness import claude_code_auth as auth

from .test_kyo974_logged_out import (
    LOGGED_IN_DOCUMENT,
    NO_LOGIN_DOCUMENT,
    NOW,
    TIME_LIMIT,
    document,
    live,
    login,
    prompt,
    read,
    refused,
    reply,
    with_status,
)

#: A moment after the expiry in LOGGED_IN_DOCUMENT, 2026-12-17T20:18:12.909Z.
AFTER_EXPIRY = datetime(2026, 12, 18, tzinfo=UTC)

NOT_LOGGED_IN = {"source": "auth-status", "reason": "not-logged-in", "at": None, "text": None}


# ------------------------------------------------------------------ the transcript's evidence


def test_the_latest_answer_is_the_models_latest_reply_with_no_refusal_after_it(
    tmp_path: Path,
) -> None:
    assert read(tmp_path, [prompt(1)]).latest_answer is None
    assert read(tmp_path, [prompt(1), reply(2)]).latest_answer == "2026-11-20T14:02:00.000Z"
    assert read(tmp_path, [prompt(1), reply(2), prompt(3), refused(4)]).latest_answer is None
    answered_again = read(tmp_path, [prompt(1), refused(2), prompt(3), reply(4)])
    assert answered_again.latest_answer == "2026-11-20T14:04:00.000Z"


def test_a_login_does_not_bring_back_an_answer_recorded_before_a_refusal(tmp_path: Path) -> None:
    """Only a reply written after the refusal shows that the session answers."""
    rows = [prompt(1), reply(2), prompt(3), refused(4), *login(5, system=True)]
    reader = read(tmp_path, rows)
    assert reader.latest_login_refusal is None
    assert reader.latest_answer is None


# ------------------------------------------------------------------------------ the judgement


def test_judge_sets_no_login_aside_for_a_session_that_has_answered(tmp_path: Path) -> None:
    status = auth.parse(document(NO_LOGIN_DOCUMENT, tmp_path))
    assert auth.judge(status, tmp_path, NOW) == auth.Judgement(auth.LOGGED_OUT, auth.NOT_LOGGED_IN)
    answered = auth.judge(status, tmp_path, NOW, "2026-11-20T14:02:00.000Z")
    assert answered.state == auth.UNKNOWN


def test_judge_sets_an_ended_sign_in_aside_only_for_an_answer_after_its_time(
    tmp_path: Path,
) -> None:
    """An answer from before the expiry may have used the stored login, so it settles nothing."""
    status = auth.parse(document(LOGGED_IN_DOCUMENT, tmp_path))
    ended = auth.Judgement(auth.LOGGED_OUT, auth.SIGN_IN_ENDED)
    assert auth.judge(status, tmp_path, AFTER_EXPIRY, "2026-12-17T20:00:00.000Z") == ended
    assert auth.judge(status, tmp_path, AFTER_EXPIRY, "not a time") == ended
    later = auth.judge(status, tmp_path, AFTER_EXPIRY, "2026-12-17T21:00:00.000Z")
    assert later.state == auth.UNKNOWN


# ------------------------------------------------------------- the session's logged_out field


def test_a_session_answering_while_auth_status_reports_no_login_is_not_logged_out(
    tmp_path: Path, monkeypatch
) -> None:
    """KYO-980.c1: credentials only in the session's environment, which the command cannot see."""
    session = live(tmp_path, [prompt(1), reply(2)])
    with_status(monkeypatch, tmp_path, document(NO_LOGIN_DOCUMENT, tmp_path / "config"))
    assert session.logged_out(NOW) is None
    assert session.facts().logged_out is None


def test_a_real_logout_is_hidden_for_no_more_than_one_refused_send(
    tmp_path: Path, monkeypatch
) -> None:
    """KYO-980.c2: the send that is refused clears the evidence, and the reading returns."""
    with_status(monkeypatch, tmp_path, document(NO_LOGIN_DOCUMENT, tmp_path / "config"))
    assert live(tmp_path, [prompt(1), reply(2)]).logged_out(NOW) is None
    refused_once = live(tmp_path, [prompt(1), reply(2), prompt(3), refused(4)])
    assert refused_once.logged_out(NOW) == NOT_LOGGED_IN


def test_a_login_after_a_refusal_leaves_no_login_standing_until_the_model_answers(
    tmp_path: Path, monkeypatch
) -> None:
    """Logged in after the refusal, then out again: nothing since shows the session answers."""
    with_status(monkeypatch, tmp_path, document(NO_LOGIN_DOCUMENT, tmp_path / "config"))
    rows = [prompt(1), reply(2), prompt(3), refused(4), *login(5, system=False)]
    assert live(tmp_path, rows).logged_out(NOW) == NOT_LOGGED_IN
    assert live(tmp_path, [*rows, prompt(7), reply(8)]).logged_out(NOW) is None


def test_a_session_that_answered_after_its_sign_in_ended_is_not_logged_out(
    tmp_path: Path, monkeypatch
) -> None:
    with_status(monkeypatch, tmp_path, document(LOGGED_IN_DOCUMENT, tmp_path / "config"))
    answered = reply(2)
    answered["timestamp"] = "2026-12-17T21:00:00.000Z"
    assert live(tmp_path, [prompt(1), answered]).logged_out(AFTER_EXPIRY) is None
    before = live(tmp_path, [prompt(1), reply(2)])
    assert before.logged_out(AFTER_EXPIRY)["reason"] == auth.SIGN_IN_ENDED


def test_the_transcripts_own_refusal_still_stands_without_a_status(tmp_path: Path) -> None:
    """Without `claude`, a refusal with no answer after it is still logged out, in its words."""
    session = live(tmp_path, [prompt(1), reply(2), prompt(3), refused(4)])
    assert session.logged_out(NOW)["text"] == TIME_LIMIT
