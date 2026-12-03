#!/bin/sh
# Runs the Mac app's check harness (`make app-check`, apps/apple/README.md, "The check build and
# its harness") inside a macOS virtual machine run by Tart (https://tart.run) with no window, so
# that the check build, its test server, its tmux server and its scripted session all run in the
# guest's login session, and this Mac's screen, its own `kyo serve`, its tmux servers and its
# installed app are left alone. Apple's licence for macOS allows two macOS guests on each Mac,
# for software development and testing among other purposes (KYO-997).
#
#   scripts/app-check-in-vm.sh setup     make the guest from the cached Xcode image, once
#   scripts/app-check-in-vm.sh run       run `make app-check` on the committed tree at APP_CHECK_VM_REF
#   scripts/app-check-in-vm.sh cut-connection
#                                        build the check build of APP_CHECK_VM_REF in the guest and
#                                        run scenario M on this Mac, with the app in the guest and
#                                        its test server on this Mac (KYO-1007)
#   scripts/app-check-in-vm.sh stop      stop the guest
#   scripts/app-check-in-vm.sh remove    delete the guest (the cached image stays)
#
# The environment chooses where things go:
#   TART_HOME              Tart's images and guests (Tart's default is ~/.tart)
#   APP_CHECK_VM           the guest's name, default kyosei-app-check
#   APP_CHECK_VM_IMAGE     the image `setup` clones, default the Xcode image for macOS 27 with
#                          Xcode 27.2; it must already be in Tart's cache, since nothing is pulled
#   APP_CHECK_VM_WORK      the folder shared with the guest: the commits sent to it and each run's
#                          results, default ~/.cache/kyosei-app-check-vm
#   APP_CHECK_VM_REF       the commit to check, default HEAD; uncommitted changes are not sent
#   APP_CHECK_VM_KEEP_RUNNING  when set, `run` leaves the guest running for the next run
#   APP_CHECK_VM_WAIT      seconds a command waits for the guest, or for a place among the two
#                          guests macOS allows, before it refuses; default 0
#   APP_CHECK_VM_PATCH     for `cut-connection`: a patch applied with `git apply` to the guest's
#                          checkout before the build, such as one that reverts a fix; it is never
#                          committed, and the next run's checkout undoes it
#
# Exit status: `run` exits with `make app-check`'s status in the guest, and `cut-connection` with
# the scenario's pytest status on this Mac, or the build's in the guest. Otherwise 64 for a wrong
# argument, 69 when Tart, the image or a volume named above is missing, 70 when the guest does
# not start or answer, and 75 when the guest is in use by another command, or two guests are
# already running; the line before names the command or the guests.
#
# A run sends the commit to the guest through a bare repository in the work folder, checks it
# out in a clone on the guest's own disk, so that `.venv`, `node_modules` and the Swift build
# folders are kept and later runs build only what changed, and runs `make app-check` there. It
# copies the run's folder (result.json, review.html, the screenshots, frontmost.jsonl) back to
# $APP_CHECK_VM_WORK/results/<time>-<sha>/, beside log.txt (the guest's output), run.txt (this
# script's lines), guest.txt (the guest's system and tools), host-front.jsonl and
# host-front.json (the app in front on this Mac through the run, and its judgement) and
# host-processes-before.txt and -after.txt (this Mac's own `kyo serve`, installed app and tmux
# servers). What is read of this Mac is recorded only; the exit status is the harness's.
#
# `cut-connection` sends the commit the same way, builds the check build in the guest
# (build.txt), and runs apps/apple/check/test_scenario_m.py with this checkout's virtual
# environment on this Mac, which starts a test server of its own here (`kyo serve --port 0` and a
# tmux server on a socket of the run's directory), offers it in the guest through an SSH tunnel
# with a key made for the run and removed from the guest afterwards, and drives the check build
# in the guest. Its results are under check/ in the run's folder, beside log.txt.
set -eu

vm="${APP_CHECK_VM:-kyosei-app-check}"
image="${APP_CHECK_VM_IMAGE:-ghcr.io/cirruslabs/macos-golden-gate-xcode:27.2}"
work="${APP_CHECK_VM_WORK:-$HOME/.cache/kyosei-app-check-vm}"
ref="${APP_CHECK_VM_REF:-HEAD}"
wait_for="${APP_CHECK_VM_WAIT:-0}"
share="/Volumes/My Shared Files/work"
# What the guest needs beyond the image: uv provisions the virtual environment and Python 3.12
# (`make venv`), tmux is the test server's private tmux server, and node builds the renderer.
# Each is installed with Homebrew only if the guest's login shell finds no such command; the
# image already has node 24, which another node formula would unlink.
tools="uv tmux node"

