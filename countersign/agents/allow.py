"""Allow-list gate (policy clause 3.7). Every agent read goes through check(); a refusal raises
AccessDenied, which the caller records as step.denied / card.denials and never re-raises."""
from __future__ import annotations

RULE = "3.7"

# SHARED-NAMES §Allow-list. Resource = "kind:name".
ALLOW: dict[str, frozenset[str]] = {
    "intake": frozenset({"sql:purchase_request", "sql:pr_lines", "sql:employee", "sql:cost_centre"}),
    "policy": frozenset({"sql:same_cost_centre_category_window", "sql:pr_lines", "dp:gb-policy",
                         "mem:learnings", "kb:learnings",
                         # real query names in db/queries.sql serving the policy clauses
                         "sql:split_same_requester_vendor", "sql:duplicate_checks"}),
    "budget": frozenset({"sql:budget_remaining"}),          # + dp:gb-budget:<own cost centre>
    # vendor_events / employee_vendor_links in SHARED-NAMES are served by the queries
    # vendor_recent_events / conflict_links (one name each, NAMES-MERGED.md)
    "vendor_risk": frozenset({"sql:vendor", "sql:vendor_recent_events", "sql:conflict_links",
                              "dp:gb-vendor-risk", "mem:learnings",
                              "sql:vendor_status_and_contract", "sql:vendor_successor_check",
                              "sql:open_pos_per_vendor"}),
    "approver": frozenset(),                                   # findings:* only
}

# resources scoped to the PR under decision: "sql:purchase_request:PR-0019" must name the own PR
OWN_PR_ONLY = {"sql:purchase_request", "sql:pr_lines", "sql:employee", "sql:cost_centre"}


class AccessDenied(Exception):
    def __init__(self, agent: str, resource: str, reason: str = ""):
        self.agent, self.resource, self.rule = agent, resource, RULE
        super().__init__(f"{agent} may not read {resource} (clause {RULE}){': ' + reason if reason else ''}")


def check(agent: str, resource: str, *, pr: dict) -> None:
    """Raise AccessDenied unless `agent` may read `resource` for this PR."""
    if agent not in ALLOW:
        raise AccessDenied(agent, resource, "unknown agent")
    if agent == "approver":
        if resource.startswith("findings:"):
            return
        raise AccessDenied(agent, resource, "approver reads findings only")
    own_cc = str(pr.get("cost_centre_id") or pr.get("cost_centre") or "")
    if resource.startswith("dp:gb-budget"):
        cc = resource[len("dp:gb-budget"):].lstrip(":")
        if agent == "budget" and cc == own_cc and cc:
            return
        raise AccessDenied(agent, resource, "budget pack of another cost centre" if cc != own_cc else "not this agent's pack")
    base, _, scope = resource.partition(":")[2].partition(":")
    base = resource.split(":", 1)[0] + ":" + base
    if base not in ALLOW[agent]:
        raise AccessDenied(agent, resource)
    if scope and base in OWN_PR_ONLY and scope != pr.get("pr_id"):
        raise AccessDenied(agent, resource, "another PR")
    if scope and base not in OWN_PR_ONLY:
        raise AccessDenied(agent, resource, "unexpected scope")
