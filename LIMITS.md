# Limits

Countersign is a prototype on synthetic data. Every person, vendor, cost centre and amount is fictional. It is not
a compliance product and makes no compliance claim; the log is tamper-evident, not tamper-proof.

## What decides
- LLM agents **propose**: Claude Haiku for `intake`, `budget`, `vendor_risk`; Claude Sonnet for `policy`, `approver`
  (`countersign/llm.py`). They can be wrong; their proposals are kept on the card next to the verifier's result.
- The deterministic rules engine (`countersign/rules/`) is the **verifier**. The card outcome is always the verifier's.
  It is only as good as the clauses written in `countersign/rules/clauses.py`; a case no clause covers is approved
  on the approve-basis clauses.
- **A human decides above the threshold.** An ESCALATE card names the human role that decides next; a REJECT card
  still says a human may override. Countersign records human overrides; it does not replace them.

## State of this commit
- **Recorded once, live, on 2026-12-07.** `fixtures/meko/demo.jsonl` (Meko) and `llm-demo.jsonl` (Claude) hold one
  live run of the 43 decisions; the record phase used 442 Meko turns and 172 searches of the free quota (quota
  ledger). `MEKO_MODE=replay GB_LLM=replay make demo` serves those bytes back with no key and no network: 43 cards,
  309 audit records, head `4fe8b6364e09...` on every run, and `tests/test_replay_golden.py` checks the card hashes.
- **Only one SQL-in-context trace is live.** `results/live-pr-0019/` holds one live record of PR-0019 alone
  (2026-12-07, 5 turns, 2 searches; receipts `quota-pre.json`, `quota-post.json`). Its 5 step messages carry each SQL
  read's text (base64), hash and row count, were read back from live Meko afterwards (`readback.json`), and the card's
  `sql_cites` point at them; `tools/live_pr0019_check.py results/live-pr-0019` checks this. Everything else, the 43
  decisions included, is replay of `fixtures/meko/`, whose step messages hold the SQL hash but not the text. The
  decision conversation `61466400997915d2146dc5d77390bc6f` is fixed per PR, so it also holds the step messages of
  earlier record runs of PR-0019 (60 in all); the check uses only this run's 5 message IDs.
- **The replay head is not the record-run head.** The record run printed head `153ab3803d76...`. The recorder writes
  each Meko result masked and JSON-normalised (`countersign/meko/transport.py:160`), while the record run itself used
  the raw live result, so some hashed payloads differ. All 43 card lines match the record run word for word; the
  replay head is the stable one and the one quoted here.
- **The replay head changed once after the recording.** Replay printed `7c966228a38c...` until commit 160089b
  renamed the audit actor and genesis to `countersign` (`countersign/recorded.py`). The genesis feeds every chain
  hash, so the same recorded bytes now give head `4fe8b6364e09...`, the same on every run. The card hashes did not
  change; `tests/test_replay_golden.py` passes.
- **In the recording, the approver agrees with the verifier on 40/43 cards.** PR-0006 and PR-0011: the approver
  proposed nothing, the verifier approves; PR-0010: the approver escalated, the verifier rejects under 12.2. The card
  outcome is the verifier's, so no card is wrong. We report these rather than tune the prompt to hide them. Named SQL
  rows are still clipped to 200 characters in the card snippet (`countersign/agents/base.py:269`); the full rows go into
  the Meko step message.
- **Revocation and access in the recording.** Revoking L-02 reopens PR-0029, PR-0034 and PR-0038 (`*.r1` cards,
  ESCALATE under 7.5). On PR-0019 the access probe makes the intake agent ask for another cost centre's `gb-budget` data; it is denied and logged as
  a `denial` record (clause 3.7).
- **Meko's self-learning (`selflearning_*`) is read for the trace, not used to decide.** Shortfalls and the query
  log are read once per run into `out/traces/selflearning.json`. Learnings come from Countersign's own override
  records and are stored as Meko memories and knowledge-base documents.
- **Meko's own published numbers are never quoted as ours.** Every number in these docs comes from this repo's own
  runs.
- **All data is fictional.** Every PR, person, vendor, cost centre, amount and override is synthetic.
- **Before/after memory in LLM mode costs an extra call.** With `GB_LLM=off` every agent proposal is shown with and
  without its learnings. With an LLM on, the "before memory" proposal is made only when `GB_COUNTERFACTUAL=1`, as a
  second LLM call with the learnings left out; otherwise the card says it was not computed.
- **Audit timestamps in fake and replay mode are not wall-clock time.**** They are the data date 2026-09-01 plus the
  record number, so every replay prints the same head; live and record runs use real time.
