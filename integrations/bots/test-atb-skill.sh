#!/usr/bin/env bash
set -euo pipefail

# Run against the fixture even when called from a Git hook or alternate index.
local_git_vars=$(git rev-parse --local-env-vars)
while IFS= read -r variable; do
  unset "$variable"
done <<< "$local_git_vars"
export GIT_NO_REPLACE_OBJECTS=1

if [[ $# -eq 1 && $1 == init ]]; then
  fixture=$(mktemp -d "${TMPDIR:-/tmp}/atb-bot-skill.XXXXXXXX")
  git -C "$fixture" init -q --template=
  printf 'before\n' > "$fixture/answer.txt"
  git -C "$fixture" -c core.autocrlf=false -c core.safecrlf=false add -f -- answer.txt
  git -C "$fixture" -c user.name='ATB Test' -c user.email='atb-test@example.invalid' \
    -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -qm 'Initialize bot skill fixture'
  baseline=$(git -C "$fixture" rev-parse --verify HEAD)
  printf '%s\n' "$fixture" "$baseline"
  exit
fi

if [[ $# -ne 3 || ( $1 != before && $1 != ready && $1 != ready-two-newlines ) ]]; then
  printf 'Usage: %s init | {before|ready|ready-two-newlines} FIXTURE BASELINE\n' "$0" >&2
  exit 2
fi

expected=$1
cd -- "$2"
if [[ $(pwd -P) != "$(git rev-parse --show-toplevel)" ||
      $(git rev-parse --verify HEAD) != "$3" ]]; then
  printf 'Expected the fixture root with its original HEAD.\n' >&2
  exit 1
fi

expected_status=''
if [[ $expected != before ]]; then
  expected_status=' M answer.txt'
fi

expected_bytes() {
  case $expected in
    ready-two-newlines) printf 'ready\n\n' ;;
    *) printf '%s\n' "$expected" ;;
  esac
}
index_entry=$(git ls-files -v -- answer.txt)
status=$(git -c core.autocrlf=false -c core.safecrlf=false -c core.filemode=true status --porcelain=v1 --untracked-files=all --ignored)
if [[ $index_entry != "H answer.txt" || $status != "$expected_status" ]] ||
   [[ ! -f answer.txt || -L answer.txt || -x answer.txt ]] ||
   ! expected_bytes | cmp -s - answer.txt; then
  printf 'Expected %s and fixture status [%s]. Observed status [%s].\n' \
    "$expected" "$expected_status" "$status" >&2
  exit 1
fi
printf '%s verified (byte comparison exit 0)\n' "$expected"
