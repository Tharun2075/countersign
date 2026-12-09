# Walkthrough: why purchase request PR-0023 was rejected

This page is for a reader who does not write code. It explains one decision
using only what is printed on its decision card, `out/cards/PR-0023.md`,
which `make demo` writes. All people, vendors and amounts are fictional.

## 1. The request

An employee (E-05) asked to buy logistics services for **Rs 74,000**,
charged to cost centre **CC-01**, from vendor **V-007**. Their manager
(E-01) had already approved it. Three quotes were attached; the newest
was 10 days old.

## 2. The answer, in one line

The top of the card says:

> Verdict: REJECT for PR-0023. Clause: 7.3.
> Decides next: no one (final; a human may still override)

So the request was turned down because of rule **7.3** of the purchasing
policy, and no one is waiting to make a further call. A person with
authority can still overrule it later; that override would be recorded too.

## 3. What rule 7.3 says, and what matched

Rule 7.3 says no purchase may go to a blacklisted vendor. The card's
evidence line is:

> 7.3 fail (vendor_risk, policy.md#L125): sql:vendor V-007 blacklisted

Read it left to right: rule 7.3 **failed**; the check was done by the
vendor-risk step; the rule text is at line 125 of the policy file; the
fact came from the vendor table, which lists V-007 as blacklisted. In the
fictional data, V-007 was blacklisted on 2026-03-12 for falsified delivery
receipts.

## 4. Everything else that was checked

The card lists 25 checks. Only 7.3 failed. The rest either passed (for
example: the manager approval is present, the amount sits in the
manager's band, the budget has Rs 1,900,000 left, no split orders or
duplicate invoices were found) or did not apply (marked "n/a", for
example: this was not an emergency request). One line looks odd: rule
7.1 shows "pass" with the note "vendor status blacklisted". Rule 7.1 only
catches vendors still being set up, so it passes here; rule 7.3 is the
one that catches the blacklist. See LIMITS.md.

## 5. Who looked at it, and in what order

Five steps ran on 2026-09-17, from 09:00:01 to 09:00:10 (UTC):

| Step | What it read | What it proposed |
|---|---|---|
| intake | the request, its lines, the employee, the cost centre | approve |
| policy | amount bands, split and duplicate checks | approve |
| budget | money left in the budget | approve |
| vendor risk | vendor status, recent events, conflicts | **reject** (7.3) |
| approver | all findings above | **reject** (7.3) |

Each step only *proposes*. A fixed set of written rules (the "verifier")
then makes the decision. Here the verifier decided **reject under 7.3**,
and the card says it agrees with the approver step. If they had disagreed,
the verifier's answer would still be the one on the card.

## 6. Past lessons and access

- **Memory used:** "No learning was cited." No earlier lesson changed this
  decision. (For a case where one did, see PR-0019 in the README.)
- **Denied access:** none. No step tried to read data it is not allowed to see.

## 7. How you can check the card was not changed

The last lines of the card give its fingerprint:

> card_sha256 c14a5286… at chain seq 161 (tamper-evident log)

Every card's fingerprint is written, in order, into a log where each entry
also locks in the one before it. Run:

```
make verify
```

It recomputes every fingerprint and the whole chain. It prints `OK` only
if no card and no log entry has been edited since it was written. Change a
single character in `out/cards/PR-0023.md` and run it again: it fails.

## 8. Mode

This run used the offline fake mode (`MEKO_MODE=fake GB_LLM=off`): no
network, no AI model, no keys. The conversation IDs on the card start with
`fake-` for that reason.
