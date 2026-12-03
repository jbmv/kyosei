"""KYO-993: files an agent sends the person with ``SendUserFile``, placed for a client.

The harness tool names its files by absolute path on the server's machine, which a client on
another machine cannot open. ``kyo serve`` places each one in a root it already serves (the
code and store repositories and the session's recorded scratchpad directory), where the
client fetches it through the file routes, and says why it does not for any other file. A
path outside every root is placed by its text alone: nothing at it is read.
"""

# ruff: noqa: F811 - a fixture borrowed from another test module is named by its parameters

from __future__ import annotations

import builtins
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from kyosei import cmd_sessions, serve_files, serve_sessions

from .test_kyo_serve import running  # noqa: F401
from .test_kyo_serve_sessions import OLD, SESSIONS, Bed, bed, json_body, stream  # noqa: F401
from .test_kyo_serve_tree import PNG, SESSION, Served, files, record_session, write  # noqa: F401


def send_call(*paths: str, call_id: str = "toolu_send") -> SimpleNamespace:
    """A ``SendUserFile`` call as the session layer yields it, in the shape the harness records."""
    return SimpleNamespace(
        call_id=call_id,
        name="SendUserFile",
        input={"files": list(paths), "caption": "Two screenshots", "display": "render"},
    )


def placed(served: Served, *paths: str, session: str = SESSION) -> list[dict]:
    project = serve_files.project_paths(str(served.code), dict(os.environ))
    [call] = serve_sessions.sent_files_json(project, session, [send_call(*paths)])
    assert call["call_id"] == "toolu_send"
    return call["files"]


# ------------------------------------------------ c2: a file under a served root is fetched


def test_a_file_in_the_sessions_scratchpad_is_placed_there_and_fetched_through_the_server(
    files: Served, tmp_path: Path
) -> None:
    scratch = tmp_path / "scratchpad" / SESSION
    shot = write(scratch, "shots/after.png", PNG)
    record_session(files, SESSION, scratch)

    [entry] = placed(files, str(shot))
    assert entry["state"] == "served"
    assert (entry["root"], entry["path"], entry["session"]) == (
        "scratch",
        "shots/after.png",
        SESSION,
    )
    assert entry["name"] == "after.png" and entry["image"] is True
    assert entry["media_type"] == "image/png"
    # What the client asks for is the route, never the path on the server's machine.
    status, _, body = files.get(f"scratch/{entry['session']}/blob/{entry['path']}")
    assert status == 200 and body == PNG


def test_a_file_in_the_code_repository_is_placed_in_the_code_root(files: Served) -> None:
    [tracked, ignored, absent] = placed(
        files,
        str(files.code / "src" / "pixel.png"),
        str(files.code / "secret.env"),
        str(files.code / "docs" / "gone.png"),
    )
    assert (tracked["state"], tracked["root"], tracked["path"]) == (
        "served",
        "code",
        "src/pixel.png",
    )
    assert tracked["session"] is None
    assert (ignored["state"], ignored["reason"]) == ("not-served", "not-shown")
    assert (absent["state"], absent["reason"]) == ("gone", "gone")


def test_a_session_with_no_recorded_scratchpad_names_the_remedy_which_clears_it(
    files: Served, tmp_path: Path
) -> None:
    scratch = tmp_path / "scratchpad" / SESSION
    shot = write(scratch, "after.png", PNG)
    record_session(files, SESSION, None)

    [entry] = placed(files, str(shot))
    assert (entry["state"], entry["reason"], entry["root"]) == (
        "not-served",
        "scratch-not-recorded",
        None,
    )
    assert "kyo sessions scratch" in entry["detail"]

    record_session(files, SESSION, scratch)
    [entry] = placed(files, str(shot))
    assert (entry["state"], entry["root"], entry["path"]) == ("served", "scratch", "after.png")


# ------------------------------------------------ c3: a file under no served root is not read


