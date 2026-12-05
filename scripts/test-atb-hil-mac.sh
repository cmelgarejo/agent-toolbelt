#!/usr/bin/env bash
set -euo pipefail

ATB_REPO=$(cd "${ATB_REPO:-$(pwd)}" && pwd)
PYTHON="${PYTHON:-$(command -v python3.11 || command -v python3)}"
ROOT=$(mktemp -d "${TMPDIR:-/tmp}/atb-hil.XXXXXXXX")
export TOOLBELT_HOME="$ROOT/state"
atb() { "$PYTHON" -B "$ATB_REPO/toolbelt.py" "$@"; }

atb doctor --harness codex
mkdir "$ROOT/project"
cd "$ROOT/project"
git init -q
touch atb.toml
printf 'before\n' > answer.txt
git add atb.toml answer.txt
git -c user.name='ATB Test' -c user.email='atb-test@example.invalid' commit -qm 'Add HIL fixture'

rc=0
atb workflow sdlc-design \
  'Change only answer.txt to ready followed by one newline. Give a short plan and design for the change.' \
  --human-review --worktree \
  --criterion 'answer.txt contains exactly ready followed by one newline' \
  --check 'printf "ready\n" | cmp -s - answer.txt' 2>&1 | tee "$ROOT/run.log" || rc=$?
if [ "$rc" -ne 3 ]; then
  printf 'Expected the plan to pause with exit 3. Log: %s/run.log\n' "$ROOT" >&2
  if [ "$rc" -eq 0 ]; then exit 1; fi
  exit "$rc"
fi

RUN=$(awk '$1 == "Run" {print $2; exit}' "$ROOT/run.log")
test -n "$RUN"
printf 'To continue this run in your terminal, paste these two lines:\n'
printf 'export TOOLBELT_HOME=%q RUN=%q\n' "$TOOLBELT_HOME" "$RUN"
printf 'atb() { %q -B %q "$@"; }\n' "$PYTHON" "$ATB_REPO/toolbelt.py"
atb report "$RUN"
