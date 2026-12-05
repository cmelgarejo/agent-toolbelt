#!/usr/bin/env bash
set -euo pipefail
unset CDPATH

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
  printf 'before\n' > "$fixture/answer.txt"
  chmod 0644 "$fixture/answer.txt"
  printf '%s\n' "$fixture"
  exit
fi

if [[ $# -ne 2 || ( $1 != before && $1 != ready && $1 != ready-two-newlines ) ]]; then
  printf 'Usage: %s init | {before|ready|ready-two-newlines} FIXTURE\n' "$0" >&2
  exit 2
fi

expected=$1
fixture=$2
if [[ ! -d $fixture || -L $fixture ]]; then
  printf 'Expected the original fixture directory: %s\n' "$fixture" >&2
  exit 1
fi
cd -- "$fixture"

shopt -s dotglob nullglob
for entry in ./*; do
  if [[ $entry != ./answer.txt ]]; then
    printf 'Unexpected fixture entry: %s\n' "$entry" >&2
    exit 1
  fi
done

if [[ ! -f answer.txt || -L answer.txt || -z $(find answer.txt -prune -perm 0644 -print) ]]; then
  printf 'Expected answer.txt to be a regular file with mode 0644.\n' >&2
  exit 1
fi

expected_bytes() {
  case $expected in
    ready-two-newlines) printf 'ready\n\n' ;;
    *) printf '%s\n' "$expected" ;;
  esac
}

if ! expected_bytes | cmp -s - answer.txt; then
  printf 'answer.txt does not contain the expected bytes for %s.\n' "$expected" >&2
  exit 1
fi
printf '%s verified (byte comparison exit 0)\n' "$expected"
