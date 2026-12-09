# Novelty snapshot: revoke-with-blast-radius among public `contextcon meko` repos

- Query: `contextcon meko`, GitHub repository search (API `GET /search/repositories?q=contextcon+meko`,
  web https://github.com/search?q=contextcon+meko&type=repositories)
- Taken: 2026-12-07T17:56Z. Count: **54** repos (an earlier read on 2026-12-06 saw 53; the field grows). Countersign
  itself is private and not in the list.
- Every repo is pinned to the HEAD commit SHA of its default branch; the exact tarball at that SHA was text-searched,
  never run. Per-repo rows (URL, SHA, files scanned, signal counts, matching files): `repos.csv`, `repos.json`.
- Tool: `python3 tools/novelty_scan.py <tmpdir>` (read-only gh API, zero Meko quota). Re-run to refresh.

## Method
1. Signal A (revoke words): revoke / revocation / retract / unlearn. 20 of 54 repos hit.
2. Signal B (reopen words): reopen / blast radius / re-verdict / re-decide / affected decisions. 12 of 54 repos hit.
3. Every repo with A >= 3 files or A and B in one file, plus the named rivals (rearview, oncefix), was read by hand.

## Findings (hand-read)
| Repo @ SHA | What it does with a learned memory | Reopens past decisions that used it? |
|---|---|---|
| Nainil1412/recallops-contextcon @ 1b92ddb5 | reviewer can revoke a learning; later tickets reject it | No: forward only (T-1013 rejected after revoke) |
| alessandrorodriguez881/payee-sentinel @ af2524d6 | revoked pattern ids are skipped by agents | No: forward only |
| ccfdfvapour/mnemograph-contextcon @ b5496ccf | remote retraction / offline forgetting of memories | No: storage sync, no decision re-check |
| shark0120/relay-desk-contextcon @ 418d524e | a fix can be revoked or superseded (`invalidate`) | No: removes the active fix only |
| faazkhn/rearview @ 47a9234f | a NEW learning triggers a 30-day retro sweep; re-verdict linked to original decision and memory version | Re-checks on **add**, not on revoke |
| Nocha12/oncefix @ e205be3e | decision-trace audit | No revoke or reopen words found |
| other 14 revoke hits | OAuth tokens, URL.revokeObjectURL, Kafka "member revoked", account revocation | Not about learned memory |
| reopen hits elsewhere | file/store reopen, building "reopened" route, API docs | Not about decisions |

## What this supports
- Revoking a learned memory is **not** new by itself: 4 of 54 repos do it.
- Re-deciding past cases from memory is **not** new by itself: rearview re-checks history when a learning is added.
- In this snapshot we found **no** repo where revoking a learning finds the past decisions that cited it (blast radius)
  and reopens exactly those. That is the narrow claim Countersign makes.
- Limits: keyword scan + hand reading of hits, at one moment; a repo could do this under other words, and new repos
  appear daily.
