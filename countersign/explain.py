"""Plain-language reasons for a Decision Card (WP5). Templates over card fields only.

Wording follows policy 6.5: say what was linked or what the pattern matches, never accuse intent.
"""
from __future__ import annotations

MAX_WORDS = 60
FLAGGED = ("fail", "flag")


def _words(text: str, limit: int) -> str:
    w = text.split()
    return text if len(w) <= limit else " ".join(w[:limit]).rstrip(".,;:") + "..."


def deciding_evidence(card: dict) -> str:
    """First evidence string of a failing/flagged finding that sits under a deciding clause."""
    wanted = set(card.get("deciding_clauses") or [])
    for step in card.get("steps") or []:
        for f in step.get("findings") or []:
            if f.get("clause") in wanted and f.get("result") in FLAGGED and f.get("evidence"):
                return str(f["evidence"][0])
    return ""


def disagreement_line(card: dict) -> str | None:
    """Shown on the card when the approver agent and the verifier differ; never hidden."""
    v = card.get("verifier") or {}
    if v.get("agrees_with_approver", True):
        return None
    prop = next((p for p in card.get("agent_proposals") or [] if p.get("agent") == "approver"), None)
    if not prop:
        return None
    clauses = ", ".join(v.get("deciding_clauses") or card.get("deciding_clauses") or []) or "n/a"
    return f"Approver agent proposed {prop.get('proposal')}; verifier decided {v.get('outcome')} under clause {clauses}"


def why_plain(card: dict, *, llm: str = "off") -> tuple[str, dict]:
    """(text of at most 60 words, {"used": bool, "model": str|None}).

    WP5 only fills templates, so used is always False; the llm argument is accepted for the shared signature.
    """
    pr, outcome = card.get("pr_id"), card.get("outcome")
    clauses = ", ".join(card.get("deciding_clauses") or []) or "none"
    nxt = (card.get("human") or {}).get("decides_next")
    ev = deciding_evidence(card)
    lead = {"approve": f"{pr} is approved: no clause blocked it.",
            "reject": f"{pr} is rejected under clause {clauses}.",
            "escalate": f"{pr} is escalated under clause {clauses}."}.get(outcome, f"{pr} has outcome {outcome}.")
    parts = [lead]
    if ev:
        parts.append("Pattern matches: " + _words(ev.rstrip("."), 22) + ".")
    for lc in card.get("learnings_cited") or []:
        parts.append(f"Learning {lc.get('learn_id')} from {lc.get('source_override')} ({lc.get('decided_by')}) was applied.")
    cf = (card.get("counterfactual") or {}).get("without_learnings")
    if cf and card.get("learnings_cited"):
        parts.append(f"Without it the outcome would be {cf}.")
    parts.append(f"{nxt} decides next." if nxt else "No human decision is pending.")
    return _words(" ".join(parts), MAX_WORDS), {"used": False, "model": None}
