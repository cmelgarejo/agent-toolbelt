#!/usr/bin/env bash
set -euo pipefail
unset CDPATH

# Run against the fixture even when called from a Git hook or alternate index.
local_git_vars=$(git rev-parse --local-env-vars)
while IFS= read -r variable; do
  unset "$variable"
done <<< "$local_git_vars"
# Keep operator defaults out of the fixture's raw-byte comparisons.
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_ATTR_NOSYSTEM=1
export GIT_NO_REPLACE_OBJECTS=1

fixture_git() {
  git -c core.attributesFile=/dev/null "$@"
}

if [[ $# -eq 1 && $1 == init ]]; then
  checkout=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
  parent=$(cd -- "${TMPDIR:-/tmp}" && pwd -P)
  case $parent/ in
    "$checkout/"*)
      printf 'TMPDIR must resolve outside the Toolbelt checkout: %s\n' "$parent" >&2
      exit 1
      ;;
  esac
  fixture=$(mktemp -d "${parent%/}/atb-bot-skill.XXXXXXXX")
  fixture_git -C "$fixture" init -q --template=
  printf 'before\n' > "$fixture/answer.txt"
  chmod 0644 "$fixture/answer.txt"
  fixture_git -C "$fixture" -c core.autocrlf=false -c core.safecrlf=false add -f -- answer.txt
  fixture_git -C "$fixture" -c user.name='ATB Test' -c user.email='atb-test@example.invalid' \
    -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -qm 'Initialize bot skill fixture'
  baseline=$(fixture_git -C "$fixture" rev-parse --verify HEAD)
  printf '%s\n' "$fixture" "$baseline"
  exit
fi

if [[ $# -ne 3 || ( $1 != before && $1 != ready && $1 != ready-two-newlines ) ]]; then
  printf 'Usage: %s init | {before|ready|ready-two-newlines} FIXTURE BASELINE\n' "$0" >&2
  exit 2
fi

expected=$1
cd -- "$2"
if [[ $(pwd -P) != "$(fixture_git rev-parse --show-toplevel)" ||
      $(fixture_git rev-parse --verify HEAD) != "$3" ]]; then
  printf 'Expected the fixture root with its original HEAD.\n' >&2
  exit 1
fi

# An empty or ignored directory is still a change to this fixture.
shopt -s dotglob nullglob
for entry in ./*; do
  case $entry in
    ./.git|./answer.txt) ;;
    *)
      printf 'Unexpected fixture entry: %s\n' "$entry" >&2
      exit 1
      ;;
  esac
done

if [[ ! -f answer.txt || -L answer.txt || -z $(find answer.txt -prune -perm 0644 -print) ]]; then
  printf 'Expected answer.txt to be a regular file with mode 0644.\n' >&2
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
index_entry=$(fixture_git ls-files -v -- answer.txt)
status=$(fixture_git -c core.autocrlf=false -c core.safecrlf=false -c core.filemode=true status --porcelain=v1 --untracked-files=all --ignored)
if [[ $index_entry != "H answer.txt" || $status != "$expected_status" ]] ||
   ! expected_bytes | cmp -s - answer.txt; then
  printf 'Expected %s and fixture status [%s]. Observed status [%s].\n' \
    "$expected" "$expected_status" "$status" >&2
  exit 1
fi
printf '%s verified (byte comparison exit 0)\n' "$expected"
