#!/usr/bin/env bash
set -euo pipefail

if [[ $# -eq 1 && $1 == init ]]; then
  fixture=$(mktemp -d "${TMPDIR:-/tmp}/atb-bot-skill.XXXXXXXX")
  git -C "$fixture" init -q
  printf 'before\n' > "$fixture/answer.txt"
  git -C "$fixture" add answer.txt
  git -C "$fixture" -c user.name='ATB Test' -c user.email='atb-test@example.invalid' \
    -c commit.gpgsign=false commit -qm 'Initialize bot skill fixture'
  git -C "$fixture" update-ref refs/atb-fixture/baseline HEAD
  printf '%s\n' "$fixture"
  exit
fi

if [[ $# -ne 2 || ( $1 != before && $1 != ready ) ]]; then
  printf 'Usage: %s init | {before|ready} FIXTURE\n' "$0" >&2
  exit 2
fi

expected=$1
cd -- "$2"
if [[ $(pwd -P) != "$(git rev-parse --show-toplevel)" ||
      $(git rev-parse HEAD) != "$(git rev-parse --verify refs/atb-fixture/baseline)" ]]; then
  printf 'Expected the fixture root with its original HEAD.\n' >&2
  exit 1
fi

expected_status=''
if [[ $expected == ready ]]; then
  expected_status=' M answer.txt'
fi
status=$(git -c core.filemode=true status --porcelain=v1 --untracked-files=all --ignored)
if [[ $status != "$expected_status" ]] ||
   [[ ! -f answer.txt || -L answer.txt ]] ||
   ! printf '%s\n' "$expected" | cmp -s - answer.txt; then
  printf 'Expected %s and fixture status [%s]. Observed status [%s].\n' \
    "$expected" "$expected_status" "$status" >&2
  exit 1
fi
printf '%s verified (byte comparison exit 0)\n' "$expected"
