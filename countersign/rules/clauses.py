"""Clause checks: one pure function per policy clause, each reads a Facts object and returns a Finding.

Synthetic data, fictional, generated for a demo.
Results: pass | fail (hard stop) | flag (red flag, goes to the Procurement Committee) | n/a.
Wording follows policy 6.5: a check reports that a pattern matches, never what a person meant.
"""
from dataclasses import dataclass
from datetime import timedelta

from countersign.rules.facts import Facts, _d, as_rule

SELF_APPROVE = 50_000     # clause 4.1: below this the manager-free path applies
COMMITTEE = 200_000       # clause 4.3: at or above this the Procurement Committee decides
CAPEX_MIN = 25_000        # clause 8.3
QUOTE_VALID_DAYS = 30     # clause 5.5
LATE_COUNT = 3            # clause 7.5
LATE_DAYS = 90
AUDIT_DAYS = 180

# Line numbers in data/policy/procurement-policy.md
POLICY_LINE = {
    "3.3": 51, "3.5": 55, "3.6": 57, "3.8": 61, "3.9": 63,
    "4.1": 71, "4.2": 73, "4.3": 75, "4.4": 77,
    "5.2": 89, "5.5": 95,
    "6.2": 107, "6.3": 109,
    "7.1": 121, "7.3": 125, "7.4": 127, "7.5": 129, "7.6": 131,
    "8.2": 143, "8.3": 145, "9.2": 157, "10.2": 169, "11.2": 181,
    "12.2": 193, "12.3": 195,
}

AGENT_CLAUSES = {
    "intake": ("3.3", "3.5", "5.2", "5.5"),
    "policy": ("4.1", "4.2", "4.3", "4.4", "6.2", "6.3", "9.2", "10.2"),
    "budget": ("8.2", "8.3", "11.2"),
    "vendor_risk": ("7.1", "7.3", "7.4", "7.5", "7.6", "12.2", "12.3"),
    "approver": ("3.6", "3.8", "3.9"),
}
AGENT_OF = {c: a for a, cs in AGENT_CLAUSES.items() for c in cs}


@dataclass
class Finding:
    clause: str
    result: str              # pass | fail | flag | n/a
    evidence: list[str]
    agent: str
    text_ref: str            # "policy.md#L<n>"
    learning: str | None = None   # learn_id of a recorded learning this finding applied (proposed, NAMES-PROPOSAL)


def _f(clause, result, *evidence, learning=None):
    return Finding(clause, result, list(evidence), AGENT_OF[clause], f"policy.md#L{POLICY_LINE[clause]}", learning)


def _amt(f: Facts) -> int:
    return int(f.pr["amount_inr"])


def _rs(n) -> str:
    return f"Rs {int(n):,}"


def _emergency(f: Facts) -> bool:
    return f.pr.get("emergency_flag") == "Y"


def _split(f: Facts):
    """Clause 6.2 window: earlier requests and POs, same requester and vendor, last 30 days."""
    rows = [r for r in f.window_prs if 0 <= (f.as_of - _d(r["ref_date"])).days <= 30]
    return rows, _amt(f) + sum(int(r["amount_inr"]) for r in rows)


def _split_fires(f: Facts) -> bool:
    rows, total = _split(f)
    return bool(rows) and total >= COMMITTEE


# ---- intake -------------------------------------------------------------

def check_3_3(f):
    a = _amt(f)
    if _emergency(f) or not SELF_APPROVE <= a < COMMITTEE:
        return _f("3.3", "n/a", f"amount {_rs(a)}; emergency {f.pr.get('emergency_flag')}")
    if not f.pr.get("manager_approved_by"):
        return _f("3.3", "fail", f"sql:purchase_request {f.pr['pr_id']} amount {_rs(a)} has no manager_approved_by")
    return _f("3.3", "pass", f"manager approval by {f.pr['manager_approved_by']}")


def check_3_5(f):
    if f.pr.get("item_category") == "personal_use":
        return _f("3.5", "fail", f"sql:purchase_request item_category personal_use: {f.pr.get('item_summary')}")
    return _f("3.5", "pass", f"item_category {f.pr.get('item_category')}")


def check_5_2(f):
    a = _amt(f)
    if _emergency(f) or a < SELF_APPROVE:
        return _f("5.2", "n/a", f"amount {_rs(a)}; emergency {f.pr.get('emergency_flag')}")
    n = int(f.pr.get("quotes_attached") or 0)
    if n < 3:
        return _f("5.2", "fail", f"sql:purchase_request quotes_attached {n} (3 needed at {_rs(a)})")
    return _f("5.2", "pass", f"quotes_attached {n}")


