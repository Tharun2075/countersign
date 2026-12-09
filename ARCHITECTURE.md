# Architecture

Prototype on synthetic data. Agents propose; a deterministic verifier decides the card outcome; a human decides
above the threshold.

## The one rule: LLMs propose, the rules engine verifies
- **Agents propose.** Five agents in `countersign/agents/`. `intake`, `budget` and `vendor_risk` run on the fast tier
  (Claude Haiku, `GB_LLM_MODEL_FAST`); `policy` and `approver` on the strong tier (Claude Sonnet,
  `GB_LLM_MODEL_STRONG`). Each agent's tier is set in its module; the call goes through `countersign/llm.py` `ask()`.
  With `GB_LLM=off` (CI and the default demo) no model is called: each agent runs its own clause checks on the PR facts
  plus the learnings it was given (`DecisionCtx.agent_checks`, `countersign/orchestrator.py:191`) and turns them into a
  proposal (`Agent.template_proposal`, `countersign/agents/base.py:160`). It never reads the verifier's findings.
- **The verifier decides.** `DecisionCtx.verify` (`countersign/orchestrator.py:207`) runs the clause checks in
  `countersign/rules/clauses.py` and `rules.precedence.decide` (`countersign/rules/precedence.py:16`): any `flag` escalates
  to `procurement_committee`, otherwise any `fail` rejects, otherwise approve. The card's `outcome` is always this
  result. Each agent's proposal is stored next to it (`agent_proposals`), with a `disagreement` field when they differ.
- **A human decides above the threshold.** An ESCALATE card names the human role that decides next. Overrides made by
  people are recorded and can become learnings (`countersign/learn.py`).

## Diagram
```mermaid
flowchart LR
  data["data/ + db/<br/>synthetic ledger"] --> dbpy["countersign/db.py<br/>SQLite or PostgreSQL/YSQL"]
  demo["countersign/demo.py<br/>(make demo)"] --> orch["countersign/orchestrator.py<br/>DecisionCtx, _run_step"]
  orch --> agents["countersign/agents/<br/>intake, budget, vendor_risk,<br/>policy, approver"]
  agents --> allow["countersign/agents/allow.py<br/>allow-list (boundary)"]
  allow --> dbpy
  agents --> llm["countersign/llm.py<br/>off / replay / claude / record"]
  orch --> rules["countersign/rules/<br/>facts, clauses, precedence<br/>(verifier)"]
  orch --> learn["countersign/learn.py<br/>overrides, learnings, revoke"]
  orch --> meko["countersign/meko/<br/>client, guard, quota, transport,<br/>fake, kb, lag"]
  learn --> meko
  orch --> card["countersign/card.py<br/>Decision Card"]
  orch --> audit["countersign/audit.py<br/>hash chain"]
  card --> out["out/cards, out/audit"]
  audit --> out
  out --> verify["tools/verify_chain.py"]
  out --> site["countersign/site.py<br/>out/site"]
  orch --> traces["countersign/traces.py<br/>out/traces"]
```

## Security: database TLS

The AMP ledger password only leaves over TLS that proved the server: a CA file (`sslrootcert`), the system CAs
(verify-full, the default for a remote host), or, for `sslmode=require`, a pinned SHA-256 of the server certificate
checked inside `PinnedContext.wrap_socket` (`db/seed.py`) before pg8000 sends the startup message. Unverified TLS
needs `GB_PG_INSECURE=1`. Recorded fixtures carry no presigned URL signatures: the recorder masks `X-Amz-*` query
values at write time and `tools/secret_grep.sh` (run by `make verify` and CI) fails on any that remain.

## Security boundary: the allow-list
`countersign/agents/allow.py` is the boundary. `ALLOW` (line 8) lists, per agent, the SQL queries, datapacks (`dp:`),
memory (`mem:`) and knowledge base (`kb:`) resources it may read. `check()` (line 34) raises `AccessDenied` (clause 3.7)
for anything else:
- `intake` reads only its own PR's rows (`OWN_PR_ONLY`, line 25);
- `budget` reads the `gb-budget` datapack only for the PR's own cost centre;
- `approver` reads findings only, never raw data.

A denial is not hidden: `_run_step` writes it to the log as a `denial` record and it shows on the card under
"Denied access". `make probe-access` shows this.