- **Trace check covers the PR conversations.** Right after recording, `conversation_get` resolved all 40 PR
  conversation ids (40/40, `fixtures/meko/ids.json` `trace_check`); the setup conversation is not part of that check.
- **Bench is small and synthetic.** METRICS.md is 2 live seeds of the same 8 memory-sensitive PRs: synthetic data,
  2 seeds only, not a significance test. A seed only reorders the independent PRs, and both seeds gave the same
  per-PR results, so they say nothing about variance across other PR sets.
- **Arm B blocks nothing.** Arm B's `context_search` block counted 0 calls on both seeds: the agents never call
  `context_search` themselves; learnings are retrieved by our code. Arm B is arm A with an empty learnings list and the
  same prompts, no policy text in either arm.
- **One spurious citation in arm A.** On PR-0031 the policy agent cited L-01 (split-purchase cluster) because PR-0028
  shares its cost centre and category, though PR-0031 alone is Rs 4,80,000 and PR-0028 is a capex/opex case. The
  outcome (escalate) is still right because the rules verifier decides it, but the clauses are wrong: arm A's one
  clause miss.
- **The approver can propose "none".** When no earlier finding covers its clauses (3.6/3.8/3.9), the approver
  proposes "none" (PR-0006, PR-0011): the agent loop is single-shot and does not re-ask for picks. The card outcome
  is unaffected because the verifier decides it.
- **Memories from other runs.** The live gb-policy memory store keeps memories from earlier runs. A memory becomes a
  learning only when its metadata is complete or its id is in the learnings data file, and only inside its own
  created_at/expires_at business dates (`countersign/learn.py` `REQUIRED_META`); one with partial metadata is skipped.
- **`track_token_usage`** fires only when an LLM is on, so never in the fake demo.
- Some evidence text reads oddly: on PR-0023, clause 7.1 shows `pass` with the text "vendor status blacklisted"
  (7.1 passes because the vendor exists and is not expired; 7.3 is the clause that fails on the blacklist).

## Security limits
- The allow-list in `countersign/agents/allow.py` is the access boundary. Meko checks the owner only on
  `conversation_add_message` and `conversation_get`, and every conversation is created and written by
  `orchestrator`. The per-agent `agent_id` on memory and search calls is a label: `memory_search` returns every
  agent's memories, so Meko itself does not separate agents. Which agent may read which SQL query, datapack, memory
  or knowledge-base entry is enforced only by our code, before the call.
- Anyone who can rewrite both `out/audit/chain.jsonl` and `out/audit/HEAD` can rebuild a consistent chain; the head
  anchored in Meko (`gb-audit-head`) is the outside copy that shows it.
- Single process, single writer. No authentication, no multi-tenant isolation, no user interface beyond the static
  card site.
- The live ledger connects to Meko AMP with `sslmode=require` plus a pinned server certificate. AMP certificates
  come from a private CA that is not published, so the chain cannot be checked; instead the client compares the
  SHA-256 of the server certificate to a pin (`GB_PG_PIN`, or `~/.config/countersign/amp-cert.sha256` written by
  `python3 -m countersign pin-amp-cert`) right after the TLS handshake and before the startup message, so no user name
  or password is sent to a server that is not the pinned one. No pin means no connection. The pin is
  trust-on-first-use: check the printed fingerprint once out of band; when AMP rotates its certificate the
  connection refuses until you pin again. `sslrootcert=<ca.pem>` in `GB_DB_URL` verifies the chain instead;
  `GB_PG_INSECURE=1` turns verification off with a warning and is never the default (`db/seed.py` `_ssl_context`).
- **The judging reserve is spent on the approver-fix re-record.** BUILD-SPEC section f gave the reserve 150 turns
  and 100 searches for a re-record before judging. On 2026-12-07 we let the approver-fix re-record (216 turns,
  82 searches) use the record leftover (40 turns), the whole reserve and the leftover dev (30) and bench (10) turns;
  `countersign/config.py` moves them into the record phase, so the phase caps still add up to 680 turns. A later
  re-record (artifact expiry, Meko change) needs a new decision on the lifetime turns that remain.


## Found by the offline evidence runs (2026-12-07)
- A learning can be over-applied when the order of requests changes: in regression seeds 8 and 10, L-01 is cited on
  PR-0031 (both) and PR-0039 (seed 8), where it should not apply. The verifier's clauses still decide the outcome; the citation is wrong.
- The held-out labels were written by us from the policy text, not by an outside auditor; one of 20 (PR-1012) was
  wrong. Fake-mode runs prove the wiring, not how well live Meko retrieval works.