# ------------------------------------------------------------------------- inside the guest

# Called by `run` through `tart exec`, with the copy of this script in the work folder: check out
# the commit sent and run the harness on it.
if [ "${1:-}" = in-guest ] || [ "${1:-}" = in-guest-build ]; then
    mode=$1
    name=$2
    # Run from the guest's login shell, whose profile puts Homebrew and the image's node on
    # the PATH.
    export LANG="${LANG:-en_US.UTF-8}"
    tree="$HOME/kyosei"
    out="$HOME/app-check-runs/$name"
    results="$share/results/$name"
    {
        sw_vers
        xcodebuild -version | head -1
        for tool in uv node git; do printf '%s: %s\n' "$tool" "$("$tool" --version 2>&1 | head -1)"; done
        tmux -V
        printf 'screen locked: %s\n' "$(ioreg -n Root -d1 | grep -q '"CGSSessionScreenIsLocked"=Yes' && echo yes || echo no)"
    } > "$results/guest.txt" 2>&1
    [ -d "$tree/.git" ] || git init -q "$tree"
    cd "$tree"
    git -c safe.directory='*' fetch --no-tags --quiet "$share/repo.git" check
    git checkout --quiet --force --detach FETCH_HEAD
    # Untracked files go; ignored ones (the virtual environment, node_modules, .build) stay.
    git clean -fdq
    echo "app-check-in-vm.sh: the guest checked out $(git rev-parse HEAD)"
    if [ "$mode" = in-guest-build ]; then
        # KYO-1007: the check build for a scenario run from this Mac, from the checkout with
        # the patch applied if one was sent. The checkout of the next run undoes the patch.
        if [ -n "${3:-}" ]; then
            git apply "$results/$3"
            echo "app-check-in-vm.sh: the guest applied $3 to its checkout:"
            git diff --stat
        fi
        unset TMUX TMUX_PANE TMUX_TMPDIR
        make venv && sh apps/apple/package.sh check
        exit $?
    fi
    status=0
    KYOSEI_CHECK_OUT="$out" make app-check || status=$?
    if [ -d "$out" ]; then
        cp -R "$out/." "$results/" && rm -rf "$out"
    fi
    exit $status
fi

# ------------------------------------------------------------------------------ on this Mac

repo="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"

