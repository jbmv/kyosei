"""Scenario M: the connection is cut while the followed session ends and another starts (KYO-1007).

KYO-991 changed which session the app follows when a session it followed live is found ended
beside a live one. Scenario L could not show the stall that change was made for: it suspends
the app, which keeps its connections open, and KYO-991 found that the server's stream then
tells the app of the new session as soon as it runs again. This scenario cuts the connection instead, as a laptop's
is cut when it sleeps or loses its network, so that the app comes back to a server whose
session it followed has ended and whose new session it has never been told of.

It needs the guest arrangement: the check build in a macOS guest under Tart and its test
server on this Mac, offered in the guest through an SSH tunnel (``harness.Tunnel``), and the
app driven through a relay of its channel (``harness.RelayedChannel``). It runs only from
``scripts/app-check-in-vm.sh cut-connection``, which builds the check build in the guest and
sets ``KYOSEI_CHECK_GUEST``; elsewhere it is skipped. It is run for each of two cuts:

- ``interface``: the guest's network interface is taken down. The app finds its network path
  unsatisfied and its requests time out; the tunnel does not outlast the cut.
- ``tunnel``: the tunnel's ssh is killed, so that the app's connections are refused.

and for each of two ways the app comes to follow the session that is cut:

- ``at-launch``: the app is started on the project and follows its live session, having been
  given none. The app then holds no chosen session, and when it reads the project again it
  takes whichever session is live, with or without KYO-991's change.
- ``after-an-ended-one``: while the app is connected, the session it follows ends and another
  is started, which the app follows as KYO-966 made it (``laterLiveSession``); that session is
  the one cut. The app then holds it as the chosen session, as it also does for a session
  started from its Start button, opened from History or from a link, or reached by ``/clear``
  or ``/resume``. Measured at KYO-1007: with KYO-991's change to ``SessionFeed.swift`` reverted,
  this case shows the ended session and does not follow the new one, and ``at-launch`` follows
  it in both builds.

The steps, each an assertion:

- M.reached (``after-an-ended-one`` only): with the app connected, the session it follows ends,
  the app shows it ended, and it follows the session started next, which is the one called
  first below.
- M.before: the app follows the first session, and a prompt sent from it is in its chat.
- M.cut: the connection is cut, the tunnel is gone, and the app's connection log records the
  loss of its session's stream.
- M.ended: while the connection is cut, the first session ends and a second is started in the
  same project, through the server's Start route, and the server lists it as live.
- M.follows: once the guest reaches the server again, the chat follows the second session
  within ``FOLLOW_SECONDS``, with no project switch and no relaunch: it shows a live session
  whose chat does not hold the first session's prompt, and a prompt sent from it is held for
  the second session. The app's connection log from the cut on is kept in the detail.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import harness
import pytest
from lifecycle import Window, seed_project
from test_scenario_k import send_log, type_and_send

import conftest

GUEST = os.environ.get("KYOSEI_CHECK_GUEST", "")

pytestmark = pytest.mark.skipif(
    not GUEST,
    reason="scenario M needs the app in a guest and its server on this Mac: "
    "scripts/app-check-in-vm.sh cut-connection",
)

SCRIPT: dict[str, Any] = {"named": {}}

#: The seconds the chat is given to follow the second session once the guest reaches the
#: server again. The app waits at most 30 s between attempts at a read or a stream that keeps
#: failing (``Backoff`` in ``ServeClient.swift``), and a project whose followed session has
#: ended is read again every 3 s; this covers both with room to spare.
FOLLOW_SECONDS = 60.0

#: The chat follows a live session: no Start panel, no ended banner, and a composer.
FOLLOWING = (
    "return document.getElementById('start').hidden"
    " && !document.body.classList.contains('ended')"
    " && window.kyo.composer.boxes().length > 0;"
)

#: The same, and the chat no longer holds the prompt sent in the first session.
FOLLOWING_ANOTHER = (
    FOLLOWING[:-1] + " && !document.getElementById('chat').textContent.includes(text);"
)

BEFORE = "Said before the cut"


def _connection_log(folder: Path) -> list[str]:
    """The app's connection log as far as it is written."""
    return list(harness.each_line(folder / "connection.log"))


def _stream_lost(lines: list[str]) -> bool:
    return any(" stream of " in line and " lost: " in line for line in lines)


