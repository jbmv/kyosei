"""The Mac app's check harness: a test server, a check build, and the channel between them.

A run starts the real ``kyo serve`` over a temporary store, starts the check build of the Mac
app (``package.sh check``) against it, and drives and reads the app through the check channel
the build listens on (``Sources/KyoseiMac/CheckChannel.swift``). It needs no permission from
the system: the app acts on itself and takes its own screenshots.

WHAT A RUN IS KEPT FROM. A run happens on a machine a person is using, which also runs their
own ``kyo serve``, their sessions in tmux and the installed app.

- The server's ``KYOSEI_HOME``, ``CLAUDE_CONFIG_DIR`` and ``HOME`` are directories of the run,
  so the registry of projects, the device tokens, drafts and transcripts are the run's own.
- The first ``tmux`` on the server's ``PATH`` is a wrapper (:func:`write_tmux_wrapper`). The
  server asks two fixed tmux servers for panes, ``-L default`` and ``-L kyosei``, which are
  the person's own; the wrapper maps both to a private socket in the run's directory, refuses
  every other call, and logs each call with what it did.
- The app is the check build, which has its own bundle identifier and so its own settings,
  reads its server and its token from the environment alone, and refuses to start without a
  server. ``CFFIXED_USER_HOME`` moves the page's storage into the run's directory.
- The session behind the server is a script (``scripted_session.py``, KYO-946), started by
  the server's own Start route in a pane of the private tmux server. No ``claude`` is started.
- The app is started as an accessory app and is never asked to come to the front, and the app
  in front is sampled through the run (``frontmost.py``, KYO-945).
- The run stops only the processes it started, by the process objects it holds.

The harness is outside ``tests/``, the only path ``pyproject.toml`` collects, so ``make test``
and CI do not run it. ``make app-check`` does.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import html
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import frontmost

HERE = Path(__file__).resolve().parent
APPLE = HERE.parent
REPO = APPLE.parent.parent
CHECK_APP = APPLE / ".build" / "package-check" / "KyoseiCheck.app"
CHECK_EXECUTABLE = CHECK_APP / "Contents" / "MacOS" / "KyoseiCheck"
CHECK_IDENTIFIER = "dev.kyosei.apple.check"
SHIPPED_IDENTIFIER = "dev.kyosei.apple"
MARKER = b"KYOSEI_CHECK_SOCKET"

#: The program that stands in for a Claude Code session (KYO-946).
SCRIPTED_SESSION = HERE / "scripted_session.py"

#: The tmux servers ``kyo serve`` asks for panes (``claude_code_pane.PANE_SOCKETS``), which the
#: wrapper maps to the run's private socket.
MAPPED_SOCKETS = ("default", "kyosei")

#: Where the check build's window is put, as ``x,y,width,height`` in screen points, unless the
#: environment of the run says otherwise.
DEFAULT_FRAME = "60,60,1180,860"

#: Every permission a device token can carry, so that the app under test is refused nothing.
#: ``config`` (KYO-956) is granted to the check build's device inside the run's own
#: ``KYOSEI_HOME``, by ``kyo devices issue`` in the run's environment, and nowhere else.
PERMISSIONS = ("send", "notes", "start", "terminal", "files", "config")

LSREGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework"
    "/Support/lsregister"
)


class CheckError(AssertionError):
    """The harness could not do what a scenario asked of it."""


# ------------------------------------------------------------------------- the tmux wrapper


def write_tmux_wrapper(
    directory: Path, *, real_tmux: str | None, socket_path: Path, log: Path
) -> Path:
    """Write the ``tmux`` the test server finds first on its ``PATH``, and return its path.

    A call that begins ``-L default`` or ``-L kyosei`` is run by the real tmux against the
    private socket, with those two arguments replaced by ``-S <socket>`` and no configuration
    file read. Any other call is refused with status 1: one that names another socket, and
    one that names none, which tmux would send to the server ``$TMUX`` or its default names.
    Each call is one line of the log: ``mapped`` or ``refused``, a tab, the socket it reached
    or ``-``, a tab, and the arguments it was given.

    With no tmux installed the wrapper refuses everything, which a server that finds no pane
    reads as no session.
    """
    directory.mkdir(parents=True, exist_ok=True)
    wrapper = directory / "tmux"
    names = "|".join(f'"-L {name}"' for name in MAPPED_SOCKETS)
    mapped = (
        f'    printf \'mapped\\t%s\\t%s\\n\' "{socket_path}" "$*" >> "{log}"\n'
        "    shift 2\n"
        "    unset TMUX TMUX_PANE TMUX_TMPDIR\n"
        f'    exec "{real_tmux}" -S "{socket_path}" -f /dev/null "$@"\n'
        if real_tmux
        else f'    printf \'refused\\t-\\t%s\\n\' "$*" >> "{log}"\n    exit 1\n'
    )
    wrapper.write_text(
        "#!/bin/sh\n"
        "# Written by the Mac app's check harness (apps/apple/check/harness.py).\n"
        'case "${1:-} ${2:-}" in\n'
        f"  {names})\n"
        f"{mapped}"
        "    ;;\n"
        "esac\n"
        f'printf \'refused\\t-\\t%s\\n\' "$*" >> "{log}"\n'
        'echo "tmux (check harness wrapper): refused; only -L default and -L kyosei are '
        "mapped, to the run's private socket\" >&2\n"
        "exit 1\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return wrapper


@dataclass(frozen=True)
class TmuxCall:
    verdict: str
    socket: str
    arguments: str


def read_tmux_log(log: Path) -> list[TmuxCall]:
    """Every call the wrapper took, in order."""
    if not log.exists():
        return []
    calls = []
    for line in log.read_text(encoding="utf-8").splitlines():
        verdict, _, rest = line.partition("\t")
        reached, _, arguments = rest.partition("\t")
        calls.append(TmuxCall(verdict, reached, arguments))
    return calls


def calls_reaching_another_socket(log: Path, socket_path: Path) -> list[TmuxCall]:
    """The logged calls that were neither refused nor sent to the private socket."""
    return [
        call
        for call in read_tmux_log(log)
        if not (
            (call.verdict == "refused" and call.socket == "-")
            or (call.verdict == "mapped" and call.socket == str(socket_path))
        )
    ]


# ------------------------------------------------------------------------------ the run


def _short_directory() -> Path:
    """A directory for the run whose path leaves room for a Unix socket's name in it."""
    made = Path(tempfile.mkdtemp(prefix="kyo-check-"))
    if len(str(made)) > 60:
        shutil.rmtree(made)
        made = Path(tempfile.mkdtemp(prefix="kyo-check-", dir="/tmp"))  # noqa: S108
    return made


