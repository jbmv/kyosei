"""``kyo serve``'s session routes: the read half of chunk E4 (KYO-689).

Under ``/v1/projects/{project}/sessions``:

- ``GET sessions`` -- the project's recent sessions, each with whether it has a pane and
  whether work is running;
- ``GET sessions/{id}/turns[?cursor=]`` -- the session's turns, replies, tool calls,
  subagents, slash-command output and messages delivered by anything other than the person,
  its facts as of the latest reply (KYO-691), and a cursor to ask for what is new;
- ``GET sessions/{id}/images/{turn}/{index}`` -- one image the person sent (KYO-692), whose
  bytes are carried by no other route;
- ``GET sessions/{id}/subagents/{agent}`` -- one subagent's tool calls, from its own
  transcript (KYO-693), and for a dispatched worker its dispatch and branch lines (KYO-695);
- ``GET sessions/{id}/changes`` -- the lines the session's working directory holds that no
  commit does (KYO-693), and the repository's ``origin`` remote (KYO-700);
- ``GET sessions/{id}/events[?cursor=]`` -- Server-Sent Events carrying new transcript
  objects, a question the session is asking before its transcript holds the call
  (KYO-940), the reply in progress, changes to the screen and the terminal's text, the
  state of a held message (KYO-703), without its text, and a change to the session's task
  list (KYO-770), without its items;
- ``GET sessions/{id}/screen`` -- what the pane shows now, as the session layer classifies it,
  and its text.

And beside them ``GET search?q=`` -- the prompts and replies of the project's sessions that
hold a phrase (KYO-812), which :mod:`kyosei.transcript_search` answers.

The shapes are in ``docs/reference/topics/serve-and-desktop.md``.

THROUGH THE SESSION LAYER ONLY. This module reads no transcript row and no pane screen; it
speaks to :mod:`kyosei.session_layer` and turns that layer's objects into JSON field by
field, so a field added to an object is exposed only by adding it here, and a client never
parses a Claude Code transcript row.

READ ONLY, AND NEVER THE SENDING HALF. These routes change no session. Only
:mod:`kyosei.serve_send` calls the layer's sending methods (``tests/test_kyo_serve_send.py``
fails if another ``kyosei.serve*`` module reaches them). Two things these routes can cause
to be written: the layer's own log of an uncatalogued screen under
``$KYOSEI_HOME/pane-unrecognised``, outside any repository, and the search's derived index
under ``$KYOSEI_HOME/transcript-search``, beside the archive (:mod:`kyosei.transcript_search`).

A DEVICE TOKEN (KYO-791). Every route here is refused with 401 unless the request carries
the token of a device this machine issued one to and has not revoked
(:func:`kyosei.serve_send.require_reader`, called by ``serve.py``'s ``_session_route``
before anything else). The token may hold any permission or none: these routes change
nothing, so they ask who is reading and not what the reader may do. Without it, an account
on this machine or a device on the tailnet that reaches the server reads no session.

OPT-IN (KYO-656). Every route refuses, naming ``read_transcripts``, in a project that has not
opted in. The check is made first, before ``sessions.json`` is read. A session is also
served only by a project that records it, in ``sessions.json``, in its turn index or in its
transcript archive (KYO-812), so an opted-in project cannot be used to read another
project's transcript by id: the layer's own lookup is by id alone.

THE CURSOR. A client passes back the ``cursor`` of the last response. It is counts, one per
list of objects, of how many objects the transcript has yielded in order, and a digest of
those objects' ids. A transcript read from its start yields the same objects in the same
order however the read is divided, so a cursor taken from an incremental read matches a
later read from the start and needs no state on the server. The reader needs
every earlier row, because a tool result is paired with a call made earlier, which is why
this is not a byte offset. A rewritten transcript fails the digest and the whole session
is sent with ``reset: true``.

ONE SAMPLER PER SESSION. Reading a pane costs a subprocess, unlike the ``stat`` the project's
``/events`` route runs on (:mod:`kyosei.serve_events`), so nothing samples a pane while no
client is subscribed. The first subscriber to a session starts a :class:`_Sampler`, later
ones join it, and it stops when the last one leaves. A subscriber is noticed leaving
within :data:`_CLIENT_CHECK_SECONDS`, because a stream's client sends nothing further and the
socket says when it has closed.

A READER THAT HAS STOPPED IS RETIRED (KYO-728). A stream's keepalives come from its own
connection and a held message's frames from the route that holds it, so neither shows that
the reader is still reading. A reader whose thread ends on an exception, or whose pass has
not finished within :data:`STALL_SECONDS`, is therefore taken out of the hub: the exception
is logged with its traceback, its subscribers are sent an ``error`` frame with ``stopped``
and their streams are ended, and the next subscriber starts a new reader. A client that
reconnects with its cursor is sent what it missed. A pass that fails with an error the
reader expects (a pane or a file that could not be read) keeps the reader: its subscribers
are sent ``error`` once and ``resumed`` when a pass next succeeds, and a subscriber that
joins between the two is sent the ``error`` after its ``ready``.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import queue
import re
import sqlite3
import subprocess
import threading
import time
import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from . import cmd_turns, seal, serve_files, session_layer, transcript_search
from .cmd_sessions import STATE_ENDED, read_sessions
from .config import READ_TRANSCRIPTS_KEY, Config, load_config, transcripts_opted_in
from .errors import KyoseiError, NotFound
from .serve import API_PREFIX, Refusal
from .serve_events import KEEPALIVE, frame
from .serve_files import ProjectPaths, project_paths
from .store import open_store
from .worker_tokens import sum_transcript_usage

#: How often a subscribed session is sampled. One capture measured about 4.4 ms.
SAMPLE_SECONDS = 0.5

#: How often a session with no pane is checked for having moved to a new transcript. That
#: check reads the head of every sibling transcript, so it runs far less often than the
#: reading of new rows; a session in a pane is followed by its process record instead.
PANELESS_FOLLOW_SECONDS = 30.0

#: How long one pass of a reader may take before the reader is held to be stuck and retired.
#: A pass runs a few ``tmux`` commands, each of which gives up after ten seconds, so a pass
#: that is only slow ends well inside this.
STALL_SECONDS = 30.0

#: How many events may wait for a slow client before its stream is ended; it reconnects
#: with its last cursor and misses nothing.
QUEUE_LIMIT = 1024

#: How often a stream with nothing to send checks that its client is still there.
_CLIENT_CHECK_SECONDS = 0.25

OPENING = b"retry: 1000\n: kyo serve session events\n\n"

_SAMPLER_THREAD = "kyo-serve-session-sampler"

_CURSOR = re.compile(r"^(\d+)\.(\d+)\.(\d+)\.(\d+)\.(\d+)\.(\d+)\.([0-9a-f]{12})$")

#: The lists of a delta, in the order a cursor counts them.
_LISTS = ("turns", "replies", "tool_calls", "subagents", "command_outputs", "deliveries")


# ------------------------------------------------------------- prompts sent, per session


def prompt_counts(store_root: Any) -> dict[str, int]:
    """How many prompts the turn index holds for each session (KYO-849).

    The index has one line per prompt sent and one per reply committed, so a session's
    lines that are not replies are its prompts. A session the index does not hold, because
    it ran before the project kept an index, has no entry, and the list gives it ``null``.
    The file is read again only when its size or modification time has changed.
    """
    path = cmd_turns.turns_path(store_root)
    try:
        stat = path.stat()
    except OSError:
        return {}
    return _prompt_counts_at(str(store_root), stat.st_mtime_ns, stat.st_size)


@functools.lru_cache(maxsize=8)
def _prompt_counts_at(store_root: str, modified: int, size: int) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in cmd_turns.read_lines(store_root):
        session = line.get("session")
        if isinstance(session, str) and line.get("role") != seal.ROLE_ASSISTANT:
            counts[session] = counts.get(session, 0) + 1
    return counts


# ------------------------------------------------------------------- the objects as JSON


def _turn_json(turn: Any, automatic: bool = False) -> dict:
    return {
        # KYO-929: a turn kyo serve itself sent (the idle timer's message), which Claude Code
        # records as the person's. The send log is what says so; a client draws it apart.
        "automatic": automatic,
        "id": turn.id,
        "at": turn.timestamp,
        "form": turn.form,
        "text": turn.full_text,
        "typed": list(turn.segments),
        "paste_known": turn.paste_known,
        "prompt_id": turn.prompt_id,
        "images": [
            {"index": image.index, "media_type": image.media_type, "size": image.size}
            for image in turn.images
        ],
        # KYO-940: on an answer to a question, each answer beside its question, divided
        # into the options picked and the text typed. A client draws the two apart.
        "answers": [
            {
                "question": answer.question,
                "header": answer.header,
                "multi_select": answer.multi_select,
                "parts": [{"text": part.text, "picked": part.picked} for part in answer.parts],
            }
            for answer in turn.answers
        ],
    }


def _usage_json(usage: Any) -> dict | None:
    if usage is None:
        return None
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_creation_tokens": usage.cache_creation_tokens,
    }


def _transcript_usage_json(reader: Any) -> dict | None:
    """The tokens a subagent's transcript records so far, summed as a dispatch's are (KYO-711).

    ``worker_tokens.sum_transcript_usage`` makes the sum, so the number a client shows while
    the agent runs and the number its dispatch reports afterwards come from one place. It is
    read again on every request, so a transcript that has grown since gives the larger sum.
    None when the reader could not make out the file's format, which ``why`` states.
    """
    if not reader.readable:
        return None
    summed = sum_transcript_usage(reader.path)
    counts = summed.counts
    usage = {
        "input_tokens": counts["input_tokens"],
        "output_tokens": counts["output_tokens"],
        "cache_read_tokens": counts["cache_read_input_tokens"],
        "cache_creation_tokens": counts["cache_creation_input_tokens"],
    }
    # KYO-717: the latest turn's size is what Claude Code's own agent row shows while the
    # agent runs, where the sum counts each turn's cache reads again.
    return {**usage, "total": sum(usage.values()), "latest_turn": summed.latest_turn_tokens}


def _reply_json(reply: Any) -> dict:
    return {
        "message_id": reply.message_id,
        "uuid": reply.uuid,
        "at": reply.at,
        "text": reply.text,
        "thinking": reply.thinking,
        "thinking_omitted": reply.thinking_omitted,
        "model": reply.model,
        "usage": _usage_json(reply.usage),
        "record_uuids": list(reply.record_uuids),
    }


def _result_json(result: Any) -> dict | None:
    if result is None:
        return None
    return {
        "uuid": result.uuid,
        "at": result.at,
        "text": result.text,
        "is_error": result.is_error,
    }


def _tool_call_json(call: Any) -> dict:
    return {
        "call_id": call.call_id,
        "uuid": call.uuid,
        "at": call.at,
        "name": call.name,
        "input": dict(call.input),
        "result": _result_json(call.result),
    }


def _pending_calls_json(live: Any) -> list[dict]:
    """The session's tool calls that are open and not yet in its transcript (KYO-940).

    Claude Code writes the record of an ``AskUserQuestion`` call when the call resolves, so
    the question a person is being asked is read from what the session's ``PreToolUse`` hook
    saved (:func:`kyosei.cmd_sessions.read_question`). It is listed until the transcript
    holds a call with its id, which is then the same object under :func:`_tool_call_json`:
    a client keys both by ``call_id``. ``uuid`` is null, since the record has none yet, and
    ``at`` is when the hook ran.
    """
    from .cmd_sessions import read_question

    saved = read_question(live.environ, live.session_id)
    if saved is None or live.transcript.holds_call(saved["call_id"]):
        return []
    return [
        {
            "call_id": saved["call_id"],
            "uuid": None,
            "at": saved["asked_at"],
            "name": saved["name"],
            "input": saved["input"],
            "result": None,
            "pending": True,
        }
    ]


# ------------------------------------------------------- files sent to the person (KYO-993)

#: The harness tool by which an agent sends the person files: its input names them by
#: absolute path on this machine (``files``), with a ``caption``.
SEND_USER_FILE = "SendUserFile"

#: What a sent file is to a client: one it can fetch through the file routes, one that was
#: under a served root and is no longer there, or one the server does not serve.
SENT_SERVED = "served"
SENT_GONE = "gone"
SENT_NOT_SERVED = "not-served"

_SENT_DETAILS = {
    "outside-every-root": (
        "the file is on the server's machine, outside every root kyo serve serves, so it is "
        "not served"
    ),
    "scratch-not-recorded": (
        "the file is on the server's machine, outside every root kyo serve serves; the session "
        "has recorded no scratchpad directory (`kyo sessions scratch <dir>`), which would be one"
    ),
    "not-shown": "the file is inside a root on the server's machine, but git does not show it",
    "not-found": "no root kyo serve serves holds a file at that relative path",
    "gone": "the file is no longer on the server's machine",
}


def _sent_file_json(paths: ProjectPaths, session_id: str, given: str) -> dict:
    """Where one sent file is: a root and a path a client fetches it by, or why it has none.

    Only the served roots are looked at on disk: the code and store roots and the session's
    recorded scratchpad directory. A path outside all of them is placed by its text alone
    and nothing at it is read, so naming a path in a transcript widens nothing kyo serve
    reads. Inside a root, the checks are the blob route's own (``serve_tree._file_target``).
    """
    from . import serve_tree  # imports serve_send, which imports this module

    name = given.rstrip("/").rsplit("/", 1)[-1] or given
    kind = serve_tree.media_type(name)
    entry: dict[str, Any] = {
        "given": given,
        "name": name,
        "media_type": kind,
        "image": kind.startswith("image/"),
        "root": None,
        "path": None,
        "session": None,
    }

    def placed(state: str, reason: str | None, detail: str | None, **where: Any) -> dict:
        return {**entry, **where, "state": state, "reason": reason, "detail": detail}

    roots = list(serve_tree.served_roots(paths))
    scratch_refusal: Refusal | None = None
    try:
        roots.append(serve_tree._scratch_root(paths, session_id))
    except Refusal as refusal:
        scratch_refusal = refusal
    absolute = given.startswith("/")
    for root in roots:
        for relpath in serve_tree._candidates(root, given):
            if not relpath:
                continue
            where = {
                "root": root.name,
                "path": relpath,
                "session": session_id if root.name == serve_tree.ROOT_SCRATCH else None,
            }
            try:
                serve_tree._file_target(root, relpath)
            except Refusal as refusal:
                reason = refusal.extra.get("reason") or "not-shown"
                if not absolute:
                    break  # a relative path is tried against the next root
                if reason == "not-shown" and not os.path.lexists(root.path / relpath):
                    return placed(SENT_GONE, "gone", _SENT_DETAILS["gone"], **where)
                return placed(SENT_NOT_SERVED, reason, str(refusal), **where)
            return placed(SENT_SERVED, None, None, **where)
    if not absolute:
        return placed(SENT_NOT_SERVED, "not-found", _SENT_DETAILS["not-found"])
    reason = (scratch_refusal.extra.get("reason") if scratch_refusal else None) or ""
    if reason in ("scratch-gone", "scratch-unfit"):
        # The session recorded a directory that is no longer served; a file it held is
        # placed by text against the recorded path, which is read no further.
        recorded = serve_tree._recorded_scratch(paths, session_id)
        relpath = serve_tree._lexically_inside(recorded, os.path.normpath(given))
        if relpath:
            where = {"root": serve_tree.ROOT_SCRATCH, "path": relpath, "session": session_id}
            if reason == "scratch-gone":
                return placed(SENT_GONE, "gone", _SENT_DETAILS["gone"], **where)
            return placed(SENT_NOT_SERVED, reason, str(scratch_refusal), **where)
    if reason == "scratch-not-recorded":
        return placed(SENT_NOT_SERVED, reason, _SENT_DETAILS[reason])
    return placed(SENT_NOT_SERVED, "outside-every-root", _SENT_DETAILS["outside-every-root"])


def sent_files_json(paths: ProjectPaths, session_id: str, calls: Iterable[Any]) -> list[dict]:
    """The ``SendUserFile`` calls among ``calls``, each with where its files are (KYO-993).

    A client draws such a call apart from the run of tool calls and fetches each served file
    through ``files/{root}/blob/{path}``, the scratch root by ``files/scratch/{session}/...``,
    rather than opening a path on the server's machine that it cannot reach.
    """
    found = []
    for call in _latest(list(calls), lambda c: c.call_id):
        if call.name != SEND_USER_FILE:
            continue
        given = dict(call.input or {}).get("files")
        files = (
            [item for item in given if isinstance(item, str) and item]
            if isinstance(given, list)
            else []
        )
        found.append(
            {
                "call_id": call.call_id,
                "files": [_sent_file_json(paths, session_id, item) for item in files],
            }
        )
    return found


def _sent_files(paths: ProjectPaths, session_id: str, calls: Iterable[Any]) -> dict:
    """``{"sent_files": [...]}`` when ``calls`` holds a ``SendUserFile`` call, else nothing."""
    found = sent_files_json(paths, session_id, calls)
    return {"sent_files": found} if found else {}


def _subagent_json(ref: Any, live: Any = None) -> dict:
    """A subagent, with the model and effort its own transcript records (KYO-726).

    Both are read from that file at each request, and are null when it records none, as before
    the subagent's first reply. ``live`` is the session they are read through; without one,
    both are null.
    """
    model, effort = (None, None) if live is None else live.subagent_model_effort(ref.agent_id)
    return {
        "agent_id": ref.agent_id,
        "tool_call_uuid": ref.tool_call_uuid,
        "description": ref.description,
        "agent_type": ref.agent_type,
        "model": model,
        "effort": effort,
    }


def _changes_json(changes: Any) -> dict:
    return {
        "cwd": changes.cwd,
        "root": changes.root,
        "remote": changes.remote,
        "ahead": changes.ahead,
        "why": changes.why,
        "added": changes.added,
        "removed": changes.removed,
        "files": changes.files,
        "untracked": {
            "files": changes.untracked.files,
            "lines": changes.untracked.lines,
            "uncounted": changes.untracked.uncounted,
        },
    }


def _command_output_json(output: Any) -> dict:
    return {
        "uuid": output.uuid,
        "at": output.at,
        "command": output.command,
        "args": output.args,
        "text": output.text,
    }


def _delivery_json(delivery: Any) -> dict:
    return {
        "uuid": delivery.uuid,
        "at": delivery.at,
        "kind": delivery.kind,
        "text": delivery.text,
        "sender": delivery.sender,
        "sender_id": delivery.sender_id,
        "handback": delivery.handback,
        "task_id": delivery.task_id,
        "call_id": delivery.call_id,
        "status": delivery.status,
        "summary": delivery.summary,
        "usage": _task_usage_json(delivery.usage),
        "interim": delivery.interim,
    }


def _task_usage_json(usage: Any) -> dict | None:
    if usage is None:
        return None
    return {
        "total_tokens": usage.total_tokens,
        "tool_uses": usage.tool_uses,
        "duration_ms": usage.duration_ms,
    }


def _facts_json(facts: Any) -> dict | None:
    if facts is None:
        return None
    return {
        "at": facts.at,
        "model": facts.model,
        "effort": facts.effort,
        "git_branch": facts.git_branch,
        "permission_mode": facts.permission_mode,
        "context": {
            "tokens": facts.context.tokens,
            "window": facts.context.window,
            "percent": facts.context.percent,
        },
        "lines": _lines_json(facts.lines),
        "limits": facts.limits,
        "model_windows": facts.model_windows,
        "model_windows_at_start": facts.model_windows_at_start,
        "cache": facts.cache,
        "weekly_at_start": facts.weekly_at_start,
        # KYO-974: null unless the session is known to be logged out of Claude Code.
        "logged_out": facts.logged_out,
    }


def _lines_json(lines: Any) -> dict:
    return {"added": lines.added, "removed": lines.removed}


def _background_json(work: Any) -> dict | None:
    if work is None:
        return None
    return {
        "running": work.running,
        "shells": work.shells,
        "monitors": work.monitors,
        "agents": [{"type": kind, "description": what} for kind, what in work.agents],
        "nested": work.nested,
    }


def _terminal_json(words: Any) -> dict | None:
    """The pane's words, carried apart from the classification, which changes less often."""
    if words is None:
        return None
    return {"text": words.text, "working_line": words.working_line}


