#!/usr/bin/env bash
# Release staging: copy the tracked tree of one ref into a separate local repo as ONE orphan commit, then check it.
# The old history (commits with AWS key ids, RELEASE-TODO.md) never leaves this repo; publish only the staging repo.
# Usage: tools/make_release.sh [ref] [staging-dir] [--fast]   (make release-stage [REF=main] [STAGE=...] [FAST=1])
#   ref          default main
#   staging-dir  default <folder holding this repo>/release-staging; rebuilt from scratch on every run
#   --fast       skip the clean-clone check and the replay judge (both take minutes)
# Never adds a remote and never pushes. Prints PASS/FAIL per check; every FAIL ends with "Fix: <exact change>".
set -u
SRC="$(cd "$(dirname "$0")/.." && pwd)"
COMMON="$(cd "$SRC" && cd "$(git rev-parse --git-common-dir)" && pwd)"   # main repo .git, also from a worktree
FAST=0; ARGS=()
for a in "$@"; do [ "$a" = "--fast" ] && FAST=1 || ARGS+=("$a"); done
REF="${ARGS[0]:-main}"
STAGE="${ARGS[1]:-$(dirname "$(dirname "$COMMON")")/release-staging}"
EXCLUDE="$SRC/tools/release-exclude.txt"
PYBIN="${PYTHON:-python3}"
MARK=".release-staging"   # marker inside STAGE/.git: only a folder carrying it is ever deleted
WORK="$(mktemp -d "${TMPDIR:-/tmp}/gb-release.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
fails=0
pass() { echo "PASS $1"; }
fail() { fails=$((fails + 1)); echo "FAIL $1"; echo "  Fix: $2"; }

sha="$(git -C "$SRC" rev-parse --verify -q "$REF^{commit}")" || { echo "FAIL ref $REF not found"; echo "  Fix: pass an existing branch or commit: tools/make_release.sh main"; exit 1; }
echo "release staging  ref=$REF ($(git -C "$SRC" rev-parse --short "$sha"))  stage=$STAGE"

# 1. build the staging repo from scratch (one commit, no remote)
case "$STAGE" in "$SRC"|"$SRC"/*|"$(dirname "$COMMON")"|"$(dirname "$COMMON")"/*)
  echo "FAIL staging dir is inside the source repo"; echo "  Fix: pick a folder outside $SRC"; exit 1;; esac
if [ -e "$STAGE" ]; then
  if [ -f "$STAGE/.git/$MARK" ]; then rm -rf "$STAGE"
  elif [ -z "$(ls -A "$STAGE")" ]; then rmdir "$STAGE"
  else echo "FAIL $STAGE exists and was not made by this script"; echo "  Fix: move it away or pass another staging dir"; exit 1; fi
fi
mkdir -p "$STAGE"
git -C "$SRC" archive --format=tar "$sha" | tar -x -C "$STAGE" || { echo "FAIL git archive $REF"; exit 1; }
while IFS= read -r p; do
  case "$p" in ''|'#'*) continue;; esac
  rm -f "$STAGE/$p"
done < <(git -C "$SRC" show "$sha:tools/release-exclude.txt" 2>/dev/null || cat "$EXCLUDE")
git -C "$STAGE" init -q -b main
touch "$STAGE/.git/$MARK"
g() { git -C "$STAGE" -c core.hooksPath=/dev/null -c commit.gpgsign=false -c user.name=THATCHED \
        -c user.email="${RELEASE_EMAIL:-noreply@thatched.ai}" "$@"; }
g add -A -f   # -f: the stage holds only tracked files (git archive); keep force-tracked ones under ignored dirs like results/*/out/
GIT_AUTHOR_DATE="$(git -C "$SRC" log -1 --format=%aI "$sha")" GIT_COMMITTER_DATE="$(git -C "$SRC" log -1 --format=%cI "$sha")" \
  g commit -q -m "Countersign release" || { echo "FAIL commit in $STAGE"; exit 1; }
echo "staged $(git -C "$STAGE" ls-files | wc -l | tr -d ' ') files as $(git -C "$STAGE" rev-parse --short HEAD)"

# 2. checks on the staging repo
n=$(git -C "$STAGE" rev-list --all --count)
[ "$n" = 1 ] && pass "history: 1 commit" || fail "history has $n commits" "rerun tools/make_release.sh (it rebuilds $STAGE from scratch)"
[ -z "$(git -C "$STAGE" remote)" ] && pass "no remote" || fail "staging repo has a remote" "git -C $STAGE remote remove <name>; the owner adds the remote only at publish time"
who="$(git -C "$STAGE" log --format='%an <%ae> %cn %B')"
if echo "$who" | grep -qiE 'claude|anthropic|co-authored'; then fail "commit names Claude/Anthropic" "commit as THATCHED only (unset RELEASE_EMAIL overrides, rerun)"
else pass "author THATCHED, no AI attribution"; fi
left=""; while IFS= read -r p; do case "$p" in ''|'#'*) continue;; esac; [ -e "$STAGE/$p" ] && left="$left $p"; done < "$EXCLUDE"
[ -z "$left" ] && pass "local-only files left out" || fail "local-only files in release:$left" "list them in tools/release-exclude.txt and rerun"
if out="$("$SRC/tools/release_check.sh" "$STAGE" 2>&1)"; then pass "no AKIA key id in history"; else fail "AKIA key id in history: $(echo "$out" | tail -1)" "remove the key id from $REF (replace with <masked>), rotate the AWS key, rerun"; fi
if out="$(cd "$STAGE" && bash tools/secret_grep.sh 2>&1)"; then pass "secret_grep: $(echo "$out" | tail -1)"
else fail "secret_grep: $(echo "$out" | grep ^FAIL | tr '\n' ' ')" "$(echo "$out" | grep 'Fix:' | head -1 | sed 's/^ *Fix: //')"; fi
if command -v gitleaks >/dev/null 2>&1; then
  cfg="$STAGE/.gitleaks.toml"; [ -f "$cfg" ] || cfg="$SRC/.gitleaks.toml"   # ref older than the config: use ours
  if gitleaks git "$STAGE" --config "$cfg" --no-banner --no-color --redact --report-path "$WORK/gitleaks.json" >"$WORK/gitleaks.log" 2>&1; then pass "gitleaks: no leaks"
  else fail "gitleaks: $(tail -1 "$WORK/gitleaks.log")" "run gitleaks git $STAGE --config $cfg --redact -v; remove each real secret from $REF (or allowlist a proven non-secret in .gitleaks.toml), rerun"; fi