def _scrubbed(environ: dict[str, str]) -> dict[str, str]:
    """The environment without what would point a process at the person's own state."""
    dropped = ("TMUX", "KYOSEI_", "CLAUDE", "VIRTUAL_ENV", "__CFBundleIdentifier", "XPC_")
    return {name: value for name, value in environ.items() if not name.startswith(dropped)}


@dataclass
class Run:
    """One run's directory and the processes it started."""

    directory: Path = field(default_factory=_short_directory)
    started: list[subprocess.Popen] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.directory.chmod(0o700)
        self.home = self.directory / "home"
        self.kyosei_home = self.directory / "kyosei-home"
        self.claude = self.directory / "claude"
        self.bin = self.directory / "bin"
        self.tmux_socket = self.directory / "tmux.sock"
        self.tmux_log = self.directory / "tmux.log"
        for made in (
            self.home,
            self.kyosei_home,
            self.claude / "sessions",
            self.claude / "projects",
        ):
            made.mkdir(parents=True, exist_ok=True)
        self.script = self.directory / "script.json"
        self.session_log = self.directory / "session.jsonl"
        self.real_tmux = shutil.which("tmux")
        self.wrapper = write_tmux_wrapper(
            self.bin, real_tmux=self.real_tmux, socket_path=self.tmux_socket, log=self.tmux_log
        )

    def server_environment(self) -> dict[str, str]:
        """The environment of the test server and of every ``kyo`` command of the run."""
        return {
            **_scrubbed(dict(os.environ)),
            "HOME": str(self.home),
            "KYOSEI_HOME": str(self.kyosei_home),
            "CLAUDE_CONFIG_DIR": str(self.claude),
            # The wrapper first, then the system's own directories and nothing else.
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Check Harness",
            "GIT_AUTHOR_EMAIL": "check@example.invalid",
            "GIT_COMMITTER_NAME": "Check Harness",
            "GIT_COMMITTER_EMAIL": "check@example.invalid",
        }

    def kyo(self, *arguments: str, cwd: Path, stdin: str | None = None) -> str:
        """Run one ``kyo`` command of this checkout in the run's environment."""
        done = subprocess.run(  # noqa: S603 - this interpreter and this checkout's kyosei
            [sys.executable, "-m", "kyosei", *arguments],
            cwd=cwd,
            env=self.server_environment(),
            input=stdin,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if done.returncode != 0:
            raise CheckError(f"kyo {' '.join(arguments)} exited {done.returncode}: {done.stderr}")
        return done.stdout

    def git(self, *arguments: str, cwd: Path) -> str:
        done = subprocess.run(  # noqa: S603
            ["/usr/bin/git", *arguments],
            cwd=cwd,
            env=self.server_environment(),
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return done.stdout

    def tmux(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """Run tmux against the run's private server, named by its socket and nothing else."""
        if not self.real_tmux:
            raise CheckError("no tmux is installed, so the run has no private server")
        return subprocess.run(  # noqa: S603
            [self.real_tmux, "-S", str(self.tmux_socket), "-f", os.devnull, *arguments],
            env=_scrubbed(dict(os.environ)),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def use_script(
        self, script: dict[str, Any] | None = None, *, trust_prompt: bool = False
    ) -> None:
        """Make the scripted session what the server's Start route starts, playing ``script``.

        With ``trust_prompt`` the session opens on Claude Code's workspace-trust dialog and
        records nothing until it is answered (``scripted_session.py``, THE START).

        Written to the run's own ``settings.yml``: ``serve_send``, so that the server types a
        prompt into the session, and ``orchestrator_command``, the program a start runs. The
        command names this checkout's interpreter and the run's directories outright, since
        the pane's login shell builds an environment of its own.
        """
        import scripted_session

        scripted_session.check_script(script or {})
        self.script.write_text(json.dumps(script or {}), encoding="utf-8")
        command = [
            sys.executable,
            str(SCRIPTED_SESSION),
            "--script",
            str(self.script),
            "--config",
            str(self.claude),
            "--kyosei-home",
            str(self.kyosei_home),
            "--log",
            str(self.session_log),
            *(["--trust-prompt"] if trust_prompt else []),
        ]
        (self.kyosei_home / "settings.yml").write_text(
            f"serve_send: true\norchestrator_command: {json.dumps(command)}\n", encoding="utf-8"
        )

    def session_events(self, event: str | None = None) -> list[dict[str, Any]]:
        """What the scripted session logged, in order; one kind of event if named."""
        rows = [json.loads(line) for line in each_line(self.session_log) if line.strip()]
        return [row for row in rows if event is None or row["event"] == event]

    def stop(self) -> None:
        """Stop what the run started and nothing else, then remove the run's directory."""
        for process in reversed(self.started):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
        # A tmux server exists on the private socket only if a mapped call started one. It
        # is the run's own, and it is addressed by its socket and by nothing else.
        if self.real_tmux and self.tmux_socket.exists():
            subprocess.run(  # noqa: S603
                [self.real_tmux, "-S", str(self.tmux_socket), "kill-server"],
                env=_scrubbed(dict(os.environ)),
                capture_output=True,
                timeout=10,
                check=False,
            )
        shutil.rmtree(self.directory, ignore_errors=True)


# ------------------------------------------------------------------------------ the server


@dataclass
class Server:
    run: Run
    project: Path
    name: str
    process: subprocess.Popen
    url: str
    log: Path
    version: str
    token: str

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)

    def ask(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        timeout: float = 30,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        """One request to a route of the project, with the run's device token."""
        request = urllib.request.Request(  # noqa: S310 - the test server's own address
            f"{self.url}/v1/projects/{self.name}/{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                **(headers or {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as answer:  # noqa: S310
                return answer.status, json.loads(answer.read() or b"null")
        except urllib.error.HTTPError as refusal:
            raw = refusal.read()
            try:
                return refusal.code, json.loads(raw)
            except ValueError:
                return refusal.code, raw.decode("utf-8", "replace")

    def of(self, project: Path) -> Server:
        """The same server, asked about another of the projects it serves."""
        return dataclasses.replace(self, project=project, name=project.name)

    def get(self, path: str) -> Any:
        status, document = self.ask("GET", path)
        if status != 200:
            raise CheckError(f"GET {path} answered {status}: {document}")
        return document

    def live_session(self) -> dict[str, Any] | None:
        """The project's live session with a pane, as the server lists it, or None."""
        for row in self.get("sessions")["sessions"]:
            if row.get("live") and row.get("has_pane"):
                return row
        return None

    def start_session(self, *, deadline: float = 30.0) -> dict[str, Any]:
        """Start the project's session through the server's Start route, and wait until the
        server lists it as live with a pane. Returns the route's answer and the listed row."""
        status, started = self.ask("POST", "orchestrator/start", {})
        if status != 200:
            raise CheckError(f"the Start route answered {status}: {started}")
        row = poll("the server to list the started session as live", self.live_session,
                   deadline=deadline)  # fmt: skip
        return {"started": started, "row": row}

    def events(self, session_id: str) -> Events:
        """Subscribe to the session's event stream; the frames are collected as they arrive."""
        return Events(self, session_id)


class Events:
    """A subscriber to ``sessions/{id}/events``, reading frames on a thread of its own."""

    def __init__(self, server: Server, session_id: str) -> None:
        address = urllib.parse.urlsplit(server.url)
        self.connection = http.client.HTTPConnection(
            address.hostname or "", address.port, timeout=60
        )
        self.connection.request(
            "GET",
            f"/v1/projects/{server.name}/sessions/{session_id}/events",
            headers={"Authorization": f"Bearer {server.token}"},
        )
        # Kept so that closing can end a read that is waiting for the next frame.
        self.socket = self.connection.sock
        self.stream = self.connection.getresponse()
        if self.stream.status != 200:
            raise CheckError(f"the event stream answered {self.stream.status}")
        #: Each frame as ``(wall clock, event, data)``, in the order it arrived.
        self.frames: list[tuple[float, str, Any]] = []
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self) -> None:
        event, data = "", ""
        try:
            for raw in self.stream:
                line = raw.decode("utf-8").rstrip("\n")
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    data = line[6:]
                elif not line and event:
                    self.frames.append((time.time(), event, json.loads(data) if data else None))
                    event, data = "", ""
        except (OSError, ValueError, http.client.HTTPException):
            return

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.socket.shutdown(socket.SHUT_RDWR)
        self.thread.join(timeout=5)
        with contextlib.suppress(OSError):
            self.connection.close()


def make_project(run: Run, name: str = "checked", prefix: str = "CHK") -> Path:
    """A git repository with a Kyosei store in it, registered under the run's own home."""
    project = run.directory / name
    project.mkdir()
    run.git("init", "-q", "-b", "main", ".", cwd=project)
    run.kyo("init", ".", "--in-repo", "--prefix", prefix, "--read-transcripts", "yes", cwd=project)
    return project


def commit_all(run: Run, project: Path, message: str) -> None:
    run.git("add", "-A", cwd=project)
    run.git("commit", "-q", "-m", message, cwd=project)


def start_server(
    run: Run, project: Path, *, permissions: tuple[str, ...] = PERMISSIONS, deadline: float = 30.0
) -> Server:
    """Start ``kyo serve`` on a free port over ``project`` and issue a device token for it."""
    log = run.directory / "serve.log"
    token = run.kyo(
        "devices",
        "issue",
        "check-harness",
        "--token-only",
        *[part for permission in permissions for part in ("--permission", permission)],
        cwd=project,
    ).strip()
    with log.open("wb") as stream:
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "kyosei", "serve", "--port", "0"],
            cwd=project,
            env=run.server_environment(),
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
    run.started.append(process)
    end = time.monotonic() + deadline
    marker = "kyo serve: serving "
    while time.monotonic() < end:
        text = log.read_text(encoding="utf-8", errors="replace")
        if marker in text:
            line = next(row for row in text.splitlines() if marker in row)
            address = line.split(marker, 1)[1].split()[0]
            url = address.rsplit("/v1", 1)[0]
            version = line.split("(", 1)[1].rsplit(")", 1)[0] if "(" in line else ""
            return Server(run, project, project.name, process, url, log, version, token)
        if process.poll() is not None:
            raise CheckError(f"kyo serve exited {process.returncode} before serving:\n{text}")
        time.sleep(0.05)
    process.terminate()
    raise CheckError(
        f"kyo serve did not say it was serving within {deadline} s:\n{log.read_text()}"
    )


# ------------------------------------------------------------------------------ the channel


class ChannelError(CheckError):
    """A request the app answered with ``ok: false``."""


class Channel:
    """The runner's end of the check channel: one request and one answer at a time."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.connect(str(path))
        self.buffer = b""
        self.count = 0

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.socket.close()

    def request(self, op: str, *, timeout: float = 30.0, **fields: Any) -> Any:
        self.count += 1
        body = {"op": op, "id": self.count, **fields}
        self.socket.settimeout(timeout)
        self.socket.sendall(json.dumps(body).encode("utf-8") + b"\n")
        while b"\n" not in self.buffer:
            chunk = self.socket.recv(65536)
            if not chunk:
                raise CheckError(f"the app closed the channel before answering {op}")
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b"\n")
        answer = json.loads(line)
        if answer.get("id") != self.count:
            raise CheckError(
                f"the answer to request {self.count} carried the id {answer.get('id')}"
            )
        if not answer.get("ok"):
            raise ChannelError(f"{op}: {answer.get('error')}")
        return answer.get("value")

    def eval(self, script: str, **arguments: Any) -> Any:
        """Run ``script``, the body of an async function, in the page, and return its value."""
        return self.request("eval", script=script, args=arguments)

    def wait(self, what: str, script: str, *, deadline: float = 15.0, **arguments: Any) -> Any:
        """Ask ``script`` until its value is truthy; every wait of a scenario is a condition
        asked of the page with a limit, and none is a sleep."""
        end = time.monotonic() + deadline
        value = None
        while time.monotonic() < end:
            value = self.eval(script, **arguments)
            if value:
                return value
            time.sleep(0.1)
        raise CheckError(f"waited {deadline} s for {what}; the last answer was {value!r}")


# ------------------------------------------------------------------------------ the app


def executable_digest(executable: Path = CHECK_EXECUTABLE) -> str:
    return hashlib.sha256(executable.read_bytes()).hexdigest()


def require_check_build(app: Path = CHECK_APP) -> Path:
    """The check build's executable, after checking that it is one.

    The bundle's identifier is read from its ``Info.plist`` and the marker from its
    executable, so that a run can never start the shipped app, whose settings are the
    person's own, by being pointed at the wrong bundle.
    """
    executable = app / "Contents" / "MacOS" / "KyoseiCheck"
    if not executable.exists():
        raise CheckError(f"no check build at {app}; build it with `sh apps/apple/package.sh check`")
    identifier = subprocess.run(  # noqa: S603
        [
            "/usr/libexec/PlistBuddy",
            "-c",
            "Print :CFBundleIdentifier",
            str(app / "Contents" / "Info.plist"),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if identifier != CHECK_IDENTIFIER:
        raise CheckError(f"{app} has the identifier {identifier}, not {CHECK_IDENTIFIER}")
    if MARKER not in executable.read_bytes():
        raise CheckError(f"{executable} holds no check channel; it is not a check build")
    return executable


def forget_settings() -> None:
    """Delete the check build's own defaults, so that a scenario starts from none.

    The domain is the check build's and never the shipped app's: the name is a constant of
    this module, and the shipped app's differs from it.
    """
    assert CHECK_IDENTIFIER != SHIPPED_IDENTIFIER and CHECK_IDENTIFIER.endswith(".check")
    subprocess.run(  # noqa: S603
        ["/usr/bin/defaults", "delete", CHECK_IDENTIFIER], capture_output=True, check=False
    )


def saved_project() -> str | None:
    """The project the check build last showed, as its own defaults hold it, or None."""
    assert CHECK_IDENTIFIER != SHIPPED_IDENTIFIER and CHECK_IDENTIFIER.endswith(".check")
    done = subprocess.run(  # noqa: S603
        ["/usr/bin/defaults", "read", CHECK_IDENTIFIER, "project"],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip() if done.returncode == 0 else None


def save_project(name: str) -> None:
    """Set the project the check build shows when its run names none, in its own defaults
    domain, which is the only one this module ever writes."""
    assert CHECK_IDENTIFIER != SHIPPED_IDENTIFIER and CHECK_IDENTIFIER.endswith(".check")
    subprocess.run(  # noqa: S603
        ["/usr/bin/defaults", "write", CHECK_IDENTIFIER, "project", "-string", name],
        capture_output=True,
        check=True,
    )


#: For each check build a run has ended: how often it became the active app and how many
#: menus it tracked on the screen, as its channel counted them.
FRONT_TAKEN: list[dict[str, Any]] = []


@dataclass
class App:
    process: subprocess.Popen
    channel: Channel
    log: Path
    #: Seconds from starting the executable to the channel answering with a window.
    launch_seconds: float
    #: Whether the run asked this app to come to the front.
    asked_to_activate: bool = False

    def quit(self, *, deadline: float = 15.0, at_once: bool = False) -> int:
        """End the app as its Quit item does, and return its exit status. What the app says
        it did to the front is read first and kept in :data:`FRONT_TAKEN` (KYO-945), unless
        ``at_once``, which sends the quit as the very next request and reads nothing."""
        if not at_once:
            with contextlib.suppress(CheckError, OSError):
                state = self.channel.request("state")
                FRONT_TAKEN.append(
                    {
                        "pid": self.process.pid,
                        "asked_to_activate": self.asked_to_activate,
                        "became_active": state.get("became_active"),
                        "menus_on_screen": state.get("menus_on_screen"),
                    }
                )
        with contextlib.suppress(CheckError, OSError):
            self.channel.request("quit")
        self.channel.close()
        try:
            return self.process.wait(timeout=deadline)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                return self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                return self.process.wait(timeout=5)


def start_app(
    run: Run,
    server: Server,
    *,
    project: str | None = None,
    frame: str | None = None,
    activate: bool = False,
    deadline: float = 30.0,
) -> App:
    """Start the check build against ``server`` and wait for its channel and its window."""
    executable = require_check_build()
    channel_path = run.directory / "channel.sock"
    user_home = run.directory / "app-home"
    user_home.mkdir(exist_ok=True)
    log = run.directory / "app.log"
    environment = {
        **_scrubbed(dict(os.environ)),
        "KYOSEI_SERVE_URL": server.url,
        "KYOSEI_CHECK_SOCKET": str(channel_path),
        "KYOSEI_CHECK_TOKEN": server.token,
        "KYOSEI_CHECK_FRAME": frame or os.environ.get("KYOSEI_CHECK_FRAME") or DEFAULT_FRAME,
        # Measured in the proposal (KYO-942): this moves WebKit's storage, and so the
        # page's saved state, under the directory named.
        "CFFIXED_USER_HOME": str(user_home),
    }
    if project is not None:
        environment["KYOSEI_PROJECT"] = project
    if activate:
        environment["KYOSEI_CHECK_ACTIVATE"] = "1"
    began = time.monotonic()
    with log.open("ab") as stream:
        process = subprocess.Popen(  # noqa: S603
            [str(executable)],
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
    run.started.append(process)
    end = began + deadline
    channel: Channel | None = None
    while time.monotonic() < end:
        if process.poll() is not None:
            raise CheckError(f"the check build exited {process.returncode}:\n{log.read_text()}")
        try:
            channel = channel or Channel(channel_path)
            state = channel.request("state")
        except (OSError, ChannelError):
            time.sleep(0.05)
            continue
        if state.get("bundle") != CHECK_IDENTIFIER:
            process.terminate()
            raise CheckError(f"the app started is {state.get('bundle')}, not {CHECK_IDENTIFIER}")
        return App(process, channel, log, time.monotonic() - began, activate)
    process.terminate()
    raise CheckError(f"the check build gave no window within {deadline} s:\n{log.read_text()}")


def unregister(app: Path = CHECK_APP) -> None:
    """Remove the check build from LaunchServices, so that nothing opens it by mistake."""
    if Path(LSREGISTER).exists():
        subprocess.run([LSREGISTER, "-u", str(app)], capture_output=True, check=False)  # noqa: S603


def leftover_check_builds() -> list[str]:
    """The running processes whose executable is a check build, as ``ps`` lists them."""
    listed = subprocess.run(  # noqa: S603
        ["/bin/ps", "-axo", "pid=,comm="], capture_output=True, text=True, check=True
    ).stdout
    return [row.strip() for row in listed.splitlines() if row.strip().endswith("/KyoseiCheck")]


# ------------------------------------------------------------------------------ reading a PNG


@dataclass
class Picture:
    width: int
    height: int
    channels: int
    rows: list[bytes]

    def pixel(self, x: int, y: int) -> tuple[int, ...]:
        at = x * self.channels
        return tuple(self.rows[y][at : at + self.channels])

    def colours(self, left: int, top: int, right: int, bottom: int) -> set[tuple[int, ...]]:
        """The distinct colours in a rectangle of the picture, alpha left out."""
        found: set[tuple[int, ...]] = set()
        for y in range(max(top, 0), min(bottom, self.height)):
            row = self.rows[y]
            for x in range(max(left, 0), min(right, self.width)):
                at = x * self.channels
                found.add(tuple(row[at : at + 3]))
        return found


def read_png(path: Path) -> Picture:
    """Decode an 8-bit RGB or RGBA PNG that is not interlaced, which is what the app writes."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise CheckError(f"{path} is not a PNG")
    at = 8
    packed = b""
    width = height = depth = kind = interlace = 0
    while at < len(data):
        (length,) = struct.unpack(">I", data[at : at + 4])
        name = data[at + 4 : at + 8]
        body = data[at + 8 : at + 8 + length]
        at += 12 + length
        if name == b"IHDR":
            width, height, depth, kind, _, _, interlace = struct.unpack(">IIBBBBB", body)
        elif name == b"IDAT":
            packed += body
    if depth != 8 or kind not in (2, 6) or interlace:
        raise CheckError(f"{path}: depth {depth}, colour type {kind}, interlace {interlace}")
    channels = 4 if kind == 6 else 3
    stride = width * channels
    raw = zlib.decompress(packed)
    rows: list[bytes] = []
    before = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        method = raw[start]
        line = bytearray(raw[start + 1 : start + 1 + stride])
        if method == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif method == 2:
            for i in range(stride):
                line[i] = (line[i] + before[i]) & 255
        elif method == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + before[i]) >> 1)) & 255
        elif method == 4:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                above = before[i]
                corner = before[i - channels] if i >= channels else 0
                guess = left + above - corner
                nearest = min(
                    (abs(guess - left), 0, left),
                    (abs(guess - above), 1, above),
                    (abs(guess - corner), 2, corner),
                )[2]
                line[i] = (line[i] + nearest) & 255
        rows.append(bytes(line))
        before = line
    return Picture(width, height, channels, rows)


