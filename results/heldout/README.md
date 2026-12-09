# Held-out set: results

**Synthetic held-out, wiring evidence, not live Meko efficacy.** Mode `MEKO_MODE=fake GB_LLM=off` (zero Meko quota, no model call).
20 held-out requests (PR-1001..PR-1020), 2 arms (A: memory on, B: memory off), seeds 1..10, 20 runs. Produced by
`python3 tools/heldout_run.py`; numbers in `summary.json`, per-request rows in `raw/`.

The labels and the policy hash were committed in `heldout/` **before** this run (see `frozen_commit` in summary.json).
In each run the 40 shipped requests are decided first (arm A applies the two human overrides, so L-01 exists),
then the 20 held-out requests in a seeded random order. Only the 20 held-out rows are scored.

| held-out rows only | Arm A (memory) | Arm B (no memory) |
|---|---|---|
| outcome matches frozen label | 0.95 (19/20 every seed) | 0.90 (18/20 every seed) |
| deciding clauses match | 0.95 | 0.90 |
| L-01 cited correctly (PR-1002) | 1 per run | 0 |
| learning cited where the label has none (6 decoys incl.) | 0 | 0 |

What it shows:
- L-01 carries to an unseen request: PR-1002 (CC-06 IT hardware, two requesters, two vendors) escalates under 6.3 in arm A
  and is approved in arm B, every seed.
- L-01 does not spread: the six near-miss decoys (other cost centre, 17 days apart, under the 2L total) stay approved
  in arm A, every seed.

One frozen label is wrong, and it is left as frozen:
- PR-1012 was labelled `reject` (5.5, stale quote). Both arms escalate it on 5.5 + 8.2: cost centre CC-05's opex budget is
  already exceeded by spend and open orders, and policy 3.9 says a hard stop with a flag still escalates. The engine
  follows the policy; the hand label missed the budget check. Counted as a miss above; with the label corrected,
  arm A is 20/20 and arm B 19/20.