# A folder on an external volume that is not attached would be made on the startup disk's
# /Volumes by mkdir -p, or by Tart for its home, so the volume is looked for first.
for folder in "${TART_HOME:-$HOME/.tart}" "$work"; do
    case "$folder" in
    /Volumes/*)
        volume=${folder#/Volumes/}; volume=${volume%%/*}
        mount | grep -q " on /Volumes/$volume (" \
            || { echo "app-check-in-vm.sh: the volume $volume is not attached, and $folder is on it" >&2; exit 69; }
        ;;
    esac
done

command -v tart > /dev/null || { echo "app-check-in-vm.sh: tart is needed (brew install cirruslabs/cli/tart)" >&2; exit 69; }

# Tart prunes its cache to make room before a clone unless this is set; the cached image and
# other projects' guests are never removed by this script.
export TART_NO_AUTO_PRUNE=1

guest() { tart exec "$vm" "$@"; }

# The Python that reads Tart's list and runs the sampler of the app in front: this checkout's,
# or the system's.
python=/usr/bin/python3
[ ! -x "$repo/.venv/bin/python" ] || python="$repo/.venv/bin/python"

# The guests in Tart's home that are running, by name, read from `tart list`. `tart get` is not
# used: run within a few seconds of `tart run`, it was measured to make the start fail with
# "Internal Virtualization error", and it sets the guest's time of last access.
guests_running() {
    tart list --source local --format json 2> /dev/null | "$python" -c '
import json, sys
print(" ".join(v["Name"] for v in json.load(sys.stdin) if v.get("Running")))
' || true
}
running() { case " $(guests_running) " in *" $vm "*) return 0 ;; *) return 1 ;; esac; }
others_running() {
    for other in $(guests_running); do [ "$other" = "$vm" ] || printf '%s ' "$other"; done
}

# Waits for a place among the two guests macOS allows, or refuses with 75 naming the guests that
# hold both. Returns at once when there is a place.
waited_for_a_place=0
wait_for_a_place() {
    while :; do
        busy=$(others_running); busy=${busy% }
        # shellcheck disable=SC2086
        set -- $busy
        [ "$#" -ge 2 ] || return 0
        if [ "$waited_for_a_place" -ge "$wait_for" ]; then
            echo "app-check-in-vm.sh: two guests are running, the most macOS allows: $busy; set APP_CHECK_VM_WAIT to wait for one to stop" >&2
            exit 75
        fi
        [ "$waited_for_a_place" -gt 0 ] || echo "app-check-in-vm.sh: waiting up to $wait_for s for a place among the two guests macOS allows, held by: $busy" >&2
        sleep 10
        waited_for_a_place=$((waited_for_a_place + 10))
    done
}

start() {
    if ! running; then
        mkdir -p "$work"
        tries=0
        while :; do
            wait_for_a_place
            # No window, sound or clipboard, so nothing of the guest reaches this Mac's screen
            # or speakers.
            nohup tart run "$vm" --no-graphics --no-audio --no-clipboard --dir="work:$work" \
                > "$work/tart-run.log" 2>&1 &
            tart_pid=$!
            i=0
            until running; do
                kill -0 "$tart_pid" 2> /dev/null || break
                i=$((i + 1))
                [ "$i" -lt 60 ] || { echo "app-check-in-vm.sh: $vm did not start in 60 s; see $work/tart-run.log" >&2; exit 70; }
                sleep 1
            done
            running && break
            # Tart exited without starting the guest. If two others now run, the wait above
            # applies; otherwise the start is tried twice more, since a first start of a new
            # clone was seen to fail once with an internal error and succeed when repeated.
            said=$(tail -1 "$work/tart-run.log" 2> /dev/null || true)
            tries=$((tries + 1))
            if [ "$tries" -ge 3 ]; then
                echo "app-check-in-vm.sh: $vm did not start after 3 tries: $said (other guests running in Tart's home: ${busy:-none})" >&2
                exit 70
            fi
            echo "app-check-in-vm.sh: $vm did not start ($said); trying again in 10 s" >&2
            sleep 10
        done
    fi
    i=0
    until guest true > /dev/null 2>&1; do
        i=$((i + 1))
        [ "$i" -lt 120 ] || { echo "app-check-in-vm.sh: the guest did not answer in 240 s" >&2; exit 70; }
        sleep 2
    done
    guest test -d "$share" || { echo "app-check-in-vm.sh: $vm is running without the shared folder; stop it and run again" >&2; exit 70; }
}

stop() { ! running || tart stop "$vm" > /dev/null || true; }

# One command at a time uses the guest. The lock is a symbolic link, which is made or refused in
# one step, whose target says who holds it. A holder is gone when its process is, or when a
# process of that number started at another time.
lock="$work/lock"
started() { ps -o lstart= -p "$1" 2> /dev/null | sed 's/^ *//; s/ *$//'; }
mine="pid=$$;lstart=$(started $$);user=$(id -un);command=${1:-} in $repo"
holder() { readlink "$lock" 2> /dev/null | sed -n "s/.*$1=\([^;]*\).*/\1/p"; }
release() { [ "$(readlink "$lock" 2> /dev/null)" != "$mine" ] || rm -f "$lock"; }
sampler_pid=""
stop_on_exit=""
on_exit() {
    [ -z "$sampler_pid" ] || kill "$sampler_pid" 2> /dev/null || true
    [ -z "$stop_on_exit" ] || stop
    release
}
acquire() {
    mkdir -p "$work"
    waited=0
    until ln -s "$mine" "$lock" 2> /dev/null; do
        pid=$(holder pid)
        if [ -z "$pid" ] || [ "$(started "$pid")" != "$(holder lstart)" ]; then
            # Its process is gone, whether it was killed or not.
            [ -L "$lock" ] || continue
            rm -f "$lock"
            continue
        fi
        about="$(holder command) (process $pid, user $(holder user), since $(holder lstart))"
        if [ "$waited" -ge "$wait_for" ]; then
            echo "app-check-in-vm.sh: the guest $vm is in use by: $about" >&2
            exit 75
        fi
        [ "$waited" -gt 0 ] || echo "app-check-in-vm.sh: waiting for the guest $vm, in use by: $about" >&2
        sleep 5
        waited=$((waited + 5))
    done
    trap on_exit EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
}

