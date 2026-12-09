"""Facts: everything the clause checks need about one purchase request, read once from the DB.

Synthetic data, fictional, generated for a demo.
Pure data: no network, no model calls. The checks in clauses.py only read a Facts object.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from countersign import db

SPLIT_WINDOW_DAYS = 30      # clause 6.2
DUPLICATE_WINDOW_DAYS = 14  # clause 12.2
LATE_WINDOW_DAYS = 90       # clause 7.5
AUDIT_WINDOW_DAYS = 180     # clause 7.6


def _d(s):
    if s is None or s == "":
        return None
    if isinstance(s, date):
        return s
    return date.fromisoformat(str(s)[:10])


def _pr_no(pr_id):
    return int(str(pr_id).split("-")[-1])


def _get(obj, *names, default=None):
    """Read the first present field from a dict or an object (accepts both learning shapes)."""
    for n in names:
        if isinstance(obj, dict):
            if obj.get(n) is not None:
                return obj[n]
        elif getattr(obj, n, None) is not None:
            return getattr(obj, n)
    return default


@dataclass
class Rule:
    """A learning normalised to one shape: data/human_overrides.json or SHARED-NAMES Learning."""
    learn_id: str
    kind: str            # cluster_rule | vendor_exempt
    clause: str
    params: dict
    source_pr: str
    status: str
    revoked_at: date | None
    expires_at: date | None
    raw: object = None


def as_rule(lr) -> Rule:
    rule = _get(lr, "rule", default={}) or {}
    kind = _get(lr, "kind") or rule.get("type", "")
    kind = {"cluster": "cluster_rule"}.get(kind, kind)
    params = dict(_get(lr, "params", default={}) or {})
    params.update({k: v for k, v in rule.items() if k != "type"})
    return Rule(
        learn_id=_get(lr, "learn_id", "learning_id"),
        kind=kind,
        clause=str(_get(lr, "clause", default="")),
        params=params,
        source_pr=_get(lr, "source_pr", default=""),
        status=_get(lr, "status", default="active"),
        revoked_at=_d(_get(lr, "revoked_at", "revoked_on")),
        expires_at=_d(_get(lr, "expires_at", "expires_on")),
        raw=lr,
    )


def in_force(rule: Rule, pr_id: str, as_of: date) -> bool:
    """A learning binds a request decided after its source request, until it is revoked or expires."""
    if rule.source_pr and _pr_no(rule.source_pr) >= _pr_no(pr_id):
        return False
    if rule.status in ("revoked", "expired"):
        # A revocation with a date binds from that date; one without a date binds at once.
        if rule.revoked_at is None or rule.revoked_at <= as_of:
            return False
    if rule.expires_at is not None and rule.expires_at <= as_of:
        return False
    return True


@dataclass
class Facts:
    pr: dict
    lines: list[dict]
    requester: dict
    vendor: dict
    vendor_events: list[dict]
    budget: dict
    window_prs: list[dict]
    links: list[dict]
    active_learnings: list
    as_of: date
    # Extra inputs (proposed in NAMES-PROPOSAL.md): defaults keep the SHARED-NAMES constructor valid.
    cost_centre: dict = field(default_factory=dict)
    cluster_prs: list[dict] = field(default_factory=list)
    successors: list[dict] = field(default_factory=list)
    duplicates: list[dict] = field(default_factory=list)
    line_vendor_events: list[dict] = field(default_factory=list)

    def learning(self, kind: str):
        return next((r for r in self.active_learnings if as_rule(r).kind == kind), None)


def _one(rows):
    return rows[0] if rows else {}


def build(conn, pr_id: str, learnings: list) -> Facts:
    pr = _one(db.q(conn, "purchase_request", pr_id=pr_id))
    if not pr:
        raise KeyError(f"no purchase request {pr_id}")
    as_of = _d(pr["submitted_at"])
    asof_s = str(pr["submitted_at"])
    lines = db.q(conn, "pr_lines", pr_id=pr_id)
    vendor = _one(db.q(conn, "vendor", vendor_id=pr["vendor_id"]))

    def ago(days):
        return (as_of - timedelta(days=days)).isoformat()

    events = [e for e in db.q(conn, "vendor_recent_events", vendor_id=pr["vendor_id"], since=ago(AUDIT_WINDOW_DAYS))
              if _d(e["event_date"]) <= as_of]
    line_events = []
    for v in sorted({ln["vendor_id"] for ln in lines} | {pr["vendor_id"]}):
        line_events += [dict(e, vendor_id=v)
                        for e in db.q(conn, "vendor_recent_events", vendor_id=v, since=ago(AUDIT_WINDOW_DAYS))
                        if _d(e["event_date"]) <= as_of]

    active = [lr for lr in learnings if in_force(as_rule(lr), pr_id, as_of)]
    cluster = next((as_rule(r) for r in active if as_rule(r).kind == "cluster_rule"), None)
    cluster_prs = []
    if cluster is not None:
        cluster_prs = db.q(conn, "same_cost_centre_category_window", cost_centre_id=pr["cost_centre_id"],
                           item_category=pr["item_category"],
                           window_start=ago(int(cluster.params.get("window_days", 14))), as_of=asof_s, pr_id=pr_id)

    return Facts(
        pr=pr,
        lines=lines,
        requester=_one(db.q(conn, "employee", employee_id=pr["requester_id"])),
        vendor=vendor,
        vendor_events=events,
        budget=_one(db.q(conn, "budget_remaining", cost_centre_id=pr["cost_centre_id"],
                         budget_line=pr["budget_line"])),
        window_prs=db.q(conn, "split_same_requester_vendor", requester_id=pr["requester_id"],
                        vendor_id=pr["vendor_id"], window_start=ago(SPLIT_WINDOW_DAYS), as_of=asof_s, pr_id=pr_id),
        links=db.q(conn, "conflict_links", employee_id=pr["requester_id"], vendor_id=pr["vendor_id"]),
        active_learnings=active,
        as_of=as_of,
        cost_centre=_one(db.q(conn, "cost_centre", cost_centre_id=pr["cost_centre_id"])),
        cluster_prs=cluster_prs,
        successors=db.q(conn, "vendor_successor_check", vendor_id=pr["vendor_id"]),
        duplicates=db.q(conn, "duplicate_checks", requester_id=pr["requester_id"], vendor_id=pr["vendor_id"],
                        amount_inr=pr["amount_inr"], item_summary=pr["item_summary"],
                        invoice_ref=pr["invoice_ref"] or "", window_start=ago(DUPLICATE_WINDOW_DAYS), pr_id=pr_id),
        line_vendor_events=line_events,
    )