def _screen_json(screen: Any) -> dict | None:
    """The layer's classification of a screen. Its text is :func:`_terminal_json`'s."""
    if screen is None:
        return None
    return {
        "state": screen.state,
        "question": screen.question,
        "options": [
            {
                "number": option.number,
                "label": option.label,
                "selected": option.selected,
                "description": option.description,
            }
            for option in screen.options
        ],
        "input_text": screen.input_text,
        "background": _background_json(screen.background),
        "agent": screen.agent,
    }


def _pane_json(lookup: Any) -> dict:
    ref = lookup.pane
    return {
        "present": ref is not None,
        "why": lookup.why,
        "pane_id": None if ref is None else ref.pane_id,
        "tmux_session": None if ref is None else ref.session_name,
    }


# ----------------------------------------------------------------------------- the cursor


def _lists(delta: Any) -> tuple[list, list, list, list, list, list]:
    return (
        delta.turns,
        delta.replies,
        delta.tool_calls,
        delta.subagents,
        delta.command_outputs,
        delta.deliveries,
    )


def _identity(index: int, item: Any) -> str:
    """What the digest covers for one object of list ``index``, as yielded at that moment."""
    if index == 0:
        return item.id
    if index == 1:
        return item.record_uuids[-1]
    if index == 2:
        return f"{item.uuid}|{item.result.uuid if item.result else ''}"
    if index == 3:
        return item.agent_id
    return item.uuid


