# How Countersign uses Meko by YugabyteDB

Every row points at the line that makes the call. `tools/meko_use_check.py --strict` (run in CI) checks that each
file:line holds the call named after it, within 2 lines, and that each trace ID is in the live record
`fixtures/meko/ids.json`; `--fix` regenerates the line numbers from the code. `tools/trace_check.py` read every recorded ID back
from live Meko on 2026-12-07: 85/86 (40/40 decision conversations, 43/43 card artifacts, 2/2 memories); the one miss
is the setup conversation, which Meko owns under agent `None` and will not return (LIMITS.md).

| Meko part | What we use it for | file:line | Trace ID |
|---|---|---|---|
| Conversations | one conversation per PR decision; each agent step is a message, so the decision can be read back step by step and a killed run can resume | `countersign/orchestrator.py:363` (conversation_create), `countersign/orchestrator.py:318` (conversation_add_message, one per step), `countersign/orchestrator.py:533` (conversation_list, for resume) | `0b0533c47fc7664cf16823b96beb6444` |
| Memory | a human override is stored as a memory, promoted once approved; before it proposes, `policy` runs its own Meko `memory_search` as agent `gb-policy` (its conversation, its policy datapack) and the returned memory id goes on the policy step record and the card citation ("found by policy's own Meko memory_search"); recorded once live for PR-0019 in conversation `61466400997915d2146dc5d77390bc6f` (fixtures/meko/policy-search.jsonl); the orchestrator's search still feeds the KB hits | `countersign/learn.py:227` (memory_add), `countersign/learn.py:234` (memory_promote), `countersign/agents/policy.py:47` (memory_search as `gb-policy`), `countersign/orchestrator.py:326` (step record), `countersign/orchestrator.py:415` (card citation), `countersign/orchestrator.py:35` (the `mem:` search tool) | `b9df59e0-408f-4b46-ba28-4b27986b6c13` |
| Learnings | revoking a learning updates its memory to revoked; self-learning shortfalls and the query log are read once per run into `out/traces/selflearning.json`, for the trace, not used to decide | `countersign/learn.py:358` (memory_update on revoke), `countersign/learn.py:491` (selflearning_shortfalls, selflearning_query_log) | `e68772ff-7934-4179-84a8-167f17a49153` |
| Knowledge base | each approved learning is also uploaded as a small KB document in the gb-policy datapack and searched from there | `countersign/meko/kb.py:37` (knowledgebase_upload_document), `countersign/meko/kb.py:51` (knowledgebase_document_status poll), `countersign/meko/kb.py:73` (knowledgebase_search) | `f6a9fcb3-816f-4b52-8a70-bf19c81b26fd/7a22eabe-af40-47c5-8389-fd042bc0c4f2/c9afc72688fe21bfa7a635a0554b212541692a12b171df4b8055bdade32c5d03/learning-L-01.md` |
| Artifacts | every Decision Card is stored as an artifact; the audit log head hash is anchored as artifact `gb-audit-head` | `countersign/orchestrator.py:453` (artifact_put of the card), `countersign/audit.py:101` (artifact_put of `gb-audit-head`) | `PR-0001.json@sha256:c1d91e59e5d0210dafd6462b2791166def27fd8323a1c34fc46eae96b749056a` |
| Decision traces | each PR conversation is read back with its messages and exported to `out/traces/`; token use per step is tracked when an LLM runs | `countersign/traces.py:63` (conversation_get with messages, for the export), `countersign/orchestrator.py:343` (track_token_usage) | `0cf5fe8d066a233d8a34d2a8edbf607b` |
| Postgres-in-context via AMP | the ledger runs on PostgreSQL wire protocol, and the live record ran it on a Meko AMP YugabyteDB compute: setup finds the compute with the AMP tools, then the ledger connects over libpq (`sslmode=require` with a pinned server certificate, see LIMITS.md). Each allow-listed SQL read an agent makes is also written into its step's Meko message (query text, SHA-256, row count, rows inline up to a size limit, else a digest) and cited on the card as `sql_cites`. Live for one decision only: `results/live-pr-0019` is a separate live record of PR-0019 (2026-12-07, 5 turns, 2 searches) whose 5 step messages in conversation `61466400997915d2146dc5d77390bc6f` carry the SQL text too (base64, `GB_SQL_TEXT=b64`), read back from live Meko and checked by `tools/live_pr0019_check.py`; the 43-decision replay in `fixtures/meko/` predates this and is replay only | `countersign/agents/base.py:238` (sql_read), `countersign/agents/base.py:270` (sql_reads, appended in fetch_resource), `countersign/orchestrator.py:328` (sql_reads in the step message metadata), `countersign/orchestrator.py:337` (sql_cites), `countersign/live.py:91` (amp_core_budget), `countersign/live.py:93` (amp_cluster_list), `countersign/live.py:97` (amp_branch_list), `countersign/live.py:99` (amp_compute_list), `countersign/db.py:47` (postgresql, the PostgreSQL / YSQL connection), `countersign/meko/guard.py:35` (amp_core_budget and the AMP list tools, allowed as reads) | `93406d50-8fa1-43bd-971e-68972e4a4f1e` |

