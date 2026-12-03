"""Scenario L: a session that starts while the app's streams are away is followed (KYO-991).

The app follows the project's live session. It is then suspended (SIGSTOP), as a laptop's is
asleep, the session ends and another starts through the Start route, and the app is resumed.
The steps, each an assertion:

- L.ended: the followed session ends at the server while the app is suspended, and the server
  lists a second as live.
- L.follows: once the app runs again, its chat shows the second session within seconds, with no
  project switch and no relaunch.

Measured at KYO-991: this suspension does not reproduce the stall. With the fix removed the
app also follows the second session within six seconds, because the stream of the pane it was
following reports the pane's new session id (the ``session`` event), and that path selects
the new session before the project is read again. The scenario is kept as the check that a
suspended app follows a session started meanwhile; ``SuccessorTests.swift`` holds the case
of a project read that lists an ended followed session beside a live one.
"""

from __future__ import annotations

import contextlib
import signal
import time
from pathlib import Path
from typing import Any

import harness
from lifecycle import Window, seed_project
from test_scenario_k import send_log, type_and_send

import conftest

SCRIPT: dict[str, Any] = {"named": {}}


def test_scenario_l_a_session_started_while_the_streams_are_away(
    run: harness.Run, check_build: Path, results
) -> None:
    project = seed_project(run, "moor", "MOR", line="Moor reef")
    run.use_script(SCRIPT)
    server = harness.start_server(run, project)
    results.server_version = server.version
    first = server.start_session()["row"]["session_id"]
    harness.forget_settings()
    harness.save_project("moor")
    scenario = harness.Scenario("L", "A session started while the streams are away", conftest.OUT)
    results.scenarios.append(scenario)
    app = harness.start_app(run, server)
    scenario.app = app
    window = Window(app)
    suspended = False
    try:
        window.loaded()
        window.make_key()
        window.page.wait(
            "the chat to follow the live session",
            "return document.getElementById('start').hidden"
            " && window.kyo.composer.boxes().length > 0;",
            deadline=30,
        )
        # Time for the session's stream to be open before the app is suspended.
        time.sleep(2.0)
        app.process.send_signal(signal.SIGSTOP)
        suspended = True
        run.tmux("send-keys", "-t", "=MOR:", "/exit", "Enter")
        harness.poll(
            "the server to stop listing the session as live",
            lambda: server.live_session() is None,
            deadline=30,
        )
        status, started = server.ask("POST", "orchestrator/start", {})
        assert status == 200, started
        second = harness.poll("the server to list the new session", server.live_session,
                              deadline=30)["session_id"]  # fmt: skip
        scenario.check(
            "L.ended",
            "While the app is suspended, the followed session ends and a second is listed as live.",
            second != first,
            {"first": first, "second": second},
        )
        app.process.send_signal(signal.SIGCONT)
        suspended = False
        # The window is given a few seconds, as long as two of the follower's polls of a
        # project whose session has ended, and then a prompt is sent from it.
        followed_in = 6.0
        time.sleep(followed_in)
        # Which session the window follows is read from where a prompt sent from it goes.
        holds: list[str] = []
        with contextlib.suppress(harness.CheckError):
            type_and_send(window.page, "Said after the streams returned")
            harness.poll(
                "the prompt to be held for a session",
                lambda: [r for r in send_log(run) if r["action"] == "hold"],
                deadline=20,
            )
            holds = [r["session_id"] for r in send_log(run) if r["action"] == "hold"]
        scenario.check(
            "L.follows",
            "Once the app runs again its chat follows the session that started while it was "
            f"suspended, within {followed_in:g} seconds, with no project switch.",
            holds[-1:] == [second],
            {"seconds_to_follow": followed_in, "holds": holds, "second": second},
            look="followed",
        )
        scenario.finish()
    except Exception as failure:
        scenario.error = f"{type(failure).__name__}: {failure}"
        with contextlib.suppress(harness.CheckError, OSError):
            scenario.snapshot("at-failure")
        for name, source in (("serve.log", server.log), ("app.log", app.log)):
            if source.exists():
                (conftest.OUT / f"L-{name}").write_text(source.read_text("utf-8"), "utf-8")
        raise
    finally:
        if suspended:
            app.process.send_signal(signal.SIGCONT)
        if scenario.seconds is None:
            scenario.finish()
        results.measurements["scenario_L_seconds"] = scenario.seconds
        app.quit()
        harness.forget_settings()
    failed = [f"{a.id}: {a.text} ({a.detail})" for a in scenario.failed()]
    assert not failed, "\n".join(failed)
    assert harness.calls_reaching_another_socket(run.tmux_log, run.tmux_socket) == []
    assert harness.leftover_check_builds() == []
