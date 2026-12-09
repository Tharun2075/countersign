#!/usr/bin/env bash
# Release check: no AWS access key id anywhere in the git history of the repo to be published.
# Usage: tools/release_check.sh [repo-path]   (make release-check)
set -u
REPO="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
HITS="$(git -C "$REPO" log --all --format='%h %s' -G 'AKIA[0-9A-Z]{16}')" || { echo "RESULT: FAIL git log failed in $REPO"; exit 1; }
if [ -n "$HITS" ]; then
  echo "$HITS" | head -20
  echo "RESULT: FAIL $(echo "$HITS" | wc -l | tr -d ' ') commit(s) add or remove an AWS key id (AKIA...)."
  echo "Fix: publish from a fresh single-commit history: git checkout --orphan release && git add -A && git commit -m 'Release' ; push only that branch (see RELEASE-TODO.md)"
  exit 1
fi
echo "RESULT: OK no AKIA key ids in git history ($REPO)"