## Where Meko shows in the demo video
Video (3:01), uploaded unlisted on release. It has no per-criterion chapters; Meko shows by time as below, each part named on screen (the "Seven parts of Meko" panel at 0:21 and 1:06) and in the spoken line:

| part | time | shot | Meko part | spoken |
|---|---|---|---|---|
| 1 | 1:09-1:13 | Trace and record, Conversation + Message 1-5 | 1 conversations + messages | Each purchase is a conversation; each agent step, a message. |
| 2 | 0:21-0:26 | Seven parts of Meko, Memory highlighted | 2 memory | Countersign stores each override in Meko, its context engine. |
| 3 | 0:17-0:29 | What was retrieved (context_search, Learning L-01) | 3 learnings | That became learning one: split orders are judged together. ... Weeks later, a search retrieved the rule. |
| 4 | 1:25-1:29 | Meko knowledge base, gb-policy policy store (knowledgebase_search) | 4 knowledge base | A knowledge base search also returns Rohan's rule. |
| 5 | 1:13-1:15 | Trace and record, Artifact highlighted | 5 artifacts | Each card is an artifact. |
| 6 | 0:57-1:00 | Verify yourself, report "Built only from the stored Meko conversation traces" | 6 decision traces (rebuilt from messages) | Lines come only from stored traces. |
| 7 | 1:29-1:39 | PR-0019 Postgres facts the agent read (sql_cites to the Meko conversation and message) | 7 Postgres / SQL in context | Facts come from Postgres. Each query shows its fingerprint and rows returned. Every citation points back to its Meko message. |
| plus: | 1:15-1:25 | Trace and record, Datapacks highlighted; then probe-access | plus: datapacks (separate context stores) | Three datapacks hold budget, policy and vendor risk. Watch one AI reach into another team's spending. The allow list refuses, recording the attempt. |

The video never claims a Meko traces API (traces are rebuilt from conversation messages), and at 1:19-1:25 it shows the read refusal as Countersign's own allow-list check (`countersign probe-access`), not as a Meko feature.

## Datapacks and who may read them
Each agent step writes to one datapack (`STEP_DATAPACK`, `countersign/orchestrator.py:39`). Reads are gated by the
allow-list in `countersign/agents/allow.py`, not by Meko.

| Datapack | Written by step | Who may read it (allow-list) |
|---|---|---|
| `gb-policy` | intake, policy, approver | `policy` only (`dp:gb-policy`); also holds the learnings KB documents (`kb:learnings`, read by `policy`) |
| `gb-budget` | budget | `budget` only, and only the slice for the PR's own cost centre (`dp:gb-budget:<cc>`) |
| `gb-vendor-risk` | vendor_risk | `vendor_risk` only (`dp:gb-vendor-risk`) |

`intake` reads only its own PR's SQL rows; `approver` reads only the other agents' findings. Memory (`mem:learnings`)
is readable by `policy` and `vendor_risk`.

