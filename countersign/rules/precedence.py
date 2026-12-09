"""Precedence: turn clause findings into one outcome (policy 3.6, 3.8, 3.9).

Synthetic data, fictional, generated for a demo.
  any red flag            -> escalate to the Procurement Committee (3.9: a hard stop with a flag still escalates)
  hard stops, no flag     -> reject
  nothing failed          -> approve, citing the approval band (4.1/4.2), the quote rule (5.2) and any learning applied
"""
ESCALATE_TO = "procurement_committee"
APPROVE_BASIS = ("4.1", "4.2", "5.2")


def _key(c):
    return tuple(int(x) for x in c.split("."))


def decide(findings):
    flags = {f.clause for f in findings if f.result == "flag"}
    fails = {f.clause for f in findings if f.result == "fail"}
    if flags:
        return "escalate", ESCALATE_TO, sorted(flags | fails, key=_key)
    if fails:
        return "reject", None, sorted(fails, key=_key)
    basis = {f.clause for f in findings if f.result == "pass"
             and (f.clause in APPROVE_BASIS or getattr(f, "learning", None))}
    return "approve", None, sorted(basis, key=_key)
