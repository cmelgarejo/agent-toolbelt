#!/usr/bin/env bash
set -euo pipefail

ATB_REPO="${ATB_REPO:-$(pwd)}"
for cmd in git python3 agy opencode pi codex; do
  command -v "$cmd" >/dev/null || { printf 'Missing executable: %s\n' "$cmd" >&2; exit 1; }
done

TEST_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/atb-e2e.XXXXXXXX")
ATB_WORKTREE="$TEST_ROOT/agent-toolbelt"
export TOOLBELT_HOME="$TEST_ROOT/state"
printf 'Worktree and test logs: %s\n' "$TEST_ROOT"

git -C "$ATB_REPO" fetch origin main
git -C "$ATB_REPO" worktree add --detach "$ATB_WORKTREE" FETCH_HEAD

atb() { python3 -B "$ATB_WORKTREE/toolbelt.py" "$@"; }

(cd "$ATB_WORKTREE" && python3 -B -m unittest -v)

CHECK="printf 'ready\\n' | cmp -s - answer.txt"
TASK='Change only answer.txt so it contains ready followed by a newline. Run the verification command before returning the handoff.'

prepare_repo() {
  mkdir "$1"
  cd "$1"
  git init -q
  printf 'before\n' > answer.txt
  # Keep this harness smoke test independent of upstream skill downloads.
  touch atb.config
  git add answer.txt atb.config
  git -c user.name='ATB Test' -c user.email='atb-test@example.invalid' \
    commit -qm 'Add baseline fixture'

  if sh -c "$CHECK"; then
    printf 'The criterion unexpectedly passed before the change.\n' >&2
    exit 1
  fi
}

start_run() {
  atb start "$TASK" \
    --criterion 'answer.txt contains exactly ready followed by a newline' \
    --check "$CHECK"
}

prepare_repo "$TEST_ROOT/happy"
RUN=$(start_run)
atb run "$RUN" --explore agy --implement opencode --verify pi
sh -c "$CHECK"
atb status "$RUN" --events | tee "$TEST_ROOT/happy-events.jsonl"

prepare_repo "$TEST_ROOT/recovery"
RECOVERY=$(start_run)

mkdir "$TEST_ROOT/fail-bin"
printf '#!/bin/sh\nexit 7\n' > "$TEST_ROOT/fail-bin/opencode"
chmod +x "$TEST_ROOT/fail-bin/opencode"

rc=0
PATH="$TEST_ROOT/fail-bin:$PATH" \
  atb run "$RECOVERY" --explore agy --implement opencode --verify pi \
  2>"$TEST_ROOT/controlled-failure.log" || rc=$?
cat "$TEST_ROOT/controlled-failure.log"
test "$rc" -eq 2
grep -F 'implement (opencode): opencode exited with code 7' \
  "$TEST_ROOT/controlled-failure.log"

atb status "$RECOVERY" | tee "$TEST_ROOT/recovery-before.json"
python3 -c 'import json, sys; assert json.load(sys.stdin)["phase"] == "implement"' \
  < "$TEST_ROOT/recovery-before.json"

atb run "$RECOVERY" --explore agy --implement codex --verify pi
sh -c "$CHECK"
atb status "$RECOVERY" --events | tee "$TEST_ROOT/recovery-events.jsonl"

python3 - "$TEST_ROOT/happy-events.jsonl" "$TEST_ROOT/recovery-events.jsonl" <<'PY'
import json
import sys
from pathlib import Path

for file in map(Path, sys.argv[1:]):
    events = [json.loads(line) for line in file.read_text().splitlines()]
    phases = [event["phase"] for event in events if event["type"] == "handoff"]
    assert phases == ["explore", "implement", "verify"], (file, phases)
    final = [event for event in events if event["type"] == "verified"][-1]
    assert final["type"] == "verified" and final["next"] == "completed", final
    assert final["exit_code"] == 0 and final["verdict"] == "pass", final
    assert final["before"] == final["after"], final
    print(f"PASS {file.name} ({final['run']})")
PY

printf '\nEvidence and worktree: %s\n' "$TEST_ROOT"