@pytest.mark.parametrize("reached", ["at-launch", "after-an-ended-one"])
@pytest.mark.parametrize("cut", ["interface", "tunnel"])
def test_scenario_m_the_connection_is_cut_while_one_session_ends_and_another_starts(
    run: harness.Run, results, cut: str, reached: str
) -> None:
    work = Path(os.environ["KYOSEI_CHECK_GUEST_WORK"])
    guest = harness.Guest(GUEST)
    case = f"{cut}-{reached}"
    folder = conftest.OUT / f"M-{case}"
    folder.mkdir(parents=True)
    project = seed_project(run, "drift", "DRF", line="Drift reef")
    run.use_script(SCRIPT)
    server = harness.start_server(run, project)
    results.server_version = server.version
    first = server.start_session()["row"]["session_id"]
    title = f"The connection cut while a session ends ({cut}; followed {reached})"
    scenario = harness.Scenario("M", title, conftest.OUT)
    results.scenarios.append(scenario)
    tunnel = harness.Tunnel(run, guest, server)
    interface: str | None = None
    interface_down = False
    driver = None
    app = None
    measured: dict[str, Any] = {"cut": cut, "reached": reached, "first": first}
    try:
        measured["tunnel_opened_in"] = tunnel.open()
        (folder / "app.json").write_text(
            json.dumps({"url": f"http://127.0.0.1:{harness.GUEST_PORT}", "token": server.token,
                        "project": project.name}),
            encoding="utf-8",
        )  # fmt: skip
        guest_folder = harness.GUEST_SHARE + str(folder)[len(str(work)) :]
        driver = guest.spawn(
            'cd "$HOME/kyosei" && .venv/bin/python apps/apple/check/harness.py guest-app '
            f'"{guest_folder}"',
            folder / "guest-driver.out",
        )
        started = harness.poll(
            "the check build to start in the guest",
            lambda: (
                (folder / "started.json").exists()
                and json.loads((folder / "started.json").read_text("utf-8"))
            ),
            deadline=60,
        )
        measured["guest_build"] = started
        if not started["ok"]:
            raise harness.CheckError(f"the check build gave no channel in the guest: {started}")
        channel = harness.RelayedChannel(folder, here=work)
        app = harness.App(driver, channel, folder / "app.out", started["launch_seconds"])  # type: ignore[arg-type]
        scenario.app = app
        window = Window(app)
        window.loaded()
        window.make_key()
        window.page.wait("the chat to follow the project's session", FOLLOWING, deadline=40)
        if reached == "after-an-ended-one":
            ended = first
            run.tmux("send-keys", "-t", "=DRF:", "/exit", "Enter")
            harness.poll(
                "the server to stop listing the session as live",
                lambda: server.live_session() is None,
                deadline=30,
            )
            shown_ended = bool(
                window.page.wait(
                    "the app to show the session ended",
                    "return document.body.classList.contains('ended');",
                    deadline=30,
                )
            )
            status, answered = server.ask("POST", "orchestrator/start", {})
            assert status == 200, answered
            first = harness.poll("the server to list the next session", server.live_session,
                                 deadline=30)["session_id"]  # fmt: skip
            measured.update(ended_while_connected=ended, first=first)
            window.page.wait("the chat to follow the next session", FOLLOWING, deadline=40)
            scenario.check(
                "M.reached",
                "With the app connected, the session it follows ends, the app shows it ended, "
                "and it follows the session started next.",
                shown_ended and first != ended,
                {"ended": ended, "followed": first},
            )
        type_and_send(window.page, BEFORE)
        window.page.wait(
            "the prompt in the chat",
            "return document.getElementById('chat').textContent.includes(text);",
            text=BEFORE,
            deadline=30,
        )
        holds = [r["session_id"] for r in send_log(run) if r["action"] == "hold"]
        scenario.check(
            "M.before",
            "The app follows the first session, and a prompt sent from it is in its chat.",
            holds[-1:] == [first],
            {"first": first, "holds": holds},
            look=f"{case}-before",
        )
        # Time for the session's stream to be open again after the prompt's turn.
        time.sleep(2.0)

        cut_at = time.time()
        logged_before_cut = len(_connection_log(folder))
        if cut == "interface":
            interface = guest.interface()
            measured["interface"] = interface
            interface_down = True
            measured["interface_down"] = guest.set_interface(interface, up=False)
            # ssh notices the cut by its keepalives, ten seconds or so after it.
            harness.poll("the tunnel to end with the guest's network", lambda: not tunnel.alive(),
                         deadline=60)  # fmt: skip
        else:
            tunnel.cut()
        harness.poll(
            "the app's connection log to record the loss of its session's stream",
            lambda: _stream_lost(_connection_log(folder)[logged_before_cut:]),
            deadline=60,
        )
        measured["seconds_to_loss"] = round(time.time() - cut_at, 1)
        scenario.check(
            "M.cut",
            "The connection is cut: the tunnel is gone, and the app's connection log records "
            "the loss of its session's stream.",
            not tunnel.alive() and not tunnel.answers(),
            {"cut": cut, "seconds_to_loss": measured["seconds_to_loss"]},
        )

        run.tmux("send-keys", "-t", "=DRF:", "/exit", "Enter")
        harness.poll(
            "the server to stop listing the first session as live",
            lambda: server.live_session() is None,
            deadline=30,
        )
        status, answered = server.ask("POST", "orchestrator/start", {})
        assert status == 200, answered
        second = harness.poll("the server to list the second session", server.live_session,
                              deadline=30)["session_id"]  # fmt: skip
        measured["second"] = second
        scenario.check(
            "M.ended",
            "While the connection is cut, the first session ends and a second is listed as live "
            "in the same project.",
            second != first,
            {"first": first, "second": second},
        )
        scenario.snapshot(f"{case}-cut")

        if interface is not None:
            measured["interface_up"] = guest.set_interface(interface, up=True)
            interface_down = False
        measured["tunnel_reopened_in"] = tunnel.open(deadline=90)
        restored_at = time.time()
        measured["seconds_cut"] = round(restored_at - cut_at, 1)

        followed_in = None
        with contextlib.suppress(harness.CheckError):
            window.page.wait(
                "the chat to follow a session other than the first",
                FOLLOWING_ANOTHER,
                text=BEFORE,
                deadline=FOLLOW_SECONDS,
            )
            followed_in = round(time.time() - restored_at, 1)
        shown = window.page.eval(
            "return {ended: document.body.classList.contains('ended'),"
            " start: !document.getElementById('start').hidden,"
            " first_prompt_shown: document.getElementById('chat').textContent.includes(text),"
            " title: document.getElementById('top-title').textContent};",
            text=BEFORE,
        )
        holds_before = len([r for r in send_log(run) if r["action"] == "hold"])
        with contextlib.suppress(harness.CheckError):
            type_and_send(window.page, "Said after the connection returned")
            harness.poll(
                "the prompt to be held for a session",
                lambda: len([r for r in send_log(run) if r["action"] == "hold"]) > holds_before,
                deadline=20,
            )
        holds = [r["session_id"] for r in send_log(run) if r["action"] == "hold"]
        log = _connection_log(folder)[logged_before_cut:]
        scenario.check(
            "M.follows",
            "Once the guest reaches the server again, the chat follows the second session within "
            f"{FOLLOW_SECONDS:g} seconds, with no project switch and no relaunch.",
            followed_in is not None and holds[-1:] == [second],
            {
                "seconds_to_follow": followed_in,
                "shown": shown,
                "holds": holds,
                "first": first,
                "second": second,
                "connection_log_from_the_cut": log,
            },
            look=f"{case}-after",
        )
        scenario.finish()
    except Exception as failure:
        scenario.error = f"{type(failure).__name__}: {failure}"
        if app is not None:
            with contextlib.suppress(harness.CheckError, OSError):
                scenario.snapshot(f"{case}-at-failure")
        raise
    finally:
        if interface is not None and interface_down:
            with contextlib.suppress(harness.CheckError, OSError, subprocess.SubprocessError):
                guest.set_interface(interface, up=True)
        if app is not None:
            with contextlib.suppress(harness.CheckError, OSError):
                measured["app_exit"] = app.quit()
        (folder / "done").write_text("1", encoding="utf-8")
        if driver is not None:
            with contextlib.suppress(Exception):
                driver.wait(timeout=30)
            if driver.poll() is None:
                driver.terminate()
        measured["key_removed_from_guest"] = tunnel.close()
        if server.log.exists():
            (folder / "serve.log").write_text(server.log.read_text("utf-8"), "utf-8")
        if scenario.seconds is None:
            scenario.finish()
        results.measurements[f"scenario_M_{case}"] = measured
    failed = [f"{a.id}: {a.text} ({a.detail})" for a in scenario.failed()]
    assert not failed, "\n".join(failed)
    assert measured["key_removed_from_guest"], "the run's key is still in the guest"
    assert harness.calls_reaching_another_socket(run.tmux_log, run.tmux_socket) == []