# This Mac's own `kyo serve`, installed app and tmux servers, as `ps` lists them, with the time
# each started, so that a run can show it left them as they were. The test servers and private
# tmux servers of check runs made on this Mac itself (`kyo serve --port 0`, sockets under
# kyo-check-) come and go with those runs and are left out.
host_processes() {
    ps -axo pid=,lstart=,command= | grep -E 'kyo(sei)? serve|/Kyosei\.app/|(^|/| )tmux(:| |$)' \
        | grep -v -e grep -e app-check-in-vm -e 'kyosei serve --port 0' -e '/kyo-check-' \
        | sed 's/^ *//' | sort
}


case "${1:-}" in
setup|run|cut-connection|stop|remove) acquire ;;
*) sed -n '2,54p' "$0" >&2; exit 64 ;;
esac

case "$1" in
setup)
    if ! tart list --source local --quiet | grep -qx "$vm"; then
        # The image is cloned from Tart's cache and never pulled: a name missing from the cache
        # is refused rather than downloaded.
        tart list --source oci --format json | tr -d '\\' | grep -qF "\"Name\" : \"$image\"" \
            || { echo "app-check-in-vm.sh: $image is not in Tart's cache at ${TART_HOME:-$HOME/.tart}; pull it with tart pull first" >&2; exit 69; }
        tart clone "$image" "$vm"
    fi
    # A third of this Mac's cores and a quarter of its memory, at most 6 and 8 GB, and a screen
    # of the size most Macs present, in points at twice the pixels.
    cpus=$(( $(sysctl -n hw.ncpu) / 3 )); [ "$cpus" -le 6 ] || cpus=6; [ "$cpus" -ge 2 ] || cpus=2
    memory=$(( $(sysctl -n hw.memsize) / 4 / 1048576 )); [ "$memory" -le 8192 ] || memory=8192
    running || tart set "$vm" --cpu "$cpus" --memory "$memory" --display 1920x1080pt
    stop_on_exit=1
    start
    guest /bin/zsh -lc "for t in $tools; do command -v \$t > /dev/null || HOMEBREW_NO_AUTO_UPDATE=1 brew install --quiet \$t || exit 1; done"
    guest /bin/zsh -lc "uv --version; tmux -V; printf 'node %s\n' \$(node --version)"
    echo "app-check-in-vm.sh: $vm is ready"
    ;;
