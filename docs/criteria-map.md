# Criteria map: where a judge finds the evidence

One row per scoring criterion and per item of its top anchor; each row points at the file, command or video time
that proves it. Numbers are not copied here: they live in the linked file, so they cannot drift.
`tests/test_docs.py` fails when a path in this map does not exist or a row calls a part missing that MEKO-USE.md
lists as done.

Offline commands, no key and no network:
- `MEKO_MODE=replay GB_LLM=replay make judge`: replays the live Meko recording in `fixtures/meko/`, then checks
  every expected outcome (exit 1 if one is missing). CI runs it with the network blocked (`.github/workflows/ci.yml`).
- `MEKO_MODE=fake GB_LLM=off make demo`: the same pipeline on the built-in fake Meko.

Video: https://youtu.be/OsVFSf7SBrE ([docs/VIDEO.json](VIDEO.json) holds duration and story-section starts; the
film was uploaded unlisted on 2026-12-09).

## Use of Meko (30%)

| Anchor item | Proof |
|---|---|
| All seven parts, each mapped to file:line and a trace ID | [MEKO-USE.md](../MEKO-USE.md) table; `python3 tools/meko_use_check.py --strict` checks every file:line holds the named call and every trace ID is in `fixtures/meko/ids.json` |
| Each part shown in the video with a timestamp | [MEKO-USE.md "Where Meko shows in the demo video"](../MEKO-USE.md#where-meko-shows-in-the-demo-video): no per-criterion chapters; one row per Meko part with the time it is named on screen (the "Seven parts of Meko" panel at 0:21 and 1:06) |
| 1 Conversations | `countersign/orchestrator.py` (one conversation per PR, one message per step); card section "Trace and hashes" |
| 2 Memory and 3 Learnings, one agent's learning read by a different agent | `countersign/learn.py`, `countersign/agents/policy.py`; `python3 tools/cross_agent_check.py` ends `OK cross-agent L-01`; card `out/cards/PR-0019.md` "Memory used" |
| 4 Knowledge base | `countersign/meko/kb.py` |
| 5 Artifacts (cards and the audit head) | `countersign/orchestrator.py`, `countersign/audit.py`; `out/cards/` |
| 6 Decision traces | `countersign/traces.py` rebuilds them from conversation messages (Meko has no traces API, MEKO-USE.md "Meko gaps"); `out/traces/` |
| 7 Postgres / SQL inside the context | Live for PR-0019: [results/live-pr-0019/](../results/live-pr-0019/) (`results/live-pr-0019/readback.json` is the conversation read back from live Meko; each step message carries the SQL text, hash and row count); `python3 tools/live_pr0019_check.py results/live-pr-0019` checks it offline; code rows in MEKO-USE.md row 7 |
| Trace IDs resolve in live Meko | `tools/trace_check.py`; result in MEKO-USE.md intro and [LIMITS.md "State of this commit"](../LIMITS.md#state-of-this-commit) |
| 3+ datapacks with stated access rules, denials logged | [MEKO-USE.md "Datapacks and who may read them"](../MEKO-USE.md#datapacks-and-who-may-read-them); `countersign/agents/allow.py`, `countersign/meko/guard.py`; `MEKO_MODE=fake GB_LLM=off make probe-access` -> `out/probe/` (replay: `make judge` checks the denial record) |

Still true, and why (LIMITS.md "State of this commit"): the SQL text is live for PR-0019 only; the other decisions
are replay of `fixtures/meko/`, whose step messages hold the SQL hash but not the text.

## Impact and usefulness (25%)

| Anchor item | Proof |
|---|---|
| Named user and the decision they make: the approver who signs off purchase requests | [README.md](../README.md) "What it does" |
| 10+ traced decisions | `out/cards/` and `out/traces/` after `make demo` (count in README "Expected outcomes checklist") |
| Non-technical walkthrough | [WALKTHROUGH.md](../WALKTHROUGH.md) |
| Audit report from trace data | `make audit PERIOD=2026-09` -> `out/audit-2026-09.md` |
| Replay / resume | `make resume PR=...`; PR-0031 kill and resume in README "Expected outcomes checklist" |
| Expected-outcomes checklist with a link per item | README.md "Expected outcomes checklist" |
| Measured before/after number with run count | [METRICS.md](../METRICS.md) (mode, PR count, arms and seeds stated per result) |

## Technical execution (20%)

| Anchor item | Proof |
|---|---|
| One seed command + one run command | README.md "Quickstart" (`make setup`, `make demo`); `tools/clean_clone_check.sh` runs it on a clean clone |
| Offline mode for judges without a key | Replay of the live record: `MEKO_MODE=replay GB_LLM=replay make judge` (`fixtures/meko/`, `tests/test_replay_golden.py`); fake mode: `countersign/meko/fake.py` |
| Automated tests in CI | `tests/`; `.github/workflows/ci.yml` |
| Architecture diagram whose boxes match folders | [ARCHITECTURE.md](../ARCHITECTURE.md) |
| Tamper-evident log check | `make verify` (`tools/verify_chain.py`) |
| Demo link | `make site` -> `out/site/`; live demo link in README line 10 |

## Innovation (15%)

| Anchor item | Proof |
|---|---|
| Less crowded theme | Theme 07, README.md first lines |
| Agent A's learning changes agent B's later decision, cited by memory id and author | card `out/cards/PR-0019.md`; `out/learnings.json`; `python3 tools/cross_agent_check.py`; video: MEKO-USE.md video table, part 2 |
| A learning can be revoked and later cards stop citing it | `make revoke ...` -> `out/revocations.json`; README "What is new" (L-02) |
| Mechanism absent from the public `contextcon meko` repos | README.md "What is new"; [results/novelty/SUMMARY.md](../results/novelty/SUMMARY.md) |
| Agents propose, a deterministic verifier decides, a human above threshold | ARCHITECTURE.md; `countersign/rules/` |

## Presentation (6%) and design consistency (4%)

| Anchor item | Proof |
|---|---|
| Video under 5 minutes, voice-over, burned-in captions, six story sections by time (no per-criterion chapters) | https://youtu.be/OsVFSf7SBrE; story sections and duration in [docs/VIDEO.json](VIDEO.json); caption frame `docs/brand/video-caption-frame.png` |
| Slides, one per criterion | [docs/deck/deck.pdf](deck/deck.pdf) (text in [DECK.txt](deck/DECK.txt), sources in `docs/deck/src/`) |
| Docs cover architecture, Meko use and metrics | README.md, ARCHITECTURE.md, MEKO-USE.md, METRICS.md, LIMITS.md, WALKTHROUGH.md |
| Site and charts | `countersign/site.py`, `countersign/chart_svg.py` |
| Site, README logo, deck and video frames use only BRAND.lock tokens | `python3 tools/brand_check.py --all out/site` (run in CI) writes `docs/brand/contact-sheet.png`; renders in `docs/brand/` |
