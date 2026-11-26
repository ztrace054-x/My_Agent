#!/usr/bin/env bash
set -euo pipefail

if (( $# < 3 || $# > 4 )); then
  echo 'Usage: preflight.sh PROJECT EXPECTED_BRANCH VENV [EXPECTED_COMMIT]' >&2
  exit 2
fi
package_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo=$1
expected_branch=$2
venv=$3
baseline=$(<"$package_dir/BASE_COMMIT.txt")
expected=${4:-$baseline}

fail() {
  printf 'FAIL %s\n' "$1" >&2
  exit 1
}

[[ $(uname -s) == Linux ]] || fail 'Linux is required'
[[ $baseline =~ ^[0-9a-f]{40}$ && $expected =~ ^[0-9a-f]{40}$ ]] || fail 'Invalid commit identifier'
actual_root=$(git -C "$repo" rev-parse --show-toplevel) || fail 'Repository unavailable'
[[ "$(realpath -e -- "$repo")" == "$actual_root" ]] || fail 'Expected repository root'
head=$(git -C "$repo" rev-parse --verify HEAD) || fail 'HEAD unavailable'
branch=$(git -C "$repo" branch --show-current) || fail 'Branch unavailable'
[[ $head == "$expected" && $branch == "$expected_branch" ]] || fail 'Branch or commit mismatch'
git -C "$repo" merge-base --is-ancestor "$baseline" "$head" || fail 'Unverified baseline ancestry'
status=$(git -C "$repo" status --porcelain=v1 --untracked-files=all --ignore-submodules=none) || fail 'Working tree unavailable'
[[ -z $status ]] || fail 'Staged, unstaged or untracked paths present'
index_flags=$(git -C "$repo" ls-files -v) || fail 'Index flags unavailable'
if [[ $index_flags =~ (^|$'\n')([a-z]|S)\  ]]; then
  fail 'Index contains assume-unchanged or skip-worktree entries'
fi
for path in "$repo" "$venv"; do
  [[ -d "$path" && ! -L "$path" ]] || fail 'Missing or linked project or virtual environment'
  mode=$(stat -c %a -- "$path") || fail 'Directory mode unavailable'
  (( (8#$mode & 8#022) == 0 )) || fail 'Directory writable by group or others'
done
[[ -x "$venv/bin/python" ]] || fail 'Missing virtual environment interpreter'
command -v setpriv >/dev/null 2>&1 || fail 'Missing util-linux setpriv required for process-local R6 identity test'
"$venv/bin/python" -I -c 'import socket, sys, langgraph, pydantic; assert sys.version_info[:3] == (3, 12, 14) and sys.prefix != sys.base_prefix and hasattr(socket, "SO_PEERCRED")' || fail 'Unexpected interpreter or dependencies'
"$venv/bin/python" -I -m pip check || fail 'Invalid dependencies'
printf 'PASS branch=%s head=%s baseline=%s\n' "$branch" "$head" "$baseline"
