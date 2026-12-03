#!/bin/bash
# Sample the installed Mac app and its web content processes for five seconds each, with the
# system's sample tool, and write one file per process under ~/kyosei/samples/ (KYO-1005).
#
# Run it while the app is stalled. Usage: scripts/sample-app.sh [seconds]   (default 5)
#
# The app is found by the executable name in apps/apple/Packaging/Info.plist (Kyosei). Its web
# content processes are not its children: WebKit starts them through launchd, so their parent
# is pid 1 and pgrep -P finds none. They are taken to be the WebContent processes of this user
# that started no earlier than the app, which also includes any such process of another app
# opened after it; the file name carries the pid so that one can be told from the other.
set -u

secs="${1:-5}"
out="$HOME/kyosei/samples"
stamp="$(date +%Y%m%d-%H%M%S)"
name="Kyosei"

app="$(pgrep -u "$(id -u)" -x "$name" | head -n 1)"
if [ -z "$app" ]; then
  echo "sample-app: no running process named $name" >&2
  exit 1
fi

mkdir -p "$out"
start="$(ps -o lstart= -p "$app")"
start_s="$(date -j -f '%a %b %e %T %Y' "$start" +%s 2>/dev/null || echo 0)"

targets="$app:app"
for pid in $(pgrep -u "$(id -u)" -f 'com.apple.WebKit.WebContent$'); do
  s="$(ps -o lstart= -p "$pid" 2>/dev/null)" || continue
  s_s="$(date -j -f '%a %b %e %T %Y' "$s" +%s 2>/dev/null || echo 0)"
  if [ "$s_s" -ge "$start_s" ]; then
    targets="$targets $pid:webcontent"
  fi
done

# Sample in parallel so that all of the files describe the same five seconds.
for t in $targets; do
  pid="${t%%:*}"
  role="${t##*:}"
  file="$out/$stamp-$role-$pid.txt"
  sample "$pid" "$secs" -file "$file" >/dev/null 2>&1 &
done
wait

ls -1 "$out"/"$stamp"-*.txt 2>/dev/null || { echo "sample-app: no file written" >&2; exit 1; }
