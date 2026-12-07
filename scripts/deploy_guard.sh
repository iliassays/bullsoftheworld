#!/usr/bin/env bash
# Deploy guard: nothing reaches the server or S3 unless it is committed AND merged into origin/main.
#
#   scripts/deploy_guard.sh [-C <repo>] [path ...]
#
# Passes (exit 0) only when, in <repo> (default: the current git repo):
#   1. the given paths (or, with no paths, the whole working tree) have no uncommitted or untracked changes;
#   2. HEAD is pushed and contained in origin/main (fetched fresh), i.e. merged to main.
# Prints the commit being deployed; put it in the deploy note / backup folder name.
# Rule (AGENTS.md "Deploy only from main"): run this before every scp / rsync / S3 upload / server-side copy.
set -euo pipefail

repo="."
if [[ "${1:-}" == "-C" ]]; then repo="$2"; shift 2; fi
cd "$repo"
root=$(git rev-parse --show-toplevel 2>/dev/null) || { echo "DEPLOY BLOCKED: $repo is not a git repository" >&2; exit 1; }
cd "$root"

paths=()
for p in "$@"; do
  case "$p" in
    /*) rel="${p#"$root"/}"; [[ "$rel" == "$p" ]] && { echo "DEPLOY BLOCKED: $p is outside $root (deploy from the repo, not a copy)" >&2; exit 1; }; paths+=("$rel") ;;
    *) paths+=("$p") ;;
  esac
done

dirty=$(git status --porcelain --untracked-files=all -- "${paths[@]:-.}")
if [[ -n "$dirty" ]]; then
  echo "DEPLOY BLOCKED: uncommitted changes in $(basename "$root"):" >&2
  echo "$dirty" | head -20 >&2
  echo "Commit them, merge to main, push, then deploy." >&2
  exit 1
fi

if ! git fetch -q origin main 2>/dev/null; then
  echo "DEPLOY BLOCKED: cannot fetch origin/main to confirm the commit is merged" >&2
  exit 1
fi
head=$(git rev-parse HEAD)
if ! git merge-base --is-ancestor "$head" origin/main; then
  echo "DEPLOY BLOCKED: HEAD $(git rev-parse --short HEAD) ($(git branch --show-current)) is not in origin/main." >&2
  echo "Merge it to main and push first (bullstreetai: put [skip ci] in the merge commit so GitHub deploy jobs do not run)." >&2
  exit 1
fi

echo "DEPLOY OK: $(basename "$root") $(git rev-parse --short HEAD) is committed and in origin/main"