Datapack ids come from `fixtures/meko/ids.json` (`datapack_id()`, `countersign/orchestrator.py:250`), else from
`DATAPACK_IDS`. Each pack has its own id; there is no fallback to the `gb-policy` id. A pack with no id stops the
run with `KeyError ... Fix: run make setup-live` (fake mode uses a stand-in `fake-<name>` id). Tested in
`tests/test_wp9a.py` (`test_datapacks_are_separate_and_missing_id_fails`).

## Quota budget
`countersign/meko/quota.py` `charge()` counts each live Meko call against a per-phase cap and stops the run before the
cap (a margin of 50 is kept). Fake and replay calls are not counted. Record and live runs refuse to start unless
the ledger is the shared one (`GB_QUOTA_FILE`, else `$GB_HOME/quota/ledger.jsonl`, else the same keys in
`~/.config/countersign/env`; `quota_path()`, `countersign/config.py:65`), so every worktree counts against one total. Caps from `countersign/config.py`:

| Phase | Turns | Searches | Memory ops | Datapacks |
|---|---|---|---|---|
| dev | 30 | 40 | 200 | 0 |
| test | 60 | 40 | 200 | 0 |
| record | 500 | 240 | 600 | 1 |
| bench | 272 | 170 | 300 | 0 |
| demo | 10 | 30 | 150 | 0 |
| reserve | 0 | 0 | 400 | 1 |
| polsearch | 0 | 60 | 0 | 0 |
| **lifetime** | 1000 | 1000 | 10000 | 10 |

## Meko gaps we cover in our own code
- **No traces API.** There is no endpoint that returns a decision trace, so `countersign/traces.py` builds one from
  `conversation_get(include_messages=True)` and the step metadata, and writes it to `out/traces/`.
- **Promoted memories missing from context search (#548).** Approved learnings are also uploaded as small knowledge
  base documents (`countersign/meko/kb.py`) and searched with `knowledgebase_search`, so a learning stays findable.
- **Read-after-write lag.** `conversation_get` can return fewer messages than were just written.
  `countersign/meko/lag.py` `wait_messages` polls up to 8 times, 10 s apart, then raises `LagTimeout`;
  `export_trace` retries 3 times.
- **agent_id is bound to the conversation creator.** The conversation is created and written by
  `agent_id="orchestrator"` (conversation_add_message and conversation_get check the owner). Every other call carries
  the acting agent's own id (`gb-intake`, `gb-policy`, `gb-budget`, `gb-vendor-risk`, `gb-approver`;
  `agent_id()`, `countersign/orchestrator.py:34`), and each step message's metadata names it. A learning is written
  with the approver's id.

## Who enforces what
- **Meko enforces:** conversation ownership (only the creating agent id may add messages or read the conversation),
  API-key scope, and its own quotas.
- **Our code enforces:** which agent may read which datapack, memory or SQL query (`countersign/agents/allow.py`), the
  read-only tool list (`countersign/meko/guard.py`), and the per-phase quota caps (`countersign/meko/quota.py`). Meko's
  `agent_id` on memories and searches is a label: `memory_search` returns every agent's memories, so the
  per-agent read rule is ours, not Meko's.

## Agents and memory
In fake mode each agent proposes from its own clause checks on the request facts plus the learnings it was given
(`DecisionCtx.agent_checks`, `countersign/orchestrator.py:192`), never from the verifier's findings; the approver
applies the precedence rules to the other agents' findings only. Each card row in `agent_proposals` shows
`proposal_before_memory` (same checks with no learnings), `proposal_after_memory`, the cited `learning_ids` and the
author `agent_id`. With an LLM on, before-memory needs `GB_COUNTERFACTUAL=1` (one extra model call per agent, no
extra Meko turn); otherwise it is null. Tested in `tests/test_wp9a.py`.

## Replay for judges without a key
`MEKO_MODE=replay` runs the whole pipeline from the recorded Meko responses in `fixtures/meko/` with no key and no
network. Parts marked "needs a re-record" were added after the last live record; their code runs in fake mode. The one
exception is the PR-0019 SQL-in-context trace in `results/live-pr-0019/`: live-recorded on its own, never mixed into
`fixtures/meko/`, so replay of the 43 decisions stays byte-equal. The replay
golden test (`tests/test_replay_golden.py`) checks that replay gives the recorded card hashes, and it passes.