def test_a_file_outside_every_root_is_named_and_nothing_at_it_is_read(
    files: Served, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_session(files, SESSION, write(tmp_path / "scratchpad" / SESSION, "a.md", "a\n").parent)
    outside = tmp_path / "elsewhere"
    secret = write(outside, "private/shot.png", PNG)

    touched: list[str] = []

    def watch(name: str, real):
        def watched(path, *args, **kwargs):
            if str(os.fspath(path)).startswith(str(outside)):
                touched.append(f"{name} {path}")
            return real(path, *args, **kwargs)

        return watched

    for module, name in (
        (os, "stat"),
        (os, "lstat"),
        (os, "open"),
        (os, "listdir"),
        (os, "scandir"),
        (os, "readlink"),
        (builtins, "open"),
    ):
        monkeypatch.setattr(module, name, watch(name, getattr(module, name)))

    [entry] = placed(files, str(secret))
    monkeypatch.undo()
    assert touched == []
    assert entry == {
        "given": str(secret),
        "name": "shot.png",
        "media_type": "image/png",
        "image": True,
        "root": None,
        "path": None,
        "session": None,
        "state": "not-served",
        "reason": "outside-every-root",
        "detail": serve_sessions._SENT_DETAILS["outside-every-root"],
    }


def test_the_watch_on_reads_catches_a_read_of_the_path(
    files: Served, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check above would see a read: one made on purpose is caught by the same watch."""
    outside = tmp_path / "elsewhere"
    secret = write(outside, "shot.png", PNG)
    touched: list[str] = []
    real = os.stat

    def watched(path, *args, **kwargs):
        if str(os.fspath(path)).startswith(str(outside)):
            touched.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", watched)
    assert secret.exists()
    monkeypatch.undo()
    assert touched == [str(secret)]


# ------------------------------------------- c4: a sent file of an ended session, kept or gone


def end_session(served: Served, session: str) -> None:
    paths = serve_files.project_paths(str(served.code), dict(os.environ))
    entries = [
        {**entry, "state": cmd_sessions.STATE_ENDED} if entry["session_id"] == session else entry
        for entry in cmd_sessions.read_sessions(paths.sessions).entries
    ]
    assert cmd_sessions.write_sessions(paths.sessions, entries) is None


def test_a_sent_file_of_an_ended_session_is_served_while_it_exists_and_gone_after(
    files: Served, tmp_path: Path
) -> None:
    scratch = tmp_path / "scratchpad" / SESSION
    kept = write(scratch, "kept.png", PNG)
    lost = write(scratch, "lost.png", PNG)
    record_session(files, SESSION, scratch)
    end_session(files, SESSION)
    lost.unlink()

    [kept_entry, lost_entry] = placed(files, str(kept), str(lost))
    assert (kept_entry["state"], kept_entry["path"]) == ("served", "kept.png")
    status, _, body = files.get(f"scratch/{SESSION}/blob/kept.png")
    assert status == 200 and body == PNG
    assert (lost_entry["state"], lost_entry["root"], lost_entry["path"]) == (
        "gone",
        "scratch",
        "lost.png",
    )

    # The whole scratchpad directory removed, as a temporary directory is: every file is gone.
    shutil.rmtree(scratch)
    [kept_entry] = placed(files, str(kept))
    assert (kept_entry["state"], kept_entry["root"], kept_entry["path"]) == (
        "gone",
        "scratch",
        "kept.png",
    )


# ------------------------------------------------------- c1: the routes carry it beside the call


SEND_ROWS = (
    '{{"type":"assistant","uuid":"aaaaaaaa-0000-4000-8000-000000000001","parentUuid":null,'
    '"isSidechain":false,"timestamp":"2026-12-03T10:00:00.000Z","sessionId":"{session}",'
    '"message":{{"id":"msg_send","role":"assistant","model":"claude-opus-5-5","content":['
    '{{"type":"tool_use","id":"toolu_send","name":"SendUserFile","input":{input}}}],'
    '"usage":{{"input_tokens":1,"output_tokens":1}},"stop_reason":"tool_use"}}}}\n'
    '{{"type":"user","uuid":"aaaaaaaa-0000-4000-8000-000000000002",'
    '"parentUuid":"aaaaaaaa-0000-4000-8000-000000000001","isSidechain":false,'
    '"timestamp":"2026-12-03T10:00:01.000Z","sessionId":"{session}","message":{{"role":"user",'
    '"content":[{{"tool_use_id":"toolu_send","type":"tool_result","content":"Sent 1 file."}}]}}}}\n'
)


def record_bed_scratch(bed: Bed, scratch: Path) -> None:
    file = cmd_sessions.sessions_path(bed.project)
    entries = [
        {**entry, "scratchpad_dir": str(scratch)} if entry["session_id"] == OLD else entry
        for entry in cmd_sessions.read_sessions(file).entries
    ]
    assert cmd_sessions.write_sessions(file, entries) is None


def test_the_turns_route_and_the_stream_place_each_sent_file_beside_its_call(
    bed: Bed, stream, tmp_path: Path
) -> None:
    scratch = tmp_path / "scratch-dir"
    shot = write(scratch, "shot.png", PNG)
    record_bed_scratch(bed, scratch)
    events = stream(OLD)
    events.event("ready")
    input_ = json.dumps({"files": [str(shot)], "caption": "After", "display": "render"})
    bed.append([SEND_ROWS.format(session=OLD, input=input_)])

    frame = events.event("transcript")
    document = json_body(bed.get(f"{SESSIONS}/{OLD}/turns"))
    for carried in (frame, document):
        assert [call["name"] for call in carried["tool_calls"]][-1] == "SendUserFile"
        [sent] = carried["sent_files"]
        assert sent["call_id"] == "toolu_send"
        [entry] = sent["files"]
        assert (entry["state"], entry["root"], entry["path"], entry["session"]) == (
            "served",
            "scratch",
            "shot.png",
            OLD,
        )


def test_a_read_with_no_sent_file_carries_no_sent_files_key(bed: Bed) -> None:
    document = json_body(bed.get(f"{SESSIONS}/{OLD}/turns"))
    assert "sent_files" not in document
