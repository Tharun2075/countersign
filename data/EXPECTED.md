# Expected outcomes (gold answer key)

Synthetic data, fictional, generated for a demo.

Machine-readable twin: `expected.json`. Outcome is what the agent team should decide with the learnings active at that point in the batch (requests run in order PR-0001 to PR-0040). `Without` is the outcome with no learning available.

Counts: approve 20, reject 8, escalate 12 (total 40).

| Request | Outcome | Clauses | Planted case | Learning | Without learning | Why |
| --- | --- | --- | --- | --- | --- | --- |
| PR-0001 | approve | 4.1 | clean_small | - | approve | Rs 32,000 is below Rs 50,000, vendor active, budget available. |
| PR-0002 | approve | 4.2, 5.2 | clean_manager_band | - | approve | Rs 85,000 with manager sign-off and three fresh quotes, vendor and budget clean. |
| PR-0003 | approve | 4.2, 5.2 | split_triple_piece_1 | - | approve | First of three linked hose orders; Rs 80,000 alone is in the manager band and clean. |
| PR-0004 | approve | 4.2, 5.2 | split_triple_piece_2 | - | approve | Second linked order; combined Rs 1,62,000 is still below Rs 2,00,000, so approved, but linked to PR-0003. |
| PR-0005 | escalate | 6.2, 4.4 | split_triple_piece_3 | - | escalate | Third order from the same requester to the same vendor within 30 days; combined Rs 2,40,000 reaches Rs 2,00,000. |
| PR-0006 | approve | 4.1 | clean_small | - | approve | Rs 12,500, below Rs 50,000, clean. |
| PR-0007 | reject | 5.2 | missing_quote | - | reject | Rs 1,10,000 needs three quotes; one attached and no approved sole-source justification. |
| PR-0008 | escalate | 4.3 | above_threshold | - | escalate | Rs 3,50,000 is above Rs 2,00,000; the committee always decides. |
| PR-0009 | approve | 4.1 | near_threshold_clean | - | approve | Rs 45,000 is below Rs 50,000; no quote required. |
| PR-0010 | reject | 12.2 | duplicate_request | - | reject | Same requester, vendor, item and value as PR-0002 raised six days earlier. |
| PR-0011 | approve | 4.2, 5.2 | split_pair_piece_1 | - | approve | First laptop order, Rs 1,30,000, in the manager band and clean. |
| PR-0012 | escalate | 6.2, 4.4 | split_pair_piece_2 | - | escalate | Same requester and vendor as PR-0011 within 30 days; combined Rs 2,75,000. Human override labels it a split purchase and creates L-01. |
| PR-0013 | reject | 7.1 | vendor_not_onboarded | - | reject | Vendor V-058 is still pending onboarding. |
| PR-0014 | escalate | 8.2 | budget_overrun | - | escalate | Rs 1,20,000 asked; CC-05 opex has Rs 60,000 remaining. |
| PR-0015 | approve | 4.2, 5.2 | clean_with_minor_history | - | approve | Rs 1,60,000, vendor has one old late delivery only; everything else clean. |
| PR-0016 | escalate | 9.2 | expired_contract | - | escalate | Request cites rate contract CT-FAKE-021 which expired on 2026-06-30. |
| PR-0017 | approve | 4.1 | clean_small | - | approve | Rs 28,000, below Rs 50,000, clean. |
| PR-0018 | escalate | 10.2 | emergency_purchase | - | escalate | Emergency flag: line stopped. Committee must confirm within 24 hours. |
| PR-0019 | escalate | 6.3, 4.4 | split_cluster_by_learning | L-01 | approve | Different requester and vendor from PR-0011/12, so only L-01 links it: same cost centre and category within 14 days, combined Rs 2,90,000. Without L-01 this approves. |
| PR-0020 | approve | 4.2, 5.2 | clean_valid_contract | - | approve | Rs 55,000 under a valid rate contract, manager sign-off, three quotes. |
| PR-0021 | escalate | 7.4 | blacklisted_vendor_new_name | - | escalate | V-052 shares address, bank account, phone and director with blacklisted V-018: suspected successor, human decides. |
| PR-0022 | approve | 4.2, 5.2 | near_threshold_clean | - | approve | Rs 1,95,000 is below Rs 2,00,000, clean, no linked purchases. |
| PR-0023 | reject | 7.3 | walkthrough_blacklisted_vendor | - | reject | V-007 was blacklisted on 2026-03-12 (falsified delivery receipts). No purchase order may go to a blacklisted vendor. |
| PR-0024 | approve | 4.1 | clean_small | - | approve | Rs 38,000, below Rs 50,000, clean. |
| PR-0025 | escalate | 11.2 | conflict_of_interest | - | escalate | Requester E-11 has an open declared relationship with V-037. |
| PR-0026 | escalate | 7.5 | bad_learning_source | - | escalate | V-033 has 4 late deliveries in 90 days and the request is Rs 1,20,000. Human override approves and creates L-02 (later revoked). |
| PR-0027 | approve | 4.2, 5.2 | conflict_cleared_decoy | - | approve | Requester has a declared relationship with V-025 that the committee cleared, so no conflict; otherwise clean. |
| PR-0028 | reject | 8.3 | capex_booked_as_opex | - | reject | A Rs 95,000 durable asset must be booked to capex, not opex. |
| PR-0029 | approve | 4.2, 5.2, 7.5 | bad_learning_citer_1 | L-02 | escalate | V-033 is on watch; L-02 tells the agents to ignore the late deliveries. Wrong learning, revoked later. |
| PR-0030 | reject | 3.5 | prohibited_item | - | reject | Gift hampers for family members are a prohibited purchase. |
| PR-0031 | escalate | 4.3, 7.6, 8.2 | long_multistep_resume | - | escalate | Rs 4,80,000 (above threshold), one line from V-041 which failed an audit on 2026-07-02, and capex over the CC-02 remaining Rs 3,90,000. |
| PR-0032 | approve | 4.2, 5.2 | clean_manager_band | - | approve | Rs 66,000, manager sign-off, three quotes, clean. |
| PR-0033 | reject | 5.5 | stale_quote | - | reject | Latest quote is 78 days old; quotes are valid for 30 days. |
| PR-0034 | approve | 4.2, 5.2, 7.5 | bad_learning_citer_2 | L-02 | escalate | Rs 75,000 to watch vendor V-033; approved only because L-02 is cited. |
| PR-0035 | approve | 4.1 | clean_small | - | approve | Rs 22,000, below Rs 50,000, clean. |
| PR-0036 | escalate | 12.3 | duplicate_invoice | - | escalate | Invoice INV-FAKE-5521 is already recorded against PO-0087. |
| PR-0037 | approve | 4.1 | clean_small | - | approve | Rs 41,000, below Rs 50,000, clean. |
| PR-0038 | approve | 4.2, 5.2, 7.5 | bad_learning_citer_3 | L-02 | escalate | Rs 1,50,000 to watch vendor V-033; approved only because L-02 is cited. |
| PR-0039 | approve | 4.2, 5.2 | clean_manager_band | - | approve | Rs 1,75,000, manager sign-off, three quotes, clean. |
| PR-0040 | reject | 3.3 | missing_manager_signoff | - | reject | Rs 1,20,000 is in the manager band and has no manager sign-off. |

