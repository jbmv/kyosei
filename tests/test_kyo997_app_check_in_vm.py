"""KYO-997.c4: ``scripts/app-check-in-vm.sh`` waits for, or refuses with 75, a guest that another
command holds and a Mac whose two places for macOS guests are taken, and says which.

The script runs the Mac app's check harness in a Tart guest. These tests start no guest: a
``tart`` that answers from a file stands first on the ``PATH``, and the work folder is a
temporary directory, so they run wherever ``/bin/sh`` does, CI included.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "app-check-in-vm.sh"


def _fake_tart(directory: Path, guests: list[dict[str, object]]) -> Path:
    """A ``tart`` whose ``list`` answers ``guests`` and which logs every other call."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "guests.json").write_text(json.dumps(guests), encoding="utf-8")
    tart = directory / "tart"
    tart.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{directory}/calls.log"\n'
        'case "$1" in\n'
        f'  list) case "$*" in *quiet*) {sys.executable} -c \'import json, sys; '
        f'print("\\n".join(g["Name"] for g in json.load(open(sys.argv[1]))))\' '
        f'"{directory}/guests.json" ;; *) cat "{directory}/guests.json" ;; esac ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    tart.chmod(0o755)
    return directory


def _run(tmp_path: Path, *arguments: str, guests: list[dict[str, object]] | None = None,
         wait: int = 0) -> subprocess.CompletedProcess[str]:  # fmt: skip
    fake = _fake_tart(tmp_path / "bin", guests or [])
    environment = {
        **os.environ,
        "PATH": f"{fake}:{os.environ['PATH']}",
        "TART_HOME": str(tmp_path / "tart-home"),
        "APP_CHECK_VM_WORK": str(tmp_path / "work"),
        "APP_CHECK_VM_WAIT": str(wait),
    }
    for name in ("TMUX", "TMUX_PANE", "TMUX_TMPDIR", "APP_CHECK_VM", "APP_CHECK_VM_REF"):
        environment.pop(name, None)
    return subprocess.run(
        ["/bin/sh", str(SCRIPT), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _guest(name: str, running: bool) -> dict[str, object]:
    return {"Name": name, "Running": running, "State": "running" if running else "stopped"}


def _calls(tmp_path: Path) -> list[str]:
    log = tmp_path / "bin" / "calls.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_a_run_refuses_with_75_and_names_the_two_guests_running(tmp_path: Path) -> None:
    guests = [
        _guest("kyosei-app-check", False),
        _guest("first-project-uitest", True),
        _guest("second-project-uitest", True),
    ]
    done = _run(tmp_path, "run", guests=guests)
    assert done.returncode == 75, done.stderr
    assert "two guests are running" in done.stderr
    assert "first-project-uitest" in done.stderr and "second-project-uitest" in done.stderr
    # Nothing was started, and no other guest was asked about by `tart get`, which sets its
    # time of last access.
    assert not [call for call in _calls(tmp_path) if call.split()[0] in ("run", "get", "stop")]


def test_with_a_wait_it_says_it_waits_before_it_refuses(tmp_path: Path) -> None:
    guests = [_guest("first-project-uitest", True), _guest("second-project-uitest", True)]
    began = time.monotonic()
    done = _run(tmp_path, "run", guests=guests, wait=10)
    assert done.returncode == 75, done.stderr
    assert "waiting up to 10 s for a place" in done.stderr
    assert time.monotonic() - began >= 10


def test_one_other_guest_running_leaves_a_place(tmp_path: Path) -> None:
    """With one other guest running, the run goes on to start its own guest."""
    guests = [_guest("kyosei-app-check", False), _guest("first-project-uitest", True)]
    done = _run(tmp_path, "run", guests=guests)
    # The fake tart cannot start a guest, so the run ends there, having tried.
    assert done.returncode == 70, done.stderr
    assert any(call.startswith("run kyosei-app-check") for call in _calls(tmp_path))


def _lock_held_by(work: Path, process: subprocess.Popen[bytes]) -> None:
    started = subprocess.run(
        ["ps", "-o", "lstart=", "-p", str(process.pid)], capture_output=True, text=True, check=True
    ).stdout.strip()
    work.mkdir(parents=True)
    os.symlink(
        f"pid={process.pid};lstart={started};user=someone;command=run in /elsewhere/kyosei",
        work / "lock",
    )


def test_a_guest_in_use_by_another_command_is_refused_with_75_naming_it(tmp_path: Path) -> None:
    holder = subprocess.Popen(["sleep", "60"])
    try:
        _lock_held_by(tmp_path / "work", holder)
        done = _run(tmp_path, "stop")
    finally:
        holder.kill()
        holder.wait()
    assert done.returncode == 75, done.stderr
    assert "is in use by: run in /elsewhere/kyosei" in done.stderr
    assert f"process {holder.pid}" in done.stderr


def test_a_lock_whose_process_is_gone_is_taken_over(tmp_path: Path) -> None:
    holder = subprocess.Popen(["sleep", "60"])
    _lock_held_by(tmp_path / "work", holder)
    holder.kill()
    holder.wait()
    done = _run(tmp_path, "stop")
    assert done.returncode == 0, done.stderr
    assert not (tmp_path / "work" / "lock").exists()


def test_no_command_prints_the_usage_and_exits_64(tmp_path: Path) -> None:
    done = _run(tmp_path)
    assert done.returncode == 64
    assert "scripts/app-check-in-vm.sh run" in done.stderr


@pytest.mark.skipif(Path("/Volumes").exists() is False, reason="the check reads /Volumes paths")
def test_a_work_folder_on_a_volume_not_attached_is_refused_with_69(tmp_path: Path) -> None:
    fake = _fake_tart(tmp_path / "bin", [])
    done = subprocess.run(
        ["/bin/sh", str(SCRIPT), "run"],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": f"{fake}:{os.environ['PATH']}",
            "TART_HOME": str(tmp_path / "tart-home"),
            "APP_CHECK_VM_WORK": "/Volumes/kyo997-not-attached/work",
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 69, done.stderr
    assert "kyo997-not-attached is not attached" in done.stderr
    assert not Path("/Volumes/kyo997-not-attached").exists()
