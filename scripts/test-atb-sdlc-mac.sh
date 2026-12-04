#!/usr/bin/env bash
set -euo pipefail

ATB_REPO="${ATB_REPO:-$(pwd)}"
PYTHON="${PYTHON:-$(command -v python3.11 || command -v python3)}"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11+ required")'
for cmd in git agy opencode pi codex; do
  command -v "$cmd" >/dev/null || { printf 'Missing executable: %s\n' "$cmd" >&2; exit 1; }
done

TEST_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/atb-sdlc.XXXXXXXX")
ATB_WORKTREE="$TEST_ROOT/agent-toolbelt"
export TOOLBELT_HOME="$TEST_ROOT/state"
printf 'Worktrees and evidence: %s\n' "$TEST_ROOT"

git -C "$ATB_REPO" fetch origin main
git -C "$ATB_REPO" worktree add --detach "$ATB_WORKTREE" FETCH_HEAD
(cd "$ATB_WORKTREE" && "$PYTHON" -B -m unittest -v)
atb() { "$PYTHON" -B "$ATB_WORKTREE/toolbelt.py" "$@"; }

mkdir "$TEST_ROOT/project" "$TEST_ROOT/interrupt-bin"
cd "$TEST_ROOT/project"
git init -q
printf 'before\n' > answer.txt
touch atb.toml
git add answer.txt atb.toml
git -c user.name='ATB Test' -c user.email='atb-test@example.invalid' \
  commit -qm 'Add SDLC fixture'
printf 'Keep this local\n' > local-notes.txt
ORIGINAL_HEAD=$(git rev-parse HEAD)
ORIGINAL_BRANCH=$(git branch --show-current)
ORIGINAL_STATUS=$(git status --porcelain)
CHECK='printf "ready\n" | cmp -s - answer.txt'
if sh -c "$CHECK"; then
  printf 'The criterion unexpectedly passed before the change.\n' >&2
  exit 1
fi

cat > "$TEST_ROOT/interrupt-bin/opencode" <<'WRAPPER'
#!/bin/sh
printf 'partial\n' > answer.txt
touch "$ATB_INTERRUPT_MARKER"
exec sleep 300
WRAPPER
chmod +x "$TEST_ROOT/interrupt-bin/opencode"

# Wait for the implementation harness to write a partial edit, then send Ctrl-C.
"$PYTHON" - "$TEST_ROOT" "$ATB_WORKTREE/toolbelt.py" "$CHECK" <<'PY'
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

root, cli, check = sys.argv[1:]
root = Path(root)
marker = root / "interrupt-marker"
env = dict(os.environ, ATB_INTERRUPT_MARKER=str(marker),
           PATH=str(root / "interrupt-bin") + os.pathsep + os.environ["PATH"])
command = [
    sys.executable, "-B", cli, "sdlc", "--worktree",
    "Change only answer.txt to ready followed by a newline. Document the change in the handoff.",
    "--criterion", "answer.txt contains exactly ready followed by a newline",
    "--check", check, "--plan", "agy", "--implement", "opencode",
    "--review", "pi", "--document", "codex",
]
with (root / "interrupted.log").open("w") as log:
    with subprocess.Popen(command, env=env, start_new_session=True,
                          stdout=log, stderr=subprocess.STDOUT) as process:
        try:
            deadline = time.monotonic() + 300
            while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            if not marker.exists():
                raise SystemExit(f"Implementation did not start. See {log.name}")
            os.killpg(process.pid, signal.SIGINT)
            if process.wait(timeout=10) != 130:
                raise SystemExit(f"Expected exit status 130. See {log.name}")
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
PY

RUN=$(awk '$1 == "Run" {print $2; exit}' "$TEST_ROOT/interrupted.log")
test -n "$RUN"
atb status "$RUN" > "$TEST_ROOT/before-resume.json"
WORKTREE=$("$PYTHON" - "$TEST_ROOT/before-resume.json" <<'PY'
import json
from pathlib import Path
import sys

status = json.loads(Path(sys.argv[1]).read_text())
assert status["phase"] == "implement", status["phase"]
assert status["last_attempt"]["outcome"] == "interrupted"
path = Path(status["worktree"]["path"])
assert (path / "answer.txt").read_bytes() == b"partial\n"
assert not (path / "local-notes.txt").exists()
print(path)
PY
)
ok=0
atb resume "$RUN" 2>&1 | tee "$TEST_ROOT/resume.log" || ok=$?
atb status "$RUN" > "$TEST_ROOT/status.json"
atb status "$RUN" --events > "$TEST_ROOT/events.jsonl"
if [ "$ok" -ne 0 ]; then
  cat "$TEST_ROOT/status.json"
  exit "$ok"
fi

test "$(git rev-parse HEAD)" = "$ORIGINAL_HEAD"
test "$(git branch --show-current)" = "$ORIGINAL_BRANCH"
test "$(git status --porcelain)" = "$ORIGINAL_STATUS"
printf 'before\n' | cmp -s - answer.txt
test "$(git -C "$WORKTREE" branch --show-current)" = "atb/$RUN"
test "$(git -C "$WORKTREE" status --porcelain)" = ' M answer.txt'
(cd "$WORKTREE" && sh -c "$CHECK")

"$PYTHON" - "$TEST_ROOT" "$WORKTREE" <<'PY'
import json
from pathlib import Path
import sys

root, worktree = map(Path, sys.argv[1:])
status = json.loads((root / "status.json").read_text())
events = [json.loads(line) for line in (root / "events.jsonl").read_text().splitlines()]
assert status["phase"] == "completed"
assert Path(status["worktree"]["path"]) == worktree
handoffs = [e for e in events if e["type"] == "handoff"]
assert [e["phase"] for e in handoffs] == ["plan", "implement", "review", "document"]
assert handoffs[-2]["details"]["verdict"] == "pass"
metrics = status["phase_metrics"]
assert set(metrics) == {"plan", "implement", "test", "review", "document"}
assert metrics["implement"]["executions"] == 2
assert metrics["test"]["tokens"] is None
assert any(phase["token_reports"] for phase in metrics.values()), "No harness reported token usage"
for phase, data in metrics.items():
    assert data["duration_ms"] >= 0
    print(f"{phase}: {data['duration_ms']} ms, tokens={data['tokens']}")
(root / "documentation.md").write_text(handoffs[-1]["details"]["markdown"] + "\n")
print(f"PASS SDLC worktree, interruption, resume, and metrics ({status['id']})")
PY

printf 'Run checkout: %s\nEvidence: %s\n' "$WORKTREE" "$TEST_ROOT"
