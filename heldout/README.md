# Held-out synthetic set (frozen)

20 new purchase requests, PR-1001 to PR-1020, dated November 2026 (over 30 days after the 40 shipped requests, so no 6.2 or 6.3 window reaches them).
Labels were written by hand from `data/policy/procurement-policy.md` and committed before any engine run; `expected.json` carries the policy file's sha256 and the sha256 of both CSVs.

- 2 requests test whether learning L-01 generalises (PR-1001 then PR-1002: different requester and vendor, same cost centre and category, 8 days apart, Rs 2,30,000).
- 6 decoys must NOT trigger L-01: other cost centre (PR-1003/1004), outside 14 days (PR-1005/1006), under Rs 2 lakh (PR-1007/1008).
- 12 single-rule cases: 4.1, 4.3, 5.2, 5.5, 3.3, 7.1, 7.3, 7.6, 8.3, 3.5, 10.2, 11.2.

Synthetic, fictional data. Run: `python3 tools/heldout_run.py` (fake Meko, rules-only LLM; zero Meko quota). Results go to `results/heldout/`.
