#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  printf 'Usage: %s PIXEL_AGENTS_ATB_DIR\n' "$0" >&2
  exit 2
fi
SNAPSHOTS=$(cd "$1" && pwd)
ATB_REPO=$(cd "${ATB_REPO:-$(pwd)}" && pwd)
PYTHON="${PYTHON:-$(command -v python3.11 || command -v python3)}"
ROOT=$(mktemp -d "${TMPDIR:-/tmp}/atb-pixel-test.XXXXXXXX")
export TOOLBELT_HOME="$ROOT/state"
atb() { "$PYTHON" -B "$ATB_REPO/toolbelt.py" "$@"; }

atb doctor --harness agy --harness codex

mkdir "$ROOT/project"
cd "$ROOT/project"
git init -q
printf 'before\n' > answer.txt
touch atb.toml
git add answer.txt atb.toml
git -c user.name='ATB Test' -c user.email='atb-test@example.invalid' commit -qm 'Add SDLC fixture'

printf 'Evidence: %s\n' "$ROOT"
atb sdlc --worktree \
  'Change only answer.txt to ready followed by one newline. Document the change in the handoff.' \
  --criterion 'answer.txt contains exactly ready followed by one newline, and only answer.txt changes' \
  --check 'printf "ready\n" | cmp -s - answer.txt' \
  --plan agy --implement codex --review agy --document codex >"$ROOT/sdlc.log" 2>&1 &
sdlc_pid=$!

while :; do
  RUN=$(awk '$1 == "Run" {print $2; exit}' "$ROOT/sdlc.log")
  [ -z "$RUN" ] || break
  if ! kill -0 "$sdlc_pid" 2>/dev/null; then
    cat "$ROOT/sdlc.log" >&2
    exit 1
  fi
  sleep 0.2
done

printf 'Run %s. Watch the Pixel Agents office.\n' "$RUN"
"$PYTHON" -B "$ATB_REPO/toolbelt.py" watch "$RUN" --pixel-agents "$SNAPSHOTS" >"$ROOT/watch.log" 2>&1 &
watch_pid=$!
trap 'kill "$watch_pid" 2>/dev/null || true' EXIT

rc=0
wait "$sdlc_pid" || rc=$?
kill "$watch_pid" 2>/dev/null || true
wait "$watch_pid" 2>/dev/null || true
trap - EXIT

atb watch "$RUN" --pixel-agents "$SNAPSHOTS" --once
atb report "$RUN" | tee "$ROOT/report.md"

if [ "$rc" -ne 0 ]; then
  cat "$ROOT/sdlc.log" >&2
  exit "$rc"
fi

WORKTREE="$TOOLBELT_HOME/worktrees/$RUN"
printf 'before\n' | cmp -s - answer.txt
printf 'ready\n' | cmp -s - "$WORKTREE/answer.txt"
test "$(git -C "$WORKTREE" status --porcelain)" = ' M answer.txt'
"$PYTHON" -c 'import json, sys; s = json.load(sys.stdin); assert (s["status"], s["test"]) == ("completed", "pass"), s' \
  < "$SNAPSHOTS/$RUN.json"
printf '\nPASS: completed / test:pass. Report: %s/report.md\n' "$ROOT"
