PY ?= python3
PR ?=
PERIOD ?=
OV ?=
L ?=
WITHOUT ?=
REASON ?=
ON ?=
SCENARIO ?= demo
N ?= 5

.PHONY: setup run run-one cards audit verify resume learn revoke control probe-access bench site demo test quota setup-live record live-smoke cold-read clean judge judge-check release-check release-stage preflight-bench

setup:
	pip install -e .[dev]
	$(PY) db/seed.py --sqlite out/ledger.db

run:
	$(PY) -m countersign run

run-one:
	$(PY) -m countersign run --pr $(PR)

cards:
	$(PY) -m countersign cards

audit:
	$(PY) -m countersign audit --period $(PERIOD)

verify:
	$(PY) tools/verify_chain.py out/audit/chain.jsonl --cards out/cards
	bash tools/secret_grep.sh

resume:
	$(PY) -m countersign resume --pr $(PR)

learn:
	$(PY) -m countersign learn --override $(OV)

revoke:
	$(PY) -m countersign revoke --learning $(L) --reason "$(REASON)" --on $(ON)

control:
	$(PY) -m countersign control --pr $(PR) --without $(WITHOUT)

probe-access:
	$(PY) -m countersign probe-access

bench:
	@test -n "$(RUNS)" -a -n "$(SEED)" || { echo "bench: RUNS and SEED are required. Fix: make bench RUNS=<n> SEED=<first seed>"; exit 2; }
	$(PY) -m countersign bench --runs $(RUNS) --seed $(SEED)

site:
	$(PY) -m countersign site

demo:
	$(PY) -m countersign demo

test:
	$(PY) -m pytest -q

# One command for judges: replay demo + viewer, then check every expected outcome (exit 1 if any is missing).
judge:
	MEKO_MODE=$${MEKO_MODE:-replay} $(PY) tools/judge_check.py

# Same checks on the out/ folder that already exists (no run).
judge-check:
	$(PY) tools/judge_check.py --no-run

quota:
	$(PY) -m countersign quota

setup-live:
	$(PY) -m countersign live setup

record:
	$(PY) -m countersign live record --scenario $(SCENARIO)

live-smoke:
	$(PY) -m countersign live smoke

cold-read:
	$(PY) -m countersign cold-read --n $(N)

release-check:
	tools/release_check.sh

# one-commit public tree of REF in a separate local repo (no remote), then every release check; FAST=1 skips clean clone + judge
release-stage:
	tools/make_release.sh $${REF:-main} $(if $(STAGE),$(STAGE)) $(if $(FAST),--fast)

clean:
	rm -rf out/

# zero-quota gate before a live bench seed ; quota/bench-seed1.sh runs it first
preflight-bench:
	$(PY) tools/preflight_bench.py --seed $${SEED:-1} --max-turns 96 --max-searches 20