run|cut-connection)
    command=$1
    began=$(date +%s)
    sha=$(git -C "$repo" rev-parse --verify "$ref^{commit}")
    short=$(git -C "$repo" rev-parse --short "$sha")
    name="$(date +%Y%m%d-%H%M%S)-$short"
    [ "$command" = run ] || name="$name-m"
    out="$work/results/$name"
    if [ "$command" = cut-connection ]; then
        # The scenario's Mac side runs with this checkout's virtual environment and its tests.
        [ -x "$repo/.venv/bin/python" ] \
            || { echo "app-check-in-vm.sh: cut-connection needs this checkout's virtual environment; run make venv" >&2; exit 69; }
        patch="${APP_CHECK_VM_PATCH:-}"
        [ -z "$patch" ] || [ -f "$patch" ] \
            || { echo "app-check-in-vm.sh: APP_CHECK_VM_PATCH names no file: $patch" >&2; exit 64; }
    fi
    mkdir -p "$out"
    note() { echo "app-check-in-vm.sh: $*" | tee -a "$out/run.txt"; }
    note "checking $sha in $vm ($(date '+%Y-%m-%d %H:%M:%S'))"
    [ -d "$work/repo.git" ] || git init -q --bare "$work/repo.git"
    git -C "$work/repo.git" fetch --no-tags --quiet "$repo" "+$sha:refs/heads/check"
    cp "$0" "$work/app-check-in-vm.sh"
    host_processes > "$out/host-processes-before.txt" || true
    "$python" "$repo/apps/apple/check/frontmost.py" watch "$out/host-front.jsonl" &
    sampler_pid=$!
    step() { "$python" "$repo/apps/apple/check/frontmost.py" mark "$out/host-front.jsonl" "$@" || true; }
    [ -n "${APP_CHECK_VM_KEEP_RUNNING:-}" ] || stop_on_exit=1
    step "the guest's start"
    start
    answered=$(date +%s)
    status=0
    if [ "$command" = run ]; then
        step "make app-check in the guest"
        # shellcheck disable=SC2016
        { guest /bin/zsh -lc '/bin/sh "$0" in-guest "$1"' "$share/app-check-in-vm.sh" "$name" 2>&1 \
            || echo "$?" > "$out/.status"; } \
            | tee "$out/log.txt"
        [ ! -f "$out/.status" ] || { status=$(cat "$out/.status"); rm -f "$out/.status"; }
    else
        sent=""
        if [ -n "$patch" ]; then
            cp "$patch" "$out/applied.patch"
            sent=applied.patch
            note "the guest's checkout is changed by $patch (copied to applied.patch) and is not $sha"
        fi
        [ "$(git -C "$repo" rev-parse HEAD)" = "$sha" ] && [ -z "$(git -C "$repo" status --porcelain)" ] \
            || note "the scenario's Mac side runs from $repo, whose tree is not $sha as committed"
        step "the check build in the guest"
        # shellcheck disable=SC2016
        { guest /bin/zsh -lc '/bin/sh "$0" in-guest-build "$1" "$2"' "$share/app-check-in-vm.sh" "$name" "$sent" 2>&1 \
            || echo "$?" > "$out/.status"; } \
            | tee "$out/build.txt"
        [ ! -f "$out/.status" ] || { status=$(cat "$out/.status"); rm -f "$out/.status"; }
        if [ "$status" -eq 0 ]; then
            step "scenario M on this Mac"
            { (cd "$repo" && unset TMUX TMUX_PANE TMUX_TMPDIR \
                && KYOSEI_CHECK_GUEST="$vm" KYOSEI_CHECK_GUEST_WORK="$work" KYOSEI_CHECK_OUT="$out/check" \
                    "$repo/.venv/bin/python" -m pytest apps/apple/check/test_scenario_m.py -p no:cacheprovider 2>&1) \
                || echo "$?" > "$out/.status"; } \
                | tee "$out/log.txt"
            [ ! -f "$out/.status" ] || { status=$(cat "$out/.status"); rm -f "$out/.status"; }
        else
            note "the check build in the guest failed; see build.txt"
        fi
    fi
    checked=$(date +%s)
    step "the guest's stop"
    [ -n "${APP_CHECK_VM_KEEP_RUNNING:-}" ] || stop
    kill "$sampler_pid" 2> /dev/null || true
    wait "$sampler_pid" 2> /dev/null || true
    sampler_pid=""
    host_processes > "$out/host-processes-after.txt" || true
    # The app in front on this Mac, judged against Tart and the Virtualization framework's guest
    # process. Recorded only: the exit status is the harness's in the guest.
    # Tart's installation: two levels above its real executable, whether that is the formula's
    # bin/tart, which runs libexec/tart.app, or tart.app/Contents/MacOS/tart.
    tart_app=$(dirname "$(dirname "$("$python" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$(command -v tart)")")")
    front=$("$python" - "$repo/apps/apple/check" "$out" "$tart_app" << 'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import frontmost
out = Path(sys.argv[2])
judged = frontmost.judge(out / "host-front.jsonl", build_directories=(
    sys.argv[3], "/System/Library/Frameworks/Virtualization.framework/"))
(out / "host-front.json").write_text(json.dumps(judged, indent=2) + "\n", encoding="utf-8")
print(frontmost.sentence(judged).replace("of the run", "of Tart or of the guest"))
PY
    ) || front="not judged"
    note "this Mac's screen: $front"
    if cmp -s "$out/host-processes-before.txt" "$out/host-processes-after.txt"; then
        note "this Mac's own kyo serve, Kyosei app and tmux servers: the same $(wc -l < "$out/host-processes-after.txt" | tr -d ' ') processes before and after"
    else
        note "this Mac's own kyo serve, Kyosei app or tmux servers changed during the run; the run starts and stops none of them (see host-processes-*.txt)"
    fi
    note "checked $short in $vm; exit $status; $((checked - answered)) s from the guest answering to the end of the check, $(( $(date +%s) - began )) s in all"
    if [ "$command" = run ]; then
        note "results in $out (result.json, review.html)"
    else
        note "results in $out/check (result.json, review.html)"
    fi
    exit "$status"
    ;;
stop) stop ;;
remove) stop; tart delete "$vm" ;;
esac