class _Position:
    """How many objects of each list a reader has been given, and a digest of them."""

    def __init__(self) -> None:
        self.counts = [0] * len(_LISTS)
        self._hashes = [hashlib.sha256() for _ in _LISTS]

    def feed(self, lists: Iterable[list]) -> None:
        for index, items in enumerate(lists):
            for item in items:
                self.counts[index] += 1
                self._hashes[index].update(_identity(index, item).encode("utf-8") + b"\0")

    @property
    def digest(self) -> str:
        whole = hashlib.sha256()
        for part in self._hashes:
            whole.update(part.digest())
        return whole.hexdigest()[:12]

    @property
    def cursor(self) -> str:
        return ".".join(str(count) for count in self.counts) + "." + self.digest


@dataclass(frozen=True)
class Cursor:
    counts: tuple[int, ...]
    digest: str


def parse_cursor(text: str | None, *, refuse: bool = True) -> Cursor | None:
    """A cursor from a request; an unusable one is refused, or ignored when ``refuse`` is off.

    ``Last-Event-ID`` is read with ``refuse`` off, since a browser sends whatever it was given.
    """
    if text is None or text == "":
        return None
    match = _CURSOR.match(text)
    if match is None:
        if not refuse:
            return None
        raise Refusal(
            400,
            f"{text!r} is not a cursor this server issued; pass the `cursor` of an earlier "
            "response, or drop ?cursor to read the session from its start",
        )
    *counts, digest = match.groups()
    return Cursor(tuple(int(count) for count in counts), digest)