# ------------------------------------------------------------------------------ the result


@dataclass
class Assertion:
    id: str
    text: str
    passed: bool
    detail: str = ""
    screenshot: str | None = None
    look: bool = False


@dataclass
class Scenario:
    """One scenario's assertions and screenshots, written into the run's result."""

    name: str
    title: str
    out: Path
    app: App | None = None
    assertions: list[Assertion] = field(default_factory=list)
    began: float = field(default_factory=time.monotonic)
    seconds: float | None = None
    error: str | None = None

    def snapshot(self, name: str) -> str:
        """A screenshot of the app's window, taken by the app, and its file name."""
        assert self.app is not None
        file = f"{self.name}-{name}.png"
        self.app.channel.request("snapshot", path=str(self.out / file))
        return file

    def check(
        self, id: str, text: str, passed: Any, detail: Any = "", *, look: str | None = None
    ) -> bool:
        """Record one assertion. ``look`` names a screenshot taken now and put beside the
        assertion's text on the review sheet, for what a person judges by eye."""
        shot = self.snapshot(look) if look is not None and self.app is not None else None
        said = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
        self.assertions.append(Assertion(id, text, bool(passed), said, shot, look is not None))
        return bool(passed)

    def failed(self) -> list[Assertion]:
        return [assertion for assertion in self.assertions if not assertion.passed]

    def finish(self) -> None:
        self.seconds = round(time.monotonic() - self.began, 2)

    def document(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "passed": self.error is None and not self.failed() and bool(self.assertions),
            "seconds": self.seconds,
            "error": self.error,
            "assertions": [vars(assertion) for assertion in self.assertions],
        }