Who enforces what:
- **Meko** checks the conversation owner on `conversation_add_message` and `conversation_get`. Conversations are
  created and written as `AGENT_ID = "orchestrator"` (`countersign/orchestrator.py:31`), because Meko binds them to
  their creator.
- **Our code** enforces everything per agent. Memory and search calls carry the agent's own id, `agent_id(name)`
  = `gb-<agent>` (`countersign/orchestrator.py:34`), but Meko treats it as a label: `memory_search` returns every
  agent's memories. The allow-list above decides, before any call, what each agent may read.

Meko calls also pass `countersign/meko/guard.py` `check()` (line 37): destructive tools are refused unless an admin path
and a known id are given, and `countersign/meko/quota.py` `charge()` (line 71) stops a run before it exceeds its quota cap.
Free quotas never reset, so every checkout and worktree charges one shared ledger file (`countersign/config.py:62`
`quota_path`).

## Agents, memory and the verifier
Each agent's proposal comes from its own clause checks over the PR facts, built once with its learnings and once
without (`DecisionCtx.agent_checks`, `countersign/orchestrator.py:191`; `Agent.act`, `countersign/agents/base.py:83`).
The card shows both (`proposal_before_memory`, `proposal_after_memory`) and the learning ids that made the
difference. The approver applies the precedence rules to the other agents' findings (`countersign/agents/approver.py`).
No agent reads the verifier's result; the verifier (`ctx.verify`) runs after the agents and alone sets the card
outcome. Each allow-listed SQL read is written into the step's Meko message with its query, SHA-256 and row count
(`countersign/agents/base.py:237`, `countersign/orchestrator.py:327`) and cited on the card as `sql_cites`.

## Step records
Each agent step runs in `_run_step` (`countersign/orchestrator.py:305`):
1. the allow-list check for each resource the agent reads;
2. the agent's proposal (template or LLM);
3. `conversation_add_message` to the PR's Meko conversation (line 275), keeping the returned `message_id`;
4. `track_token_usage` when the LLM used tokens (line 288);
5. a checkpoint (so a killed run resumes at the next step) and an audit `step` record.

`GB_CRASH_AFTER` makes the process exit with code 137 after a named step; the demo uses it on PR-0031 and then
resumes from the checkpoint (the resume reads back the conversation with `conversation_list`/`conversation_get`).

## Tamper-evident log
`countersign/audit.py` appends records of kinds `genesis, step, card, learning, revoke, supersede, resume, denial,
head-anchor` to `out/audit/chain.jsonl`. Each record holds the SHA-256 of the previous record and its own hash over
canonical JSON; the card record holds the card's `card_sha256`. The head hash is written to `out/audit/HEAD` and
anchored as a Meko artifact (`gb-audit-head`, `countersign/audit.py:101`).

`tools/verify_chain.py` re-reads the log offline: `check_chain` recomputes every hash and link, `check_cards` recomputes
the hash of every card file in `out/cards/` and matches it to its chain record. Any edited byte breaks it.

This is a tamper-evident log, not a tamper-proof one: someone who can rewrite the whole file and HEAD can rebuild a
consistent chain. The Meko head anchor is the outside copy that makes that visible.

## Modes
| Variable | Values | What happens |
|---|---|---|
| `MEKO_MODE` | `fake` | in-process fake Meko (`countersign/meko/fake.py`); no network, no quota |
| | `replay` | serves recorded Meko responses from `fixtures/meko/demo.jsonl` (transport `Replay`); no key |
| | `record` | live Meko, appending each response to the fixture (transport `Record`) |
| | `live` | live Meko over MCP (transport `Live`), counted against quota caps |
| `GB_LLM` | `off` / `replay` / `claude` / `record` | template proposals / recorded responses / live Claude via the anthropic SDK / live and recorded |

The default `MEKO_MODE` is `replay` only when `fixtures/meko/demo.jsonl` exists, else `fake`. In this commit
`fixtures/meko/` holds the 2026-12-07 live recording of the 43 decisions, so the default is `replay`: 309 audit
records, head `4fe8b6364e09...`, approver and verifier agree on 40/43 cards.

## Storage
`countersign/db.py` uses SQLite (`out/ledger.db`) by default and PostgreSQL (YugabyteDB YSQL works) through pg8000 when
`GB_DB_URL` starts with `postgresql://`.