def objects_json(lists: Iterable[list], live: Any = None) -> dict[str, list]:
    """The lists as JSON, each object once at its latest version and in first-seen order.

    ``live`` is the session a subagent's model and effort are read through (KYO-726).
    """
    turns, replies, calls, subagents, outputs, deliveries = lists
    from . import serve_send  # imports this module, so not at the top

    sends = serve_send.automatic_sends(live.environ, live.session_id) if live and turns else []
    return {
        "turns": [
            _turn_json(item, serve_send.is_automatic_turn(sends, item.timestamp, item.full_text))
            for item in _latest(turns, lambda t: t.id)
        ],
        "replies": [_reply_json(item) for item in _latest(replies, lambda r: r.message_id)],
        "tool_calls": [_tool_call_json(item) for item in _latest(calls, lambda c: c.call_id)],
        "subagents": [
            _subagent_json(item, live) for item in _latest(subagents, lambda s: s.agent_id)
        ],
        "command_outputs": [_command_output_json(item) for item in outputs],
        "deliveries": [_delivery_json(item) for item in sorted(deliveries, key=lambda d: d.at)],
    }


def _latest(items: list, key: Callable[[Any], str]) -> list:
    by_key: dict[str, Any] = {}
    for item in items:
        by_key[key(item)] = item
    return list(by_key.values())


def past_cursor(delta: Any, given: Cursor | None) -> tuple[tuple[list, ...], str, bool]:
    """What ``delta``, a whole read, holds past ``given``: its lists, the new cursor, reset."""
    lists = _lists(delta)
    whole = _Position()
    whole.feed(lists)
    if given is None:
        return lists, whole.cursor, False
    prefix = _Position()
    if all(count <= len(items) for count, items in zip(given.counts, lists, strict=True)):
        prefix.feed(items[:count] for count, items in zip(given.counts, lists, strict=True))
    if prefix.digest != given.digest or tuple(prefix.counts) != given.counts:
        return lists, whole.cursor, True
    return (
        tuple(items[count:] for count, items in zip(given.counts, lists, strict=True)),
        whole.cursor,
        False,
    )


# ------------------------------------------------------- the opened search results (KYO-826)

#: How many opened results a project's history keeps; the oldest is dropped.
HISTORY_LIMIT = 50
#: The longest ``words`` an entry keeps, in characters; more is cut.
HISTORY_WORDS_LIMIT = 200
#: The longest message id accepted (the ids a search names are UUIDs or shorter).
HISTORY_MESSAGE_LIMIT = 128
_HISTORY_LOCK = threading.Lock()