def identity(server_version: str) -> dict[str, Any]:
    """What a run tested: the commit, the check build's executable and the server's kyo."""

    def git(*arguments: str) -> str:
        return subprocess.run(  # noqa: S603
            ["/usr/bin/git", *arguments], cwd=REPO, capture_output=True, text=True, check=False
        ).stdout.strip()

    return {
        "commit": git("rev-parse", "HEAD"),
        "tree_is_clean": git("status", "--porcelain") == "",
        "check_build": str(CHECK_APP),
        "check_build_identifier": CHECK_IDENTIFIER,
        "executable_sha256": executable_digest() if CHECK_EXECUTABLE.exists() else None,
        "kyo_serve": server_version,
        "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def front_of_the_run(log: Path | None) -> dict[str, Any]:
    """What the run did to the app in front, and whether the screen was locked (KYO-945).

    ``screen_locked`` is ``throughout``, ``never``, ``part of the run`` or ``not known``. A
    run under a locked screen cannot show what it would do to an unlocked one, which
    ``frontmost.py`` states with the measurement.
    """
    judged = frontmost.judge(log, build_directories=(str(APPLE / ".build"),)) if log else None
    locked = (
        judged["screen_locked"] if judged and judged["lines"] else [frontmost.screen_is_locked()]
    )
    return {
        "screen_locked": "throughout" if locked == [True]
        else "never" if locked == [False]
        else "not known" if locked == [None]
        else "part of the run",
        "sampled": bool(judged and judged["lines"]),
        "judgement": judged,
        "said": frontmost.sentence(judged) if judged else "the front was not sampled",
        "check_builds": FRONT_TAKEN,
    }  # fmt: skip


def write_result(
    out: Path,
    scenarios: list[Scenario],
    *,
    server_version: str,
    measurements: dict[str, Any],
    front_log: Path | None = None,
) -> Path:
    """Write ``result.json`` and the review sheet ``review.html`` into ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    document = {
        "identity": identity(server_version),
        "front": front_of_the_run(front_log),
        "passed": bool(scenarios) and all(scenario.document()["passed"] for scenario in scenarios),
        "measurements": measurements,
        "scenarios": [scenario.document() for scenario in scenarios],
    }
    result = out / "result.json"
    result.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "review.html").write_text(review_sheet(document), encoding="utf-8")
    return result


def review_sheet(document: dict[str, Any]) -> str:
    """The review sheet: each screenshot beside the text of what it is a look at."""
    made = document["identity"]
    parts = [
        "<!doctype html><meta charset='utf-8'><title>Mac app check: review sheet</title>",
        "<style>body{font:14px/1.45 -apple-system,sans-serif;margin:24px;max-width:1500px;"
        "color:#1d1d1f;background:#fff}h1{font-size:20px}h2{font-size:16px;margin-top:32px}"
        ".look{display:grid;grid-template-columns:320px 1fr;gap:20px;border-top:1px solid #d2d2d7;"
        "padding:16px 0}.look img{max-width:100%;border:1px solid #d2d2d7}"
        ".pass{color:#1a7f37}.fail{color:#c00;font-weight:600}code{font-size:12px}"
        ".detail{color:#6e6e73;font-size:12px;word-break:break-word}</style>",
        "<h1>Mac app check: review sheet</h1>",
        "<p>Screenshots of the check build, taken by the app of its own window. They show the "
        f"check build <code>{html.escape(str(made['check_build_identifier']))}</code> and not "
        "the installed app.</p>",
        f"<p>Commit <code>{html.escape(str(made['commit']))}</code>"
        f"{'' if made['tree_is_clean'] else ' with uncommitted changes'}; executable sha256 "
        f"<code>{html.escape(str(made['executable_sha256']))}</code>; server "
        f"<code>{html.escape(str(made['kyo_serve']))}</code>; written "
        f"{html.escape(str(made['written_at']))}.</p>",
        f"<p>The screen was locked: {html.escape(document['front']['screen_locked'])}. "
        f"The app in front: {html.escape(document['front']['said'])}.</p>",
    ]
    for scenario in document["scenarios"]:
        verdict = "pass" if scenario["passed"] else "fail"
        parts.append(
            f"<h2>Scenario {html.escape(scenario['name'])}: {html.escape(scenario['title'])} "
            f"<span class='{verdict}'>({verdict}, {scenario['seconds']} s)</span></h2>"
        )
        if scenario["error"]:
            parts.append(f"<p class='fail'>{html.escape(scenario['error'])}</p>")
        for assertion in scenario["assertions"]:
            verdict = "pass" if assertion["passed"] else "fail"
            image = (
                f"<a href='{html.escape(assertion['screenshot'])}'>"
                f"<img src='{html.escape(assertion['screenshot'])}' alt=''></a>"
                if assertion["screenshot"]
                else "<span class='detail'>no screenshot: read from the page, not looked at</span>"
            )
            parts.append(
                "<div class='look'><div>"
                f"<strong>{html.escape(assertion['id'])}</strong> "
                f"<span class='{verdict}'>{verdict}</span>"
                f"<p>{html.escape(assertion['text'])}</p>"
                f"<p class='detail'>{html.escape(assertion['detail'])}</p></div>"
                f"<div>{image}</div></div>"
            )
    return "\n".join(parts) + "\n"


def poll(what: str, done: Callable[[], Any], *, deadline: float = 10.0) -> Any:
    """Ask ``done`` until it answers something truthy, within ``deadline`` seconds."""
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        value = done()
        if value:
            return value
        time.sleep(0.05)
    raise CheckError(f"waited {deadline} s for {what}")


def each_line(path: Path) -> Iterator[str]:
    if path.exists():
        yield from path.read_text(encoding="utf-8", errors="replace").splitlines()


# ------------------------------------------------------------------------------ the app in a guest
#
# KYO-1007: the check build in a macOS guest under Tart and its test server on this Mac, so that
# the connection between them can be cut and restored as a laptop's is when it sleeps or loses
# its network. ``scripts/app-check-in-vm.sh cut-connection`` builds the check build in the guest
# and runs the scenarios that need this arrangement on the Mac. The Mac's side starts the test
# server, offers it in the guest through an SSH tunnel and drives the app through a relay of its
# channel; the guest's side (``python harness.py guest-app <folder>``) starts the app and answers
# the relay. ``tart exec`` reaches the guest over a virtual socket and not over its network, so
# it still answers while the guest's network is cut.

#: The account of Tart's macOS images; its password is its name.
GUEST_ACCOUNT = "admin"
#: Where the guest sees the folder that ``scripts/app-check-in-vm.sh`` shares with it.
GUEST_SHARE = "/Volumes/My Shared Files/work"
#: The port in the guest at which the tunnel offers the Mac's test server. ``kyo serve`` listens
#: on the loopback address only, so the guest cannot reach it on the Mac's own port.
GUEST_PORT = 47380


class Guest:
    """A macOS guest under Tart, named as Tart lists it."""

    def __init__(self, name: str) -> None:
        self.name = name

    def exec(
        self, *argv: str, timeout: float = 60.0, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        """Run ``argv`` in the guest's login session with ``tart exec``."""
        done = subprocess.run(  # noqa: S603
            ["tart", "exec", self.name, *argv],  # noqa: S607 - Tart is found on the PATH
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if check and done.returncode != 0:
            raise CheckError(f"in {self.name}, {argv[0]} exited {done.returncode}: {done.stderr}")
        return done

    def shell(self, command: str, *, timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
        """Run ``command`` in the guest's login shell, whose profile puts Homebrew on the PATH."""
        return self.exec("/bin/zsh", "-lc", command, timeout=timeout)

    def spawn(self, command: str, output: Path) -> subprocess.Popen[bytes]:
        """Start ``command`` in the guest's login shell and return the ``tart exec`` process."""
        with output.open("wb") as stream:
            return subprocess.Popen(  # noqa: S603
                ["tart", "exec", self.name, "/bin/zsh", "-lc", command],  # noqa: S607
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
            )

    def ip(self) -> str:
        done = subprocess.run(  # noqa: S603
            ["tart", "ip", self.name],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return done.stdout.strip()

    def interface(self) -> str:
        """The interface of the guest's default route, read with ``route``."""
        said = self.exec("/sbin/route", "-n", "get", "default", check=True).stdout
        for line in said.splitlines():
            if line.strip().startswith("interface:"):
                return line.split(":", 1)[1].strip()
        raise CheckError(f"the guest's default route names no interface:\n{said}")

    def set_interface(self, interface: str, *, up: bool) -> str:
        """Take the guest's ``interface`` down or bring it up, and answer its first line as
        ``ifconfig`` prints it afterwards."""
        self.exec(
            "/bin/sh",
            "-c",
            f'echo {GUEST_ACCOUNT} | sudo -S /sbin/ifconfig "$0" {"up" if up else "down"}',
            interface,
            check=True,
        )
        return self.exec("/sbin/ifconfig", interface).stdout.split("\n", 1)[0]


class Tunnel:
    """The Mac's test server offered in the guest at ``127.0.0.1:GUEST_PORT``, by ``ssh -R`` from
    this Mac.

    The key is made for the run in the run's directory and is added to the guest's
    ``authorized_keys`` with a comment naming the run; :meth:`close` removes that line and
    answers whether none is left. The Mac's own SSH configuration, agent and known hosts are
    not read or written.
    """

    def __init__(self, run: Run, guest: Guest, server: Server) -> None:
        self.guest = guest
        self.port = urllib.parse.urlsplit(server.url).port
        self.key = run.directory / "guest-key"
        #: The comment of the key's line in the guest, which names the run.
        self.marker = run.directory.name
        self.errors = run.directory / "tunnel.err"
        self.process: subprocess.Popen[bytes] | None = None
        subprocess.run(  # noqa: S603
            ["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", self.marker,
             "-f", str(self.key)],
            check=True,
            capture_output=True,
        )  # fmt: skip
        public = (self.key.parent / "guest-key.pub").read_text("utf-8").strip()
        self.guest.exec(
            "/bin/sh",
            "-c",
            'umask 077; mkdir -p "$HOME/.ssh"; printf "%s\\n" "$0" >> "$HOME/.ssh/authorized_keys"',
            public,
            check=True,
        )

    def start(self) -> None:
        ip = self.guest.ip()
        with self.errors.open("ab") as errors:
            self.process = subprocess.Popen(  # noqa: S603
                [
                    "/usr/bin/ssh", "-F", "/dev/null", "-i", str(self.key),
                    "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
                    "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                    "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=5",
                    "-o", "ExitOnForwardFailure=yes",
                    "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2",
                    "-N", "-R", f"{GUEST_PORT}:127.0.0.1:{self.port}",
                    f"{GUEST_ACCOUNT}@{ip}",
                ],
                env={
                    k: v for k, v in _scrubbed(dict(os.environ)).items() if not k.startswith("SSH_")
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=errors,
            )  # fmt: skip

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def answers(self) -> bool:
        """Whether a request in the guest to the tunnel's port reaches the test server."""
        done = self.guest.exec(
            "/usr/bin/curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-m", "3",
            f"http://127.0.0.1:{GUEST_PORT}/v1/projects",
        )  # fmt: skip
        return done.stdout.strip() not in ("", "000")

    def open(self, *, deadline: float = 60.0) -> float:
        """Start the tunnel, again each time ssh exits, until the guest reaches the server
        through it; answer the seconds that took. A forward the guest's SSH server still holds
        from a tunnel that was cut makes a new one exit until the server lets it go."""
        began = time.monotonic()
        end = began + deadline
        while time.monotonic() < end:
            if not self.alive():
                self.start()
            if self.answers():
                return round(time.monotonic() - began, 1)
            time.sleep(1.0)
        raise CheckError(f"the tunnel did not answer in the guest within {deadline} s")

    def cut(self) -> None:
        """Kill ssh, so that the guest's port refuses connections."""
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=10)

    def close(self) -> bool:
        """Stop the tunnel and remove the run's key from the guest; answer whether no line of
        the guest's ``authorized_keys`` still names the run."""
        self.cut()
        self.guest.exec(
            "/bin/sh",
            "-c",
            'f="$HOME/.ssh/authorized_keys"; [ ! -f "$f" ] || /usr/bin/sed -i "" "/ $0\\$/d" "$f";'
            ' [ -s "$f" ] || rm -f "$f"',
            self.marker,
        )
        left = self.guest.exec(
            "/bin/sh", "-c", 'grep -c -- "$0" "$HOME/.ssh/authorized_keys" 2>/dev/null || true',
            self.marker,
        )  # fmt: skip
        return left.stdout.strip() in ("", "0")


class RelayedChannel:
    """The runner's end of the check channel of an app in a guest, relayed through a folder both
    machines see: each request is a file ``request-<n>.json``, which the guest's relay
    (:func:`relay`) answers with ``answer-<n>.json``. It is used as :class:`Channel` is. A
    field that names a path under ``here``, the shared folder on this Mac, is given to the
    app as the same path under ``there``, where the guest sees that folder."""

    def __init__(self, folder: Path, *, here: Path, there: str = GUEST_SHARE) -> None:
        self.folder = folder
        self.here = str(here)
        self.there = there
        self.count = 0

    def _moved(self, value: Any) -> Any:
        if isinstance(value, str) and value.startswith(self.here + "/"):
            return self.there + value[len(self.here) :]
        return value

    def _ask(self, body: dict[str, Any], timeout: float) -> Any:
        self.count += 1
        body = {key: self._moved(value) for key, value in body.items()}
        written = self.folder / f".request-{self.count}.json"
        written.write_text(json.dumps(body), encoding="utf-8")
        written.rename(self.folder / f"request-{self.count}.json")
        answer_file = self.folder / f"answer-{self.count}.json"
        poll(f"the guest's answer to {body.get('op')}", answer_file.exists, deadline=timeout + 15)
        answer = json.loads(answer_file.read_text("utf-8"))
        if answer.get("ok"):
            return answer.get("value")
        if answer.get("refused"):
            raise ChannelError(answer.get("error"))
        raise CheckError(answer.get("error"))

    def request(self, op: str, *, timeout: float = 30.0, **fields: Any) -> Any:
        return self._ask({"op": op, "timeout": timeout, **fields}, timeout)

    def eval(self, script: str, **arguments: Any) -> Any:
        return self.request("eval", script=script, args=arguments)

    def wait(self, what: str, script: str, *, deadline: float = 15.0, **arguments: Any) -> Any:
        """:meth:`Channel.wait`, made in the guest as one relayed request."""
        return self._ask(
            {"op": "relay-wait", "what": what, "script": script, "deadline": deadline,
             "args": arguments},
            deadline,
        )  # fmt: skip

    def close(self) -> None:
        """The channel itself is closed by the guest's relay when the app quits."""


def relay(folder: Path, app: App) -> None:
    """The guest's side of :class:`RelayedChannel`: answer each request in turn on the app's
    channel, until a ``quit``, which ends the app as :meth:`App.quit` does and answers its exit
    status, or until the file ``done`` appears in the folder.

    A new file is looked for by listing the folder. Asked by its name, the guest's view of the
    shared folder was measured to answer that a file written on the Mac did not exist for 46 s
    after it was written, until another file was written beside it (KYO-1007)."""
    count = 0
    while True:
        names = set(os.listdir(folder))
        if "done" in names:
            return
        request_file = folder / f"request-{count + 1}.json"
        if request_file.name not in names:
            time.sleep(0.05)
            continue
        count += 1
        body = json.loads(request_file.read_text("utf-8"))
        op = body.pop("op")
        timeout = body.pop("timeout", 30.0)
        answer: dict[str, Any]
        try:
            if op == "relay-wait":
                value = app.channel.wait(
                    body["what"], body["script"], deadline=body["deadline"], **body["args"]
                )
            elif op == "quit":
                value = app.quit()
            else:
                value = app.channel.request(op, timeout=timeout, **body)
            answer = {"ok": True, "value": value}
        except ChannelError as refusal:
            answer = {"ok": False, "refused": True, "error": str(refusal)}
        except (CheckError, OSError, ValueError) as failure:
            answer = {"ok": False, "error": f"{type(failure).__name__}: {failure}"}
        written = folder / f".answer-{count}.json"
        written.write_text(json.dumps(answer, default=str), encoding="utf-8")
        written.rename(folder / f"answer-{count}.json")
        if op == "quit":
            return


def guest_app(folder: Path) -> int:
    """Run in the guest: start the check build against the server named in ``app.json`` in
    ``folder`` and relay its channel through ``folder`` until it quits.

    ``app.json`` holds the server's ``url`` (the tunnel's port in the guest), its ``token``
    and the ``project``. The app's connection log is written to ``connection.log`` there, its
    output to ``app.out``, and what was started, with the commit of the guest's checkout and
    whether that checkout was changed, to ``started.json``.
    """
    config = json.loads((folder / "app.json").read_text("utf-8"))
    executable = require_check_build()
    directory = _short_directory()
    (directory / "app-home").mkdir()
    channel_path = directory / "channel.sock"

    def git(*arguments: str) -> str:
        return subprocess.run(  # noqa: S603
            ["/usr/bin/git", *arguments], cwd=REPO, capture_output=True, text=True, check=False
        ).stdout.strip()

    forget_settings()
    environment = {
        **_scrubbed(dict(os.environ)),
        "KYOSEI_SERVE_URL": config["url"],
        "KYOSEI_CHECK_SOCKET": str(channel_path),
        "KYOSEI_CHECK_TOKEN": config["token"],
        "KYOSEI_CHECK_FRAME": DEFAULT_FRAME,
        "CFFIXED_USER_HOME": str(directory / "app-home"),
        "KYOSEI_PROJECT": config["project"],
        "KYOSEI_CONNECTION_LOG": str(folder / "connection.log"),
    }
    began = time.monotonic()
    with (folder / "app.out").open("wb") as output:
        process = subprocess.Popen(  # noqa: S603
            [str(executable)], env=environment, stdin=subprocess.DEVNULL, stdout=output,
            stderr=subprocess.STDOUT,
        )  # fmt: skip
    status = 1
    try:
        channel = None
        end = began + 30
        while channel is None and time.monotonic() < end and process.poll() is None:
            try:
                channel = Channel(channel_path)
                channel.request("state")
            except (OSError, ChannelError):
                channel = None
                time.sleep(0.1)
        started = {
            "ok": channel is not None,
            "pid": process.pid,
            "launch_seconds": round(time.monotonic() - began, 2),
            "executable_sha256": executable_digest(executable),
            "commit": git("rev-parse", "HEAD"),
            "changed_files": git("status", "--porcelain", "--untracked-files=no").splitlines(),
            "diff_stat": git("diff", "--stat"),
        }
        (folder / "started.json").write_text(json.dumps(started, indent=2), encoding="utf-8")
        if channel is not None:
            relay(folder, App(process, channel, folder / "app.out", started["launch_seconds"]))
            status = 0
    finally:
        if process.poll() is None:
            process.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=10)
        forget_settings()
        shutil.rmtree(directory, ignore_errors=True)
    return status


if __name__ == "__main__":
    if sys.argv[1:2] == ["guest-app"] and len(sys.argv) == 3:
        sys.exit(guest_app(Path(sys.argv[2])))
    sys.exit("usage: python harness.py guest-app <folder>")