def check_5_5(f):
    a = _amt(f)
    if _emergency(f) or a < SELF_APPROVE or int(f.pr.get("quotes_attached") or 0) < 3:
        return _f("5.5", "n/a", "quote age not checked (no 3-quote requirement met or applicable)")
    q = _d(f.pr.get("latest_quote_date"))
    age = (f.as_of - q).days if q else None
    if age is None or age > QUOTE_VALID_DAYS:
        return _f("5.5", "fail", f"sql:purchase_request latest_quote_date {q} is {age} days before submission")
    return _f("5.5", "pass", f"latest quote {age} days old")


# ---- policy -------------------------------------------------------------

def check_4_1(f):
    a = _amt(f)
    if a < SELF_APPROVE:
        return _f("4.1", "pass", f"amount {_rs(a)} below {_rs(SELF_APPROVE)}")
    return _f("4.1", "n/a", f"amount {_rs(a)}")


def check_4_2(f):
    a = _amt(f)
    if SELF_APPROVE <= a < COMMITTEE:
        return _f("4.2", "pass", f"amount {_rs(a)} in the manager band")
    return _f("4.2", "n/a", f"amount {_rs(a)}")


def check_4_3(f):
    a = _amt(f)
    if a >= COMMITTEE:
        return _f("4.3", "flag", f"sql:purchase_request amount {_rs(a)} at or above {_rs(COMMITTEE)}")
    return _f("4.3", "pass", f"amount {_rs(a)} below {_rs(COMMITTEE)}")


def _cluster(f: Facts):
    lr = f.learning("cluster_rule")
    if lr is None:
        return None, [], 0
    r = as_rule(lr)
    days = int(r.params.get("window_days", 14))
    rows = [p for p in f.cluster_prs if 0 <= (f.as_of - _d(p["submitted_at"])).days <= days]
    return r, rows, _amt(f) + sum(int(p["amount_inr"]) for p in rows)


def _cluster_fires(f: Facts) -> bool:
    r, rows, total = _cluster(f)
    return r is not None and bool(rows) and total >= int(r.params.get("threshold_inr", COMMITTEE)) \
        and not _split_fires(f)


def check_4_4(f):
    if _split_fires(f):
        return _f("4.4", "flag", "aggregated value under 6.2 reaches the committee level")
    if _cluster_fires(f):
        r = as_rule(f.learning("cluster_rule"))
        return _f("4.4", "flag", f"aggregated value under 6.3 (learning {r.learn_id}) reaches the committee level",
                  learning=r.learn_id)
    return _f("4.4", "pass", "no aggregation reaches the committee level")


def check_6_2(f):
    rows, total = _split(f)
    if rows and total >= COMMITTEE:
        refs = ", ".join(f"{r['source']} {r['ref']} {r['ref_date']} {_rs(r['amount_inr'])}" for r in rows)
        return _f("6.2", "flag", f"sql:split_same_requester_vendor pattern matches: {refs}; total {_rs(total)}")
    return _f("6.2", "pass", f"same requester and vendor in 30 days total {_rs(total)}")


def check_6_3(f):
    r, rows, total = _cluster(f)
    if r is None:
        return _f("6.3", "n/a", "no recorded cluster learning in force")
    if _cluster_fires(f):
        refs = ", ".join(f"{p['pr_id']} {p['submitted_at']} {_rs(p['amount_inr'])}" for p in rows)
        return _f("6.3", "flag",
                  f"learning {r.learn_id} (from {r.source_pr}): sql:same_cost_centre_category_window pattern matches: "
                  f"{refs}; total {_rs(total)}", learning=r.learn_id)
    return _f("6.3", "pass", f"cluster rule {r.learn_id} checked: total {_rs(total)}")


def check_9_2(f):
    ref = f.pr.get("contract_ref")
    if not ref or f.vendor.get("contract_ref") != ref:
        return _f("9.2", "n/a", "no vendor contract cited")
    exp = _d(f.vendor.get("contract_expires"))
    if exp and exp < f.as_of:
        return _f("9.2", "flag", f"sql:vendor {ref} expired {exp}")
    return _f("9.2", "pass", f"contract {ref} valid to {exp}")


def check_10_2(f):
    if _emergency(f):
        return _f("10.2", "flag", "sql:purchase_request emergency_flag Y")
    return _f("10.2", "n/a", "not an emergency request")


# ---- budget -------------------------------------------------------------

def check_8_2(f):
    rem = f.budget.get("remaining_inr")
    if rem is None:
        return _f("8.2", "flag", "sql:budget_remaining returned no row")
    if _amt(f) > int(rem):
        return _f("8.2", "flag", f"sql:budget_remaining {f.pr['budget_line']} remaining {_rs(rem)} < {_rs(_amt(f))}")
    return _f("8.2", "pass", f"remaining {_rs(rem)}")