def _history_entries(environ: dict[str, str], project: str) -> list[dict[str, Any]]:
    """The saved list, newest first; one that is absent or unreadable is an empty one."""
    try:
        document = json.loads(
            serve_files.project_history_path(environ, project).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return []
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        return []
    return [
        entry
        for entry in entries
        if isinstance(entry, dict)
        and all(isinstance(entry.get(key), str) for key in ("session", "message", "words"))
    ][:HISTORY_LIMIT]


def _history_document(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "ok": True,
        "limit": HISTORY_LIMIT,
        "words_limit": HISTORY_WORDS_LIMIT,
        "entries": entries[:HISTORY_LIMIT],
    }


# ---------------------------------------------------------------------- one project's reads


class ProjectSessions:
    """One served project's sessions: the opt-in, the ownership check and the reads."""

    def __init__(self, root: str, environ: dict[str, str]) -> None:
        self.root = root
        self.environ = environ
        try:
            self.paths: ProjectPaths = project_paths(root, environ)
        except KyoseiError as exc:
            # The reason GET /v1/projects gives as this project's `problem` (KYO-1003): a
            # link that names no store, or one this build cannot place. Raised bare, it
            # closed the connection without an answer.
            raise Refusal(
                409, f"this project's store cannot be opened: {exc}", reason="store-unopenable"
            ) from exc
        self.config: Config = _config_of(self.paths)
        if not transcripts_opted_in(self.config):
            raise Refusal(403, session_layer.NOT_OPTED_IN, setting=READ_TRANSCRIPTS_KEY)

    def require(self, session_id: str) -> None:
        """Refuse a session this project does not record.

        ``sessions.json`` keeps only the most recent sessions. A session it has dropped is
        still this project's when the turn index names it or the project's archive holds its
        transcript, which is how a search result in an older session is opened (KYO-812).
        """
        recorded = read_sessions(self.paths.sessions).entries
        if any(entry.get("session_id") == session_id for entry in recorded):
            return
        known = transcript_search.project_session_ids(
            self.config, self.paths.store_root, self.environ
        )
        if session_id not in known:
            raise Refusal(
                404,
                f"session {session_id} is not recorded for this project in "
                f"{self.paths.sessions}, in its turn index or in its transcript archive; "
                f"GET {API_PREFIX}/projects/{{project}}/sessions lists its recent sessions",
            )

    def search(
        self,
        project: str,
        query: str,
        limit: str | None,
        cursor: str | None,
        role: str | None = None,
        context: str | None = None,
    ) -> dict:
        """One page of the prompts and replies holding ``query`` (KYO-812, KYO-826)."""
        if limit is not None and not limit.isdecimal():
            raise Refusal(400, f"?limit is a number of results, not {limit!r}; pass digits only")
        if context is not None and not context.isdecimal():
            raise Refusal(
                400, f"?context is a number of characters, not {context!r}; pass digits only"
            )
        try:
            return transcript_search.search(
                self.config,
                self.paths.store_root,
                project,
                query,
                limit=transcript_search.DEFAULT_LIMIT if limit is None else int(limit),
                cursor=cursor,
                role=role,
                context=(transcript_search.EXCERPT_CONTEXT if context is None else int(context)),
                environ=self.environ,
            )
        except KyoseiError as exc:
            raise Refusal(400, str(exc)) from exc
        except (OSError, sqlite3.Error) as exc:
            raise Refusal(500, f"the transcript search index could not be used: {exc}") from exc

    # --------------------------------------------------- the opened search results (KYO-826)

    def history_recent(self, project: str) -> dict:
        """The search results opened in the app for ``project``, newest first."""
        return _history_document(_history_entries(self.environ, project))

    def record_history(self, project: str, body: dict) -> dict:
        """Put one opened result at the top of the list; a session of another project is refused.

        An entry is its session and message; ``words`` is cut to :data:`HISTORY_WORDS_LIMIT`
        characters, not refused for being longer.
        """
        session, message, words = body.get("session"), body.get("message"), body.get("words")
        if not (isinstance(session, str) and isinstance(message, str) and isinstance(words, str)):
            raise Refusal(
                400,
                'the JSON body needs "session" (a session id of this project), "message" (the '
                'message id a search result names) and "words" (the text the app shows for it), '
                "all text",
                reason="bad-request",
            )
        if not message or len(message) > HISTORY_MESSAGE_LIMIT:
            raise Refusal(
                400,
                f'"message" is the id a search result names, between 1 and '
                f"{HISTORY_MESSAGE_LIMIT} characters",
                reason="bad-request",
            )
        self.require(session)
        entry = {
            "session": session,
            "message": message,
            "words": words[:HISTORY_WORDS_LIMIT],
            "opened_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        }
        with _HISTORY_LOCK:
            kept = [
                item
                for item in _history_entries(self.environ, project)
                if (item["session"], item["message"]) != (session, message)
            ]
            entries = [entry] + kept
            file = serve_files.project_history_path(self.environ, project, create=True)
            serve_files.write_private(
                file, json.dumps({"entries": entries[:HISTORY_LIMIT]}, indent=1).encode("utf-8")
            )
        return _history_document(entries)

    def open_live(self, session_id: str) -> session_layer.LiveSession:
        """The layer's view of a session this project records, or a refusal."""
        try:
            return session_layer.open_session(
                self.config, self.paths.store_root, session_id, environ=self.environ
            )
        except session_layer.SessionNotFound as exc:
            raise Refusal(404, str(exc)) from exc
        except KyoseiError as exc:
            raise Refusal(400, str(exc)) from exc

    # ------------------------------------------------------------------------- the routes

    def list_sessions(self) -> dict:
        file = read_sessions(self.paths.sessions)
        rows = [self._row(entry) for entry in file.entries]
        counts = prompt_counts(self.paths.store_root)
        for row in rows:
            row["prompts"] = counts.get(str(row["session_id"]))
        rows.sort(key=lambda row: not row["live"])  # stable: newest first within each
        return {"ok": True, "sessions": rows, "problem": file.problem}

    def live(self) -> dict:
        """The sessions a process runs on, each row as :meth:`list_sessions` gives it.

        For ``GET /v1/live-sessions`` (KYO-1002). An ended entry is passed over before its
        row is made, so neither its title nor its prompt count is read; an unended one costs
        the pane lookup that says whether a process still runs it.
        """
        file = read_sessions(self.paths.sessions)
        rows = [
            row
            for row in (
                self._row(entry) for entry in file.entries if entry.get("state") != STATE_ENDED
            )
            if row["live"]
        ]
        if rows:
            counts = prompt_counts(self.paths.store_root)
            for row in rows:
                row["prompts"] = counts.get(str(row["session_id"]))
        return {"sessions": rows, "problem": file.problem}

    def _row(self, entry: dict) -> dict:
        row = {
            "session_id": entry.get("session_id"),
            "title": self._title(entry),
            "state": entry.get("state"),
            "live": False,
            "first_seen": entry.get("first_seen"),
            "last_seen": entry.get("last_seen"),
            "ended_at": entry.get("ended_at"),
            "cwd": entry.get("cwd"),
            "remote_control_url": entry.get("url"),
            "has_pane": False,
            "pane_why": "this session has ended",
            "work_running": False,
            "screen_state": None,
            "background": None,
        }
        if entry.get("state") == STATE_ENDED:
            return row
        row["work_running"] = None
        try:
            live = self.open_live(str(entry.get("session_id")))
            row["live"] = live.process_running
            row["has_pane"] = live.pane is not None
            row["pane_why"] = live.pane_lookup.why
            screen = live.screen()
        except (Refusal, KyoseiError, OSError, subprocess.SubprocessError) as exc:
            row["pane_why"] = str(exc)
            return row
        row["has_pane"] = live.pane is not None
        if screen is not None:
            row["work_running"] = session_layer.is_working(screen)
            row["screen_state"] = screen.state
            row["background"] = _background_json(screen.background)
        return row

    def _title(self, entry: dict) -> str | None:
        """The transcript's title for a row; None when it holds none or cannot be read."""
        try:
            return session_layer.session_title(
                self.config,
                self.paths.store_root,
                str(entry.get("session_id")),
                environ=self.environ,
            )
        except (KyoseiError, OSError):
            return None

    def turns(self, session_id: str, given: Cursor | None) -> dict:
        self.require(session_id)
        live = self.open_live(session_id)
        try:
            delta = live.transcript.read()
        except OSError as exc:
            raise _unreadable(session_id, exc) from exc
        lists, cursor, reset = past_cursor(delta, given)
        return {
            "ok": True,
            "session_id": session_id,
            "cursor": cursor,
            "reset": reset,
            "readable": live.transcript.readable,
            "why": live.transcript.why,
            "facts": _facts_json(live.facts()),
            **objects_json(lists, live),
            **_sent_files(self.paths, session_id, lists[2]),
        }

    def image(self, session_id: str, turn_id: str, index: int) -> tuple[str, bytes]:
        """The media type and bytes of one image the person sent."""
        self.require(session_id)
        live = self.open_live(session_id)
        try:
            found = live.image(turn_id, index)
        except OSError as exc:
            raise _unreadable(session_id, exc) from exc
        if found is None:
            raise Refusal(
                404,
                f"session {session_id} holds no image {index} on a turn {turn_id}; the `images` "
                f"of a turn from GET {API_PREFIX}/projects/{{project}}/sessions/{session_id}/turns "
                "name those it holds",
            )
        return found.media_type, found.data

    def subagent(self, session_id: str, agent_id: str) -> dict:
        """One subagent's tool calls, read from its own transcript, and its dispatch's lines.

        The lines are here rather than on the ``subagents`` of ``/turns`` because they cost a
        store read and git commands per subagent. That list is read for every subagent of a
        session at once, and carried by a cursor that re-sends an object only when the
        transcript changes it, which a branch moving does not. ``usage`` is here for the same
        reason: it grows with every message the subagent sends while it runs (KYO-711).
        """
        self.require(session_id)
        live = self.open_live(session_id)
        try:
            reader = live.subagent(agent_id)
            named = None if reader is None else live.subagent_dispatch(agent_id)
        except OSError as exc:
            raise _unreadable(session_id, exc) from exc
        if reader is None:
            raise Refusal(
                404,
                f"session {session_id} holds no subagent {agent_id}; the `subagents` of "
                f"GET {API_PREFIX}/projects/{{project}}/sessions/{session_id}/turns name those "
                "it holds",
            )
        dispatch, dispatch_why = self._dispatch_lines(named)
        model, effort = live.subagent_model_effort(agent_id)
        return {
            "ok": True,
            "session_id": session_id,
            "agent_id": agent_id,
            "readable": reader.readable,
            "why": reader.why,
            "model": model,
            "effort": effort,
            "dispatch": dispatch,
            "dispatch_why": dispatch_why,
            "usage": _transcript_usage_json(reader),
            "tool_calls": [_tool_call_json(call) for call in reader.tool_calls],
        }

    def _dispatch_lines(self, dispatch_id: str | None) -> tuple[dict | None, str | None]:
        """The dispatch's record, branch and line counts, or None and why there are none.

        A store or a repository that cannot be read leaves the subagent's tool calls
        readable, so it is stated here rather than refusing the route.
        """
        if dispatch_id is None:
            return None, "no dispatch names this subagent"
        try:
            store = open_store(
                self.paths.store_root, code_root=self.paths.code_root, read_only=True
            )
            try:
                row = store.dispatch(dispatch_id)
            finally:
                store.close()
            branch = row["branch"]
            lines = (
                None
                if not branch
                else session_layer.branch_lines(
                    self.paths.code_root, row["worked_from_sha"], branch, environ=self.environ
                )
            )
        except NotFound:
            return None, f"this project's store holds no dispatch {dispatch_id}"
        except (KyoseiError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
            return None, f"dispatch {dispatch_id} could not be read: {exc}"
        if lines is None:
            return None, f"dispatch {dispatch_id}'s branch or base commit is not in the repository"
        added, removed = lines
        return {
            "id": dispatch_id,
            "record": row["record_id"],
            "branch": branch,
            "added": added,
            "removed": removed,
        }, None

    def changes(self, session_id: str) -> dict:
        """What the session's working directory holds that no commit does."""
        self.require(session_id)
        entries = read_sessions(self.paths.sessions).entries
        cwd = next(e.get("cwd") for e in entries if e.get("session_id") == session_id)
        try:
            found = session_layer.uncommitted_changes(
                cwd if isinstance(cwd, str) else None, environ=self.environ
            )
        except (KyoseiError, OSError, subprocess.SubprocessError) as exc:
            raise Refusal(
                502, f"the changes of session {session_id} could not be read: {exc}"
            ) from exc
        return {"ok": True, "session_id": session_id, **_changes_json(found)}

    def screen(self, session_id: str) -> dict:
        self.require(session_id)
        live = self.open_live(session_id)
        try:
            view = live.view()
        except (KyoseiError, OSError, subprocess.SubprocessError) as exc:
            raise Refusal(
                502, f"the pane of session {session_id} could not be read: {exc}"
            ) from exc
        screen = None if view is None else view.screen
        return {
            "ok": True,
            "session_id": session_id,
            "pane": _pane_json(live.pane_lookup),
            "screen": _screen_json(screen),
            "terminal": _terminal_json(None if view is None else view.terminal),
            "work_running": None if screen is None else session_layer.is_working(screen),
        }


def _agenda_etag(environ: dict[str, str], session_id: str) -> str | None:
    """The etag of the session's stored task list (KYO-770); None when it has none.

    The etag and no item: this stream is open to a device token of any permission, and
    the list is read with one holding ``send``.
    """
    from . import cmd_agenda, serve_files

    raw = cmd_agenda.read_raw(environ, session_id)
    return None if raw is None else serve_files.etag_of(raw)


def _draft_etag(environ: dict[str, str], session_id: str) -> str | None:
    """The etag of the session's saved composer draft (KYO-798); None when it has none.

    The etag and no box, as for the task list: the draft is read with ``send``.
    """
    from . import serve_drafts

    return serve_drafts.session_etag(environ, session_id)


def _config_of(paths: ProjectPaths) -> Config:
    try:
        return load_config(paths.store_root)
    except KyoseiError as exc:
        raise Refusal(500, f"this project's configuration could not be read: {exc}") from exc


def _unreadable(session_id: str, exc: OSError) -> Refusal:
    return Refusal(500, f"the transcript of session {session_id} could not be read: {exc}")


# ------------------------------------------------------------------------ the shared sampler


class Subscriber:
    """One open stream's queue of events."""

    def __init__(self) -> None:
        self.queue: queue.Queue[bytes] = queue.Queue(maxsize=QUEUE_LIMIT)
        self.overflowed = False
        #: Set once the ready event is queued; nothing is sent to this subscriber before that.
        self.joined = False
        #: Set when the reader has been retired: the stream ends once its queue is written.
        self.ended = False
        self.sampler: _Sampler | None = None

    def put(self, chunk: bytes) -> None:
        try:
            self.queue.put_nowait(chunk)
        except queue.Full:
            self.overflowed = True


class _Sampler:
    """The one reader of a subscribed session, in a thread of its own."""

    def __init__(self, hub: SessionHub, project: ProjectSessions, session_id: str) -> None:
        self.hub = hub
        self.project = project
        self.session_id = session_id
        self.keys = {(project.root, session_id)}
        self.subs: set[Subscriber] = set()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.ticks = 0
        self._start_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._failure: tuple[int, str] | None = None
        self._live: session_layer.LiveSession | None = None
        self._position = _Position()
        self._screen: dict | None = None
        self._terminal: dict | None = None
        self._reply: str | None = None
        #: KYO-940: the open calls the transcript does not hold yet, as last announced.
        self._pending: list[dict] = []
        self._facts: dict | None = None
        #: KYO-770: the etag of the session's task list as last announced; None for no list.
        self._agenda: str | None = None
        #: KYO-798: the etag of the session's composer draft as last announced.
        self._draft: str | None = None
        self._next_follow = 0.0
        self._last_error: str | None = None
        #: Set by the hub when this reader is taken out of use; it then sends nothing more.
        self.retired = False
        #: When the reading thread was last seen moving, on the monotonic clock.
        self.beat = time.monotonic()
        #: The transcript's offset as of the last pass whose rows were sent.
        self._offset = 0
        #: Frames of a pass that follows a failed one, kept until the pass is known to have
        #: succeeded so that ``resumed`` goes out before them.
        self._kept: list[bytes] | None = None

    def start_once(self) -> None:
        """Read the baseline and start sampling; a later subscriber waits for the first."""
        with self._start_lock:
            if self._failure is not None:
                raise Refusal(*self._failure)
            if self._thread is not None:
                return
            try:
                self._live = self.project.open_live(self.session_id)
                update = self._live.refresh()
            except Refusal as refusal:
                self._failure = (refusal.status, str(refusal))
                raise
            except (KyoseiError, OSError, subprocess.SubprocessError) as exc:
                self._failure = (500, f"session {self.session_id} could not be read: {exc}")
                raise Refusal(*self._failure) from exc
            self.session_id = update.session_id
            self._position.feed(_lists(update.delta))
            self._screen = _screen_json(update.screen)
            self._terminal = _terminal_json(update.terminal)
            self._reply = update.reply_in_progress
            self._pending = _pending_calls_json(self._live)
            self._facts = _facts_json(self._live.facts())
            self._agenda = _agenda_etag(self.project.environ, self.session_id)
            self._draft = _draft_etag(self.project.environ, self.session_id)
            self._offset = self._live.transcript.offset
            self._next_follow = time.monotonic() + PANELESS_FOLLOW_SECONDS
            self.beat = time.monotonic()
            self._thread = threading.Thread(target=self._run, name=_SAMPLER_THREAD, daemon=True)
            self._thread.start()

    def join(self, sub: Subscriber) -> bool:
        """Add ``sub`` with the session's current state as its first event.

        False when this reader was retired first, so that ``sub`` is not answered from it.
        A reader whose last pass failed says so after ``ready``, which is built from what it
        last read.
        """
        with self.lock:
            if self.retired:
                return False
            sub.put(self._ready())
            failing = self._last_error
            if failing is not None:
                sub.put(frame("error", {"error": failing}))
            sub.joined = True
            return True

    def stopped(self) -> str | None:
        """Why this reader is no longer reading, or None while it is.

        A reader stopped by its last subscriber leaving has left the hub already and is not
        asked.
        """
        thread = self._thread
        if thread is None or self.hub.stopping.is_set():
            return None  # still reading its baseline, or ending with the server
        if not thread.is_alive():
            return "its thread has ended"
        quiet = time.monotonic() - self.beat
        if quiet > self.hub.stall_seconds():
            return f"its last pass has not finished in {quiet:.0f} seconds"
        return None

    def _ready(self) -> bytes:
        live = self._live
        assert live is not None
        return frame(
            "ready",
            {
                "session_id": self.session_id,
                "cursor": self._position.cursor,
                "pane": _pane_json(live.pane_lookup),
                "screen": self._screen,
                "terminal": self._terminal,
                "reply_in_progress": self._reply,
                "pending_tool_calls": self._pending,
                "facts": self._facts,
                "held": self.hub.held(self.session_id),
                "agenda": {"etag": self._agenda},
                "draft": {"etag": self._draft},
            },
            event_id=self._position.cursor,
        )

    def _broadcast(self, chunk: bytes) -> None:
        with self.lock:
            if self.retired:
                return
            if self._kept is not None:
                self._kept.append(chunk)
                return
            self._send(chunk)

    def _send(self, chunk: bytes) -> None:
        for sub in self.subs:
            if sub.joined:
                sub.put(chunk)

    def _release(self, first: bytes | None = None) -> None:
        """Send ``first`` and then the frames kept during a pass."""
        with self.lock:
            kept, self._kept = self._kept or [], None
            if self.retired:
                return
            for chunk in ([] if first is None else [first]) + kept:
                self._send(chunk)

    def _run(self) -> None:
        try:
            self._loop()
        except BaseException as exc:  # noqa: BLE001 - whatever ends the thread is reported
            self.hub.retire(
                self,
                f"the reader of session {self.session_id} stopped on an error it does not "
                f"expect ({type(exc).__name__}: {exc})",
                "".join(traceback.format_exception(exc)),
            )

    def _loop(self) -> None:
        while not self.stop.wait(self.hub.sample_seconds()):
            if self.hub.stopping.is_set():
                return
            self.beat = time.monotonic()
            self.ticks += 1
            failing = self._last_error is not None
            if failing:
                with self.lock:
                    self._kept = []
            try:
                try:
                    self._tick()
                except BaseException:
                    self._release()
                    raise
            except (KyoseiError, OSError, subprocess.SubprocessError) as exc:
                message = f"session {self.session_id} could not be sampled: {exc}"
                if message != self._last_error:
                    self._last_error = message
                    self._broadcast(frame("error", {"error": message}))
            else:
                self._last_error = None
                self._release(
                    frame("resumed", {"session_id": self.session_id}) if failing else None
                )
            self.beat = time.monotonic()

    def _tick(self) -> None:
        live = self._live
        assert live is not None
        # The offset is the one held from the last pass that got this far, and not the
        # transcript's own, which a pass that failed after reading has already moved.
        previous_id, previous_offset = self.session_id, self._offset
        if live.pane is not None or live.unreported or time.monotonic() >= self._next_follow:
            self._next_follow = time.monotonic() + PANELESS_FOLLOW_SECONDS
            update = live.refresh()
            lists, screen, words, reply, followed = (
                _lists(update.delta),
                update.screen,
                update.terminal,
                update.reply_in_progress,
                update.followed_clear,
            )
            # KYO-1000: a look a prompt held for this session can count as its first.
            self.hub.saw(live.session_id, screen)
        else:
            lists, screen, words, reply, followed = (
                _lists(live.transcript.read()),
                None,
                None,
                None,
                False,
            )
        self.session_id = live.session_id
        self._offset = live.transcript.offset
        if followed:
            self._position = _Position()
            self.hub.alias(self, self.session_id)
            self._broadcast(
                frame(
                    "session",
                    {
                        "session_id": self.session_id,
                        "previous_session_id": previous_id,
                        "followed_clear": True,
                    },
                )
            )
        elif live.transcript.offset < previous_offset:
            self._position = _Position()
            self._broadcast(frame("reset", {"session_id": self.session_id}))
        self._position.feed(lists)
        # KYO-940: the question the session's hook saved, while the transcript lacks its call.
        # It is no object of the transcript, so the cursor does not count it, and a frame
        # that carries only a change to it has the cursor of the frame before.
        now_pending = _pending_calls_json(live)
        pending_changed = now_pending != self._pending
        self._pending = now_pending
        if any(lists) or pending_changed:
            cursor = self._position.cursor
            self._broadcast(
                frame(
                    "transcript",
                    {
                        "session_id": self.session_id,
                        "cursor": cursor,
                        **objects_json(lists, live),
                        **_sent_files(self.project.paths, self.session_id, lists[2]),
                        **({"pending_tool_calls": now_pending} if pending_changed else {}),
                    },
                    event_id=cursor,
                )
            )
        # A permission-mode row is none of the lists, and a change of mode has to reach the strip.
        # So is a running subagent's edit, which reaches only that subagent's own file.
        held = self._facts or {}
        if (
            any(lists)
            or followed
            or live.transcript.latest_permission_mode != held.get("permission_mode")
            or _lines_json(live.lines_changed()) != held.get("lines")
            # KYO-714: the account's limits move with any session's reply, not only this one's.
            or (
                self._facts is not None
                and session_layer.read_limits(live.environ) != held.get("limits")
            )
            # KYO-1012: a program outside Kyosei rewrites the per-model windows at its own pace.
            or (
                self._facts is not None
                and session_layer.read_model_windows(live.environ) != held.get("model_windows")
            )
            or (
                self._facts is not None
                and session_layer.read_model_windows_at_start(live.session_id, live.environ)
                != held.get("model_windows_at_start")
            )
            # KYO-715: a session's prompt cache is saved by its status line, which no
            # transcript row announces, so a saved change is looked for on each tick too.
            or (
                self._facts is not None
                and session_layer.read_cache(live.session_id, live.environ) != held.get("cache")
            )
            or (
                self._facts is not None
                and session_layer.read_weekly_at_start(live.session_id, live.environ)
                != held.get("weekly_at_start")
            )
            # KYO-974: a login ends or is renewed with no row of this session's transcript.
            or (self._facts is not None and live.logged_out() != held.get("logged_out"))
        ):
            now_facts = _facts_json(live.facts())
            if now_facts != self._facts:
                self._facts = now_facts
                self._broadcast(frame("facts", {"session_id": self.session_id, "facts": now_facts}))
        now_screen = _screen_json(screen)
        if now_screen != self._screen:
            self._screen = now_screen
            self._broadcast(frame("screen", {"session_id": self.session_id, "screen": now_screen}))
        now_terminal = _terminal_json(words)
        if now_terminal != self._terminal:
            self._terminal = now_terminal
            self._broadcast(
                frame("terminal", {"session_id": self.session_id, "terminal": now_terminal})
            )
        if reply != self._reply:
            self._reply = reply
            self._broadcast(frame("reply", {"session_id": self.session_id, "text": reply}))
        # KYO-770: the list is saved by a device's PUT and by the orchestrator's `kyo agenda`,
        # a process this server is not told about, so a change is looked for on each tick.
        now_agenda = _agenda_etag(self.project.environ, self.session_id)
        if now_agenda != self._agenda:
            self._agenda = now_agenda
            self._broadcast(
                frame("agenda", {"session_id": self.session_id, "etag": now_agenda})
            )
        # KYO-798: a draft saved from one device is announced to the others following the
        # session, which then read it. A move the server makes between drafts is a save too.
        now_draft = _draft_etag(self.project.environ, self.session_id)
        if now_draft != self._draft:
            self._draft = now_draft
            self._broadcast(frame("draft", {"session_id": self.session_id, "etag": now_draft}))


class SessionHub:
    """The server's samplers: one per subscribed session, however many clients subscribe."""

    def __init__(self, server: Any) -> None:
        self.server = server
        self.stopping: threading.Event = server.stopping
        self._lock = threading.Lock()
        self._samplers: dict[tuple[str, str], _Sampler] = {}

    def sample_seconds(self) -> float:
        return self.server.session_sample_seconds

    def stall_seconds(self) -> float:
        return self.server.session_stall_seconds

    def subscribe(self, project: ProjectSessions, session_id: str) -> Subscriber:
        """A subscriber to ``session_id``, or the refusal that session deserves.

        Must be matched by :meth:`unsubscribe`, which stops the sampler on the last one. A
        sampler that has stopped reading is retired here and a new one started, so that a
        subscriber is never answered with what a stopped reader last saw (KYO-728).
        """
        project.require(session_id)
        key = (project.root, session_id)
        while True:
            sub = Subscriber()
            with self._lock:
                sampler = self._samplers.get(key)
                why = None if sampler is None else sampler.stopped()
                if why is None:
                    if sampler is None:
                        sampler = _Sampler(self, project, session_id)
                        self._samplers[key] = sampler
                    sub.sampler = sampler
                    with sampler.lock:
                        # Held so the sampler is not stopped while it starts.
                        sampler.subs.add(sub)
            if why is not None:
                assert sampler is not None
                self.retire(sampler, f"the reader of session {session_id} stopped: {why}")
                continue
            try:
                sampler.start_once()
            except Refusal:
                self.unsubscribe(sub)
                raise
            if sampler.join(sub):
                return sub
            self.unsubscribe(sub)  # retired while this subscriber was joining

    def retire(self, sampler: _Sampler, why: str, detail: str = "") -> None:
        """Take a sampler that has stopped reading out of use, once, and say so.

        Its subscribers are sent an ``error`` frame with ``stopped`` and their streams are
        ended, and it is logged with ``detail`` (a traceback). Its thread, if it is stuck
        and not dead, ends when its pass returns and sends nothing in the meantime.
        """
        with self._lock:
            with sampler.lock:
                if sampler.retired:
                    return
                chunk = frame("error", {"error": why, "stopped": True})
                sampler._send(chunk)
                sampler.retired = True
                for sub in sampler.subs:
                    sub.ended = True
            for key in sampler.keys:
                if self._samplers.get(key) is sampler:
                    del self._samplers[key]
            sampler.stop.set()
        self.server.log_stream.write(
            f"kyo serve: {why}; its streams were ended and the next subscriber starts a new "
            f"reader\n{detail}"
        )

    def check(self, sub: Subscriber) -> None:
        """Retire ``sub``'s sampler if it has stopped reading (asked by an idle stream)."""
        sampler = sub.sampler
        if sampler is None or sampler.retired:
            return
        why = sampler.stopped()
        if why is not None:
            self.retire(sampler, f"the reader of session {sampler.session_id} stopped: {why}")

    def alias(self, sampler: _Sampler, session_id: str) -> None:
        """A session that moved on ``/clear``: a subscriber to its new id joins this sampler."""
        with self._lock:
            key = (sampler.project.root, session_id)
            self._samplers[key] = sampler
            sampler.keys.add(key)

    def unsubscribe(self, sub: Subscriber) -> None:
        sampler = sub.sampler
        if sampler is None:
            return
        with self._lock:
            with sampler.lock:
                sampler.subs.discard(sub)
                last = not sampler.subs
            if last:
                for key in sampler.keys:
                    if self._samplers.get(key) is sampler:
                        del self._samplers[key]
                sampler.stop.set()

    def held(self, session_id: str) -> dict | None:
        """The session's held message as a stream states it: no text (KYO-703)."""
        return self.server.held_messages.announced(session_id)

    def saw(self, session_id: str, screen: Any) -> None:
        """Tell the held messages what a sampler's look at a screen found (KYO-1000)."""
        self.server.held_messages.saw(session_id, screen)

    def announce(self, session_id: str, chunk: bytes) -> None:
        """Send an event to every subscriber of ``session_id``, under any id it is known by."""
        with self._lock:
            found = {id(s): s for key, s in self._samplers.items() if key[1] == session_id}
        for sampler in found.values():
            sampler._broadcast(chunk)

    def samplers(self) -> list[_Sampler]:
        """The running samplers, each once (for ``kyo serve``'s own tests)."""
        with self._lock:
            return list({id(s): s for s in self._samplers.values()}.values())


def stream(
    project: ProjectSessions,
    session_id: str,
    sub: Subscriber,
    given: Cursor | None,
    write: Callable[[bytes], None],
    stopping: threading.Event,
    client_gone: Callable[[], bool],
    *,
    keepalive_seconds: float,
) -> None:
    """Write ``sub``'s events to ``write`` until the client leaves, the server stops or the
    session's reader is retired.

    A cursor is honoured from a fresh read of the transcript, since the sampler keeps only
    the session's position. Objects read there can also arrive from the sampler, and a client
    keys every object by its id, so a repeat replaces an object with itself.
    """
    idle = 0.0
    try:
        write(OPENING)
        if given is not None:
            _catch_up(project, session_id, given, write)
        while not stopping.is_set() and not sub.overflowed and not client_gone():
            try:
                chunk = sub.queue.get(timeout=_CLIENT_CHECK_SECONDS)
            except queue.Empty:
                if sub.ended:  # the reader was retired, and what it sent has been written
                    return
                if sub.sampler is not None:
                    sub.sampler.hub.check(sub)
                idle += _CLIENT_CHECK_SECONDS
                if idle >= keepalive_seconds:
                    write(KEEPALIVE)
                    idle = 0.0
                continue
            write(chunk)
            idle = 0.0
    except OSError:  # the client went away: a broken pipe or a reset
        return


def _catch_up(
    project: ProjectSessions, session_id: str, given: Cursor, write: Callable[[bytes], None]
) -> None:
    """Send what the transcript holds past ``given``."""
    try:
        document = project.turns(session_id, given)
    except Refusal as refusal:
        write(frame("error", {"error": str(refusal)}))
        return
    write(frame("transcript", document, event_id=document["cursor"]))
