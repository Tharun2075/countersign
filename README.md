<img src="site/assets/logo-final.svg" alt="Countersign logo: a pen nib on a wax seal" width="96" align="right">

# Countersign: procurement decisions you can replay, check and reopen
[![ci](https://github.com/Tharun2075/countersign/actions/workflows/ci.yml/badge.svg)](https://github.com/Tharun2075/countersign/actions/workflows/ci.yml)
**Theme 07 Best auditability** (ContextCon "Remember Everything"). Built on Meko by YugabyteDB.
Prototype. Synthetic data only: every person, vendor, cost centre and amount here is fictional.
A human decides above the threshold: agents propose, a deterministic rules engine verifies, and any escalation goes to a named human role.
Every decision leaves a Decision Card plus a tamper-evident log you can check offline.

Video: https://youtu.be/OsVFSf7SBrE · Live demo: https://tharun2075.github.io/countersign/ · Captions are burned into the video frames ([frame](docs/brand/video-caption-frame.png))

## What it does (60 seconds)
Countersign runs purchase requests (PRs) through five agents: `intake`, `budget`, `vendor_risk`, `policy` and `approver`.
Each agent **proposes** an outcome. The deterministic rules engine (`countersign/rules/`) is the **verifier**, and the card
outcome is always the verifier's. If an agent and the verifier disagree, the card says so.

- **PR-0019 is escalated, and the reason came from a person.** Earlier, approver Rohan Testwell overrode PR-0012
  (override OV-01). Countersign turned that override into learning **L-01**. When PR-0019 arrives, L-01 changes the
  decision: the card shows ESCALATE under clauses 4.4 and 6.3, cites L-01 and OV-01, says `procurement_committee`
  decides next, and shows the counterfactual: without learnings it would have been APPROVE.
- **PR-0023 is REJECT under clause 7.3.** Vendor V-007 is blacklisted. Two agents proposed reject, the verifier agrees,
  and the card lists all 25 clause checks with the one that failed. Plain-language read: [WALKTHROUGH.md](WALKTHROUGH.md).
- **Learnings can be taken back.** Learning L-02 (from override OV-02) let PR-0029, PR-0034 and PR-0038 through.
  Revoking L-02 computes its blast radius (those three PRs), reopens them, and writes new cards (`*.r1`) that ESCALATE
  under clause 7.5. Both the old and new cards stay in the log.

### What is new
A correction made by one human, on one agent's decision, becomes a learning that changes a *different* agent's decision
later, and the card proves which learning did it and where it came from. And when that learning turns out wrong:
revoke, see the blast radius, reopen every decision it touched. Memory that can be audited and undone.

Novelty check (2026-12-07, all 54 public repos for `contextcon meko`, pinned SHAs, `results/novelty/SUMMARY.md`):
4 of them can revoke a learned memory, but only stop its future use; rearview re-checks past decisions when a learning is
*added*. We found none that, on revoke, lists the past decisions that cited the learning and reopens exactly those.

## Quickstart (no keys, under 10 minutes)
Requires Python 3.11+.
```bash
git clone https://github.com/Tharun2075/countersign.git countersign && cd countersign
python3 -m venv .venv && . .venv/bin/activate   # Python 3.11+
make setup                         # pip install -e .[dev] and seed the synthetic ledger
MEKO_MODE=fake GB_LLM=off make demo
make verify                        # re-checks the hash chain and every card hash
MEKO_MODE=fake GB_LLM=off make test
```
No network call is made in this mode: Meko is an in-process fake and the agents use template proposals.
The demo prints `OK records=309 cards=43 head=...` (the head differs by mode) and writes:

| File | What it is |
|---|---|
| `out/cards/PR-*.json`, `PR-*.md` | 43 Decision Cards (40 PRs plus 3 reopened `*.r1` cards) |
| `out/audit/chain.jsonl`, `out/audit/HEAD` | tamper-evident hash-chained log (309 records) and its head |
| `out/audit-2026-09.md`, `out/audit-2026-10.md` | monthly audit reports |
| `out/learnings.json`, `out/revocations.json` | learnings with their source overrides; revocations with blast radius |
| `out/traces/` | per-conversation trace exports |
| `out/probe/` | the access probe: an agent tries to read outside its allow-list and is denied and logged |
| `out/site/` | static site of the cards |
| `out/ledger.db` | SQLite ledger (PostgreSQL / YugabyteDB YSQL via `GB_DB_URL=postgresql://...`) |

A re-run clears only these demo outputs; anything else in `out/` (bench results, a copy of the chain you tampered with) is left alone.

Modes: `MEKO_MODE=fake|replay|record|live`, `GB_LLM=off|replay|claude|record`. `fixtures/meko/` holds the live
recording of the 43 decisions made on 2026-12-07 (record phase: 442 Meko turns and 172 searches in the quota ledger).
`MEKO_MODE=replay GB_LLM=replay make demo` serves it back with no key and no network and prints
`OK records=309 cards=43 head=4fe8b6364e09...` on every run. This head differs from the one the
record run printed because the audit chain's first record was renamed after recording; the card hashes are the same
([LIMITS.md](LIMITS.md)). In that recording the approver agent agrees with the
rules verifier on 40/43 cards (PR-0006, PR-0010 and PR-0011 differ; the card outcome is always the verifier's).
Revoking L-02 reopens PR-0029, PR-0034 and PR-0038, and the access probe's cross-cost-centre ask (PR-0019) is denied
and logged as a `denial` record. The audit clock is fixed in fake and replay modes (business date 2026-09-01 plus the
record number), so every such run prints the same head; live and record runs use real time.
All 40 recorded Meko conversation ids resolved on the live service right after recording ([MEKO-USE.md](MEKO-USE.md)).
Bench-lite (8 memory-sensitive PRs, 2 live seeds, synthetic data, 2 seeds only, not a significance test): on both
seeds outcome accuracy 1.0 with learnings (arm A) vs 0.625 without (arm B), clause accuracy 0.875 vs 0.625; arm A
cited the right learning 3 times and one spurious time (PR-0031 cites L-01). Arm B blocked 0 `context_search` calls:
the agents never call it themselves, retrieval is done by our code, so the arms differ only in the learnings list
([METRICS.md](METRICS.md), generated from `results/bench-live/`). See [LIMITS.md](LIMITS.md).

Evidence pack, all offline (MEKO_MODE=fake, GB_LLM=off; zero Meko quota; none of these numbers is live Meko efficacy):
- **One agent's lesson changes another agent's call**: `python3 tools/cross_agent_check.py` shows gb-approver
  writing L-01 on PR-0012 and gb-policy reading it on PR-0019 (same memory id), its call moving approve to escalate.
- **Regression, 40 PRs x 2 arms x 10 seeds** (wiring/regression evidence only, `results/bench-offline/`): outcome
  accuracy 0.9975 with learnings vs 0.90 without.
- **Held-out, 20 new requests labelled and committed before any run** (`heldout/`, `results/heldout/`), 10 seeds:
  0.95 with learnings vs 0.90 without; the one shared miss is a label of ours the policy text contradicts (METRICS.md).
- **Audit timing, 24 fixed questions x 10 reps** (software timing, not a user study, `results/audit-timing/`): 24/24
  answered right from the cards; a card question takes under 1 ms, a full chain verify about 60 ms.

What changed since that recording (fake mode only so far, see [LIMITS.md](LIMITS.md)):
- each agent sends its own `agent_id` (`gb-<agent>`) on memory and search calls; Meko checks the owner only on
  conversation messages and reads, so which agent may read what is still enforced by our allow-list
  (`countersign/agents/allow.py`), not by Meko;
- each allow-listed SQL read is written into the step's Meko message (query, SHA-256, row count) and cited on the card;
- agent proposals come from each agent's own clause checks, with and without its learnings; the card shows both, and
  no agent reads the verifier's result;
- the Meko quota ledger is one shared file for every checkout.

## Expected outcomes checklist
- [x] `make demo` ends with `OK records=309 cards=43` ([tools/clean_clone_check.sh](tools/clean_clone_check.sh) runs it on a clean clone)
- [x] `out/cards/PR-0019.md`: ESCALATE, clauses 4.4 and 6.3, memory used L-01 from OV-01, counterfactual APPROVE ([data/expected.json](data/expected.json), checked by `test_t3_run_all_matches_expected` in [tests/test_orchestrator.py](tests/test_orchestrator.py))
- [x] `out/cards/PR-0023.md`: REJECT, clause 7.3 fail, vendor V-007 blacklisted ([data/expected.json](data/expected.json), same test)
- [x] `out/revocations.json`: L-02 revoked, blast radius PR-0029, PR-0034, PR-0038; their `*.r1` cards ESCALATE under 7.5 (`test_revoke_blast_radius_reopen` in [tests/test_learn.py](tests/test_learn.py))
- [x] PR-0031: the run is killed mid-PR (exit 137), resumed from its checkpoint, and ends ESCALATE under 4.3, 7.6, 8.2 (`test_t10_crash_and_resume` in [tests/test_orchestrator.py](tests/test_orchestrator.py))
- [x] `out/probe/`: the denied read is in the log as a `denial` record (rule 3.7) (`test_t8_probe_access_denied_and_recorded` in [tests/test_orchestrator.py](tests/test_orchestrator.py))
- [x] Edit any byte of `out/audit/chain.jsonl` and `make verify` fails (`test_chain_ok_and_n6_byte_flip` in [tests/test_card_audit.py](tests/test_card_audit.py))
- [x] gb-policy uses gb-approver's L-01 on PR-0019 and changes its call (`python3 tools/cross_agent_check.py` ends `OK cross-agent L-01`; `tests/test_cross_agent.py`)
- [x] Novelty claim is pinned: 54 repos with URL, SHA, query, date and match in [results/novelty/](results/novelty/SUMMARY.md)
- [x] Offline, held-out and timing numbers each name mode, PR count, arms and seeds ([METRICS.md](METRICS.md#evidence-pack-offline))

## Where judges should look
| Criterion | Where to look |
|---|---|
| Auditability (theme 07) | `out/cards/*.md`, `out/audit/chain.jsonl`, `tools/verify_chain.py`, [WALKTHROUGH.md](WALKTHROUGH.md) |
| Use of Meko | [MEKO-USE.md](MEKO-USE.md) (seven Meko parts, each with file:line) |
| Memory that changes behaviour | PR-0019 card (L-01 from OV-01), `countersign/learn.py` |
| Correctness and safety | `countersign/rules/`, `countersign/agents/allow.py`, [ARCHITECTURE.md](ARCHITECTURE.md) |
| Evidence of results | [METRICS.md](METRICS.md), `countersign/bench.py` |
| Honesty about limits | [LIMITS.md](LIMITS.md) |

Full map: [docs/criteria-map.md](docs/criteria-map.md).

## Licence
MIT. Dependencies: MIT/Apache-2.0/BSD/ISC/MPL only.