else echo "note: gitleaks not installed, skipped"; fi
# name: the public name is Countersign; the old name stays only inside recorded Meko data (fixtures/meko, results). Pattern split so this file never matches itself.
oldname="$(git -C "$STAGE" grep -IliE 'gla''ss-?box' -- ':!fixtures/meko' ':!results' | tr '\n' ' ')"
if [ -z "$oldname" ]; then pass "name: no old product name outside fixtures/meko and results"
else fail "name: old product name in: $oldname" "rename to Countersign in those files in $REF (recorded Meko values go through countersign/recorded.py), rerun"; fi
# pii: no real address, home path or company phone in the public tree. Patterns are split so this file never matches itself.
# Allowed addresses: noreply@thatched.ai and fictional data domains (example.*, *.example, *.invalid), as the recorder mask keeps them.
mail="$(git -C "$STAGE" grep -IhoE '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}' | sort -u \
  | grep -viE '(@|\.)example(\.[a-z]+)*$|\.invalid$|^[-._%+]*noreply@thatched\.ai$' || true)"
mailf="$(git -C "$STAGE" grep -IlE '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}' | while IFS= read -r f; do
  grep -oE '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}' "$STAGE/$f" | grep -viqE '(@|\.)example(\.[a-z]+)*$|\.invalid$|^[-._%+]*noreply@thatched\.ai$' && printf '%s ' "$f"; done)"
priv="$(git -C "$STAGE" grep -IlE '/(Us''ers|ho''me)/|80742''20845|90002''20845' | tr '\n' ' ')"
if [ -z "$mail" ] && [ -z "$priv" ]; then pass "pii: no email (outside noreply/example/invalid), no home path, no company phone"
else
  [ -n "$mail" ] && fail "pii: $(echo "$mail" | wc -l | tr -d ' ') email address(es) in: $mailf" "in $REF replace each address in those files with <masked-email> (fixtures: re-record or mask; code/docs: use an example.invalid address), rerun"
  [ -n "$priv" ] && fail "pii: home path or company phone in: $priv" "in $REF replace each home path in those files with a repo-relative path or <path>, drop the phone number, rerun"
fi

if [ "$FAST" = 1 ]; then echo "note: --fast, clean-clone check and replay judge skipped"
else
  if bash "$SRC/tools/clean_clone_check.sh" "$STAGE" "$WORK/clean.log"; then pass "clean clone: $(grep '^RESULT' "$WORK/clean.log")"
  else fail "clean clone: $(grep '^RESULT' "$WORK/clean.log" || tail -1 "$WORK/clean.log")" "follow the README Quickstart in a fresh clone of $STAGE, fix the failing step in $REF, rerun"; fi
  # replay judge in a second fresh clone, no keys, with the SAME GB_LLM the CI judge step sets (2026-12-07: CI ran
  # GB_LLM=off while this check unset it, so CI failed on GitHub with ReplayMiss although this check passed)
  CI_LLM=$(grep -o 'MEKO_MODE=replay GB_LLM=[a-z]*' "$SRC/.github/workflows/ci.yml" | head -1 | cut -d= -f3)
  [ -n "$CI_LLM" ] || fail "CI judge step GB_LLM not found" "keep 'MEKO_MODE=replay GB_LLM=<mode>' in the judge step of .github/workflows/ci.yml"
  (
    set -e; cd "$WORK"; git clone -q "$STAGE" judge; cd judge
    "$PYBIN" -m venv .venv; . .venv/bin/activate
    make setup >"$WORK/judge.log" 2>&1
    env -u MEKO_API_KEY -u ANTHROPIC_API_KEY -u GB_DB_URL MEKO_MODE=replay GB_LLM="${CI_LLM:-replay}" make judge >>"$WORK/judge.log" 2>&1
  ) && pass "MEKO_MODE=replay make judge: $(tail -1 "$WORK/judge.log" | cut -c1-120)" \
    || { fail "MEKO_MODE=replay make judge: $(grep -E 'FAIL|Error' "$WORK/judge.log" | head -2 | tr '\n' ' ' | cut -c1-200)" \
              "run MEKO_MODE=replay make judge on $REF, fix what it names (re-record with make record SCENARIO=demo if replay misses), rerun"; }
fi

echo "staging commits: $(git -C "$STAGE" rev-list --all --count)  files: $(git -C "$STAGE" ls-files | wc -l | tr -d ' ')"
if [ "$fails" = 0 ]; then echo "RESULT: PASS $STAGE is ready to publish (owner go needed: add remote, push main)"; exit 0; fi
echo "RESULT: FAIL $fails check(s) failed; do not publish $STAGE"; exit 1
