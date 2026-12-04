#!/usr/bin/env bash
set -euo pipefail

ATB_REPO="${ATB_REPO:-$(pwd)}"
PYTHON="${PYTHON:-$(command -v python3.11 || command -v python3)}"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11+ required")'

TEST_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/atb-pr.XXXXXXXX")
TOOLBELT="$TEST_ROOT/agent-toolbelt"
export TOOLBELT_HOME="$TEST_ROOT/state"
printf 'Worktrees and evidence: %s\n' "$TEST_ROOT"
git -C "$ATB_REPO" fetch origin main
git -C "$ATB_REPO" worktree add --detach "$TOOLBELT" FETCH_HEAD
(cd "$TOOLBELT" && "$PYTHON" -B -m unittest -v)
atb() { "$PYTHON" -B "$TOOLBELT/toolbelt.py" "$@"; }
atb doctor --harness agy --harness opencode --harness pi --harness codex

mkdir "$TEST_ROOT/project"
cd "$TEST_ROOT/project"
git init -q -b main
git config user.name 'ATB Test'
git config user.email 'atb-test@example.invalid'
printf 'before\n' > answer.txt
touch atb.toml
git add answer.txt atb.toml
git commit -qm 'Add PR fixture'
BASE=$(git rev-parse HEAD)

if [ -n "${ATB_TEST_GITHUB_REPO:-}" ]; then
  if [[ ! "$ATB_TEST_GITHUB_REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
    printf 'Use OWNER/REPO for ATB_TEST_GITHUB_REPO.\n' >&2
    exit 2
  fi
  gh auth status --hostname github.com
  git remote add origin "git@github.com:$ATB_TEST_GITHUB_REPO.git"
  refs=$(git ls-remote origin)
  if [ -n "$refs" ]; then
    printf 'Use an empty GitHub repository for the publication test.\n' >&2
    exit 2
  fi
  git push origin HEAD:refs/heads/main
fi

CHECK='printf "ready\n" | cmp -s - answer.txt'
if sh -c "$CHECK"; then
  printf 'The baseline check unexpectedly passed.\n' >&2
  exit 1
fi

atb sdlc 'Change only answer.txt to ready followed by a newline.' \
  --worktree --criterion 'answer.txt is exactly ready followed by one newline' \
  --check "$CHECK" --plan agy --implement opencode --review pi --document codex \
  2>&1 | tee "$TEST_ROOT/sdlc.log"
RUN=$(awk '$1 == "Run" {print $2; exit}' "$TEST_ROOT/sdlc.log")
test -n "$RUN"

atb runs | tee "$TEST_ROOT/runs.txt"
grep -F "$RUN" "$TEST_ROOT/runs.txt"
atb pr "$RUN" > "$TEST_ROOT/pr-preview.md"
grep -F '+ready' "$TEST_ROOT/pr-preview.md"
grep -F '**test**: pass, exit 0' "$TEST_ROOT/pr-preview.md"

RUN_CHECKOUT="$TOOLBELT_HOME/worktrees/$RUN"
test "$(git -C "$RUN_CHECKOUT" rev-parse HEAD)" = "$BASE"
test "$(git -C "$RUN_CHECKOUT" status --porcelain)" = ' M answer.txt'
printf 'changed after verification\n' > "$RUN_CHECKOUT/answer.txt"
if atb pr "$RUN" --publish > "$TEST_ROOT/stale.log" 2>&1; then
  printf 'Publication unexpectedly accepted an unverified change.\n' >&2
  exit 1
fi
grep -F 'Checkout changed since verification' "$TEST_ROOT/stale.log"
test "$(git -C "$RUN_CHECKOUT" rev-parse HEAD)" = "$BASE"
printf 'ready\n' > "$RUN_CHECKOUT/answer.txt"
printf 'PASS: run listing, read-only preview, and verification guard\n'

if [ -n "${ATB_TEST_GITHUB_REPO:-}" ]; then
  PR=$(atb pr "$RUN" --publish)
  COMMIT=$(git -C "$RUN_CHECKOUT" rev-parse HEAD)
  test "$(atb pr "$RUN" --publish)" = "$PR"
  test "$(git -C "$RUN_CHECKOUT" rev-parse HEAD)" = "$COMMIT"
  test "$(git -C "$RUN_CHECKOUT" rev-parse HEAD^)" = "$BASE"
  test "$(gh pr view "$PR" --json isDraft,baseRefName,headRefOid \
    --jq '[.isDraft, .baseRefName, .headRefOid] | @tsv')" = "$(printf 'true\tmain\t%s' "$COMMIT")"
  printf '%s\n' "$PR" > "$TEST_ROOT/pr-url.txt"
  printf 'PASS: one commit and one draft PR %s\n' "$PR"
fi

test "$(git rev-parse HEAD)" = "$BASE"
test -z "$(git status --porcelain)"
printf 'Preview and logs: %s\n' "$TEST_ROOT"