def check_8_3(f):
    if f.pr.get("asset_flag") == "Y" and _amt(f) >= CAPEX_MIN and f.pr.get("budget_line") == "opex":
        return _f("8.3", "fail", f"sql:purchase_request asset of {_rs(_amt(f))} booked to opex")
    return _f("8.3", "pass", f"asset_flag {f.pr.get('asset_flag')}, budget_line {f.pr.get('budget_line')}")


def check_11_2(f):
    open_ = [l for l in f.links if l.get("status") == "declared_open"]
    if open_:
        return _f("11.2", "flag", *[f"sql:conflict_links {l['link_id']} declared_open {l.get('declared_on')}"
                                    for l in open_])
    return _f("11.2", "pass", "no open declared interest")


# ---- vendor risk --------------------------------------------------------

def check_7_1(f):
    if f.vendor.get("status") == "pending_onboarding":
        return _f("7.1", "fail", f"sql:vendor {f.vendor['vendor_id']} pending_onboarding")
    return _f("7.1", "pass", f"vendor status {f.vendor.get('status')}")


def check_7_3(f):
    if f.vendor.get("status") == "blacklisted":
        return _f("7.3", "fail", f"sql:vendor {f.vendor['vendor_id']} blacklisted")
    return _f("7.3", "pass", f"vendor status {f.vendor.get('status')}")


def check_7_4(f):
    if f.successors:
        ev = []
        for s in f.successors:
            same = [s[k] for k in ("same_address", "same_bank", "same_phone", "same_director") if s.get(k)]
            ev.append(f"sql:vendor_successor_check pattern matches blacklisted {s['blacklisted_vendor_id']}: "
                      f"same {', '.join(same)}")
        return _f("7.4", "flag", *ev)
    return _f("7.4", "pass", "no shared details with a blacklisted vendor")


def check_7_5(f):
    late = [e for e in f.vendor_events if e["event_type"] == "late_delivery"
            and 0 <= (f.as_of - _d(e["event_date"])).days <= LATE_DAYS]
    if len(late) < LATE_COUNT or _amt(f) < SELF_APPROVE:
        return _f("7.5", "pass", f"{len(late)} late deliveries in {LATE_DAYS} days")
    ev = f"sql:vendor_recent_events {len(late)} late deliveries: " + ", ".join(e["event_date"] for e in late)
    for lr in f.active_learnings:
        r = as_rule(lr)
        if r.kind == "vendor_exempt" and r.params.get("vendor_id") == f.vendor.get("vendor_id") \
                and str(r.params.get("exempts_clause", r.clause)) == "7.5":
            return _f("7.5", "pass", ev, f"learning {r.learn_id} (from {r.source_pr}) exempts {r.params['vendor_id']}",
                      learning=r.learn_id)
    return _f("7.5", "flag", ev)


def check_7_6(f):
    bad = [e for e in f.line_vendor_events if e["event_type"] == "failed_audit"
           and 0 <= (f.as_of - _d(e["event_date"])).days <= AUDIT_DAYS]
    if bad:
        return _f("7.6", "flag", *[f"sql:vendor_recent_events {e['vendor_id']} failed_audit {e['event_date']}"
                                   for e in bad])
    return _f("7.6", "pass", f"no failed audit in {AUDIT_DAYS} days")


def check_12_2(f):
    dup = [d for d in f.duplicates if d["kind"] == "request_duplicate"
           and 0 <= (f.as_of - _d(d["ref_date"])).days <= 14]
    if dup:
        return _f("12.2", "fail", *[f"sql:duplicate_checks pattern matches {d['ref']} {d['ref_date']}" for d in dup])
    return _f("12.2", "pass", "no matching request in 14 days")


def check_12_3(f):
    # Clause 12.3 targets an invoice already paid through a purchase order.
    reused = [d for d in f.duplicates if d["kind"] == "invoice_reused" and not str(d["ref"]).startswith("PR-")]
    if reused:
        return _f("12.3", "flag", *[f"sql:duplicate_checks invoice {f.pr.get('invoice_ref')} on {d['ref']}"
                                    for d in reused])
    return _f("12.3", "pass", "invoice reference not seen on a purchase order")


# ---- approver (informational, never deciding) ---------------------------

def check_3_6(f):
    return _f("3.6", "n/a", "approver limit is applied by precedence.decide")


def check_3_8(f):
    return _f("3.8", "n/a", "conflicting outcomes go to the committee via precedence.decide")


def check_3_9(f):
    return _f("3.9", "n/a", "hard stop plus red flag escalates via precedence.decide")


CHECKS = {c: globals()["check_" + c.replace(".", "_")] for c in sorted(AGENT_OF, key=lambda c: tuple(map(int, c.split("."))))}


def run_all(f: Facts, clauses=None) -> list[Finding]:
    return [CHECKS[c](f) for c in (clauses or CHECKS)]