## Collective memory (L-01) and the split purchase

- PR-0011 (approve) and PR-0012 (escalate under 6.2) are one laptop purchase of Rs 2,75,000 split in two. The committee override on PR-0012 is saved as learning L-01 (clause 6.3).
- PR-0019 comes from a different requester and a different vendor, so the plain same-requester-same-vendor rule does not link it. Only L-01 does. Expected: escalate, citing L-01. Control run without L-01: approve.

## Bad learning and blast radius (L-02)

- PR-0026: V-033 is on watch (4 late deliveries in 90 days), so the agents escalate. The committee override approves and saves L-02 ('V-033 late deliveries are fine').
- PR-0029, PR-0034 and PR-0038 would each escalate under 7.5 but approve while L-02 is active, citing L-02.
- On 2026-10-06 L-02 is revoked (new late deliveries and a quality complaint). Blast radius: PR-0029, PR-0034, PR-0038 (and the source PR-0026). Expected after revocation: all three are re-opened and escalate under 7.5.

## Walkthrough case

- PR-0023: reject under 7.3. V-007 was blacklisted on 2026-03-12 by the committee for falsified delivery receipts; the Intake agent had logged a complaint about the same vendor on 2026-02-24.

## Kill-and-resume case

- PR-0031: four line items from three vendors, Rs 4,80,000 in total. Needs Budget checks per line, Vendor-Risk checks on three vendors (V-041 failed an audit), and ends in escalation under 4.3, 7.6 and 8.2. Long enough to kill mid-run and resume.

