#!/usr/bin/env bash
# Clean-clone check: clone the repo into a fresh temp folder, follow the README Quickstart word for word,
# and time it from clone to the first full scenario (the demo's OK line). Fails if over 10 minutes.
# Usage: tools/clean_clone_check.sh [repo-path-or-url] [log-file]
set -u
SRC="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
LOG="${2:-/dev/stdout}"
LIMIT=600
PYBIN="${PYTHON:-python3}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/gb-cleanclone.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
{
  echo "clean-clone check  source=$SRC  commit=$(git -C "$SRC" rev-parse --short HEAD 2>/dev/null)  python=$($PYBIN --version 2>&1)"
  echo "started $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  t0=$(date +%s)
  step() { local s=$(date +%s); echo "+ $*"; "$@" > "$WORK/step.log" 2>&1; local rc=$?
           echo "  exit=$rc  $(( $(date +%s) - s ))s  (last line: $(tail -1 "$WORK/step.log" | cut -c1-160))"
           [ $rc -eq 0 ] || { tail -15 "$WORK/step.log"; echo "RESULT: FAIL at: $*"; exit 1; }; }
  cd "$WORK"
  step git clone -q "$SRC" countersign
  cd countersign
  step "$PYBIN" -m venv .venv
  . .venv/bin/activate
  step make setup
  export MEKO_MODE=fake GB_LLM=off
  step make demo
  t1=$(date +%s)
  grep -q "OK records=309 cards=43" "$WORK/step.log" || { echo "RESULT: FAIL demo did not print OK records=309 cards=43"; exit 1; }
  echo "first full scenario after $(( t1 - t0 ))s"
  FAILED=""
  soft() { local s=$(date +%s); echo "+ $*"; "$@" > "$WORK/step.log" 2>&1; local rc=$?
           echo "  exit=$rc  $(( $(date +%s) - s ))s  (last line: $(tail -1 "$WORK/step.log" | cut -c1-160))"
           [ $rc -eq 0 ] || { grep -E "^FAILED|ReplayMiss|^RESULT|^Fix:" "$WORK/step.log" | head -5 | cut -c1-200; FAILED="$FAILED [$*]"; }; }
  soft make verify
  soft make test
  soft make site
  soft tools/release_check.sh "$SRC"   # AKIA key ids in history: publish from an orphan branch (RELEASE-TODO.md)
  total=$(( $(date +%s) - t0 ))
  echo "total ${total}s (limit to first scenario ${LIMIT}s)"
  [ $(( t1 - t0 )) -le $LIMIT ] || { echo "RESULT: FAIL first scenario took $(( t1 - t0 ))s"; exit 1; }
  [ -z "$FAILED" ] || { echo "RESULT: FAIL clone to first scenario in $(( t1 - t0 ))s, but these steps failed:$FAILED"; exit 1; }
  echo "RESULT: PASS clone to first scenario in $(( t1 - t0 ))s"
} 2>&1 | tee "$LOG" >/dev/null
exit "${PIPESTATUS[0]}"
