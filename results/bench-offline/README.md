# Offline regression bench: wiring/regression evidence only

**Mode:** MEKO_MODE=fake, GB_LLM=off (deterministic in-process Meko stand-in, rules-only agents). **Not live Meko efficacy.**
**Set:** the 40 shipped synthetic PRs (data/). **Arms:** A = memory on, B = memory off. **Seeds:** 1..10 (PR order shuffled per seed). Zero Meko quota.

Command (run 2026-12-07, 48 s, exit 0):

    MEKO_MODE=fake GB_LLM=off GB_OUT=<tmp>/out GB_DB_URL=sqlite:///<tmp>/ledger.db python -m countersign bench --runs 10 --seed 1

Copied: `summary.json` and `raw/{A,B}-{seed}.json` (per-PR rows).

| metric (mean over 10 seeds, min-max) | A memory on | B memory off |
|---|---|---|
| outcome accuracy | 0.9975 (0.975-1.0) | 0.90 (every seed) |
| deciding-clause accuracy | 0.9925 (0.95-1.0) | 0.90 |
| correct learning citations per run | 4.0 | 0 |
| spurious learning citations per run | 0.3 (0-2) | 0 |

What this shows: the memory path is wired end to end and the 4 learnings change the 4 PRs they were planted for, on every PR order.
What it does not show: how well real Meko recall or a real LLM performs. The PRs and expected outcomes were written by the same team that wrote the rules.

**Honest miss (seed 8, arm A):** with that PR order, L-01 was cited where it does not apply on PR-0031 (outcome right, clauses wrong) and on PR-0039 (outcome wrong: escalate instead of approve). Memory can over-apply depending on order; see LIMITS.md.
