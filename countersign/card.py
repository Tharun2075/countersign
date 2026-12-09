"""Decision Card: build, write (JSON + Markdown) and re-render (WP5).

DecisionCtx is not defined in SHARED-NAMES, so build_card reads it duck-typed (attribute or dict key),
every field optional. Fields read: pr (dict: pr_id, amount_inr, cost_centre, requester|requester_id, vendor_id),
learnings_cited, retrievals, denials, conversation_id, message_ids, datapacks, artifact_key, mode, recorded_on,
agent_proposals, verifier, resume, supersedes, reopened_by, status, override_id, llm (Config.llm), as_of.
"""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from countersign import audit, explain

SCHEMA = "gbp.card/1"
NO_AUDIT = "audit"


def _g(obj, name, default=None):
    if obj is None:
        return default
    v = obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)
    return default if v is None else v


def _plain(x):
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return dataclasses.asdict(x)
    return dict(x) if isinstance(x, dict) else x


# Policy's own memory_search result (2026-12-08) is a local view on the card: the hashed/stored body keeps
# the recorded shape, because card_sha256 (reopen_of) and artifact_put bytes are args in the replay stream.
POLICY_SEARCH_STEP_KEY = "policy_memory_search"
POLICY_SEARCH_KEYS = ("policy_memory_id", "found_by", "found_by_agent_id")


def hashed_view(card: dict) -> dict:
    """The card minus "audit" and minus policy's memory_search fields: what card_sha256, the chain and artifact_put cover."""
    body = {k: v for k, v in card.items() if k != NO_AUDIT}
    if body.get("steps"):
        body["steps"] = [{k: v for k, v in s.items() if k != POLICY_SEARCH_STEP_KEY} if isinstance(s, dict) else s
                         for s in body["steps"]]
    if body.get("learnings_cited"):
        body["learnings_cited"] = [{k: v for k, v in c.items() if k not in POLICY_SEARCH_KEYS}
                                   if isinstance(c, dict) else c for c in body["learnings_cited"]]
    return body


def card_sha256(card: dict) -> str:
    return audit.sha256_of(hashed_view(card))


def build_card(ctx, steps, outcome, escalate_to, clauses, counterfactual: str) -> dict:
    pr = _plain(_g(ctx, "pr", {})) or {}
    steps = [_plain(s) for s in steps]
    denials = [_plain(d) for d in _g(ctx, "denials", [])]
    for s in steps:
        for d in s.get("denied") or []:
            if d not in denials:
                denials.append(d)
    clauses = sorted(clauses)
    proposals = [_plain(p) for p in _g(ctx, "agent_proposals", [])]
    verifier = _plain(_g(ctx, "verifier", None)) or {}
    approver = next((p for p in proposals if p.get("agent") == "approver"), None)
    verifier = {"outcome": outcome, "deciding_clauses": clauses,
                "agrees_with_approver": (approver["proposal"] == outcome) if approver else True, **{
                    k: v for k, v in verifier.items() if k in ("agrees_with_approver",)}}
    verifier["outcome"], verifier["deciding_clauses"] = outcome, clauses  # card outcome is always the verifier's
    card = {
        "schema": SCHEMA, "pr_id": pr.get("pr_id"), "amount_inr": pr.get("amount_inr"),
        "cost_centre": pr.get("cost_centre", pr.get("cost_centre_id")),
        "requester": pr.get("requester", pr.get("requester_id")), "vendor_id": pr.get("vendor_id"),
        "outcome": outcome, "escalate_to": escalate_to, "deciding_clauses": clauses,
        "why_plain": "", "learnings_cited": [_plain(x) for x in _g(ctx, "learnings_cited", [])],
        "counterfactual": {"without_learnings": counterfactual},
        "steps": steps, "retrievals": [_plain(r) for r in _g(ctx, "retrievals", [])], "denials": denials,
        "meko": {"mode": _g(ctx, "mode"), "conversation_id": _g(ctx, "conversation_id"),
                 "message_ids": list(_g(ctx, "message_ids", [])), "datapacks": list(_g(ctx, "datapacks", [])),
                 "artifact_key": _g(ctx, "artifact_key"), "recorded_on": _g(ctx, "recorded_on")},
        "status": _g(ctx, "status", "final"), "supersedes": _g(ctx, "supersedes"),
        "reopened_by": _g(ctx, "reopened_by"), "resume": _g(ctx, "resume"),
        "human": {"decides_next": escalate_to, "override_id": _g(ctx, "override_id")},
        "llm": {"used": False, "model": None},
        "agent_proposals": proposals, "verifier": verifier,
    }
    card["why_plain"], card["llm"] = explain.why_plain(card, llm=_g(ctx, "llm", "off"))
    return card


def _card_name(cards: Path, card: dict) -> str:
    pr = card["pr_id"]
    if not card.get("supersedes"):
        return pr
    n = 1
    while (cards / f"{pr}.r{n}.json").exists():
        n += 1
    return f"{pr}.r{n}"


def write_card(out: Path, card: dict) -> Path:
    """Append the card hash to the chain, then write JSON and Markdown. Returns the JSON path."""
    cards = Path(out) / "cards"
    cards.mkdir(parents=True, exist_ok=True)
    sha = card_sha256(card)
    rec = audit.append(out, "card", "card", card["pr_id"], hashed_view(card))
    card[NO_AUDIT] = {"chain_seq": rec["seq"], "card_sha256": sha}
    name = _card_name(cards, card)
    path = cards / f"{name}.json"
    path.write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (cards / f"{name}.md").write_text(render_md(card), encoding="utf-8")
    return path


def render_cards(out: Path) -> list[Path]:
    """Re-render every out/cards/*.json to .md (make cards). JSON is never changed."""
    done = []
    for f in sorted((Path(out) / "cards").glob("*.json")):
        md = f.with_suffix(".md")
        md.write_text(render_md(json.loads(f.read_text(encoding="utf-8"))), encoding="utf-8")
        done.append(md)
    return done


def _next(card: dict) -> str:
    n = (card.get("human") or {}).get("decides_next")
    return n if n else "no one (final; a human may still override)"


def render_md(card: dict) -> str:
    c = card
    L = [f"Verdict: {str(c['outcome']).upper()} for {c['pr_id']}",
         f"Clause: {', '.join(c.get('deciding_clauses') or []) or 'none'}",
         f"Decides next: {_next(c)}", "",
         f"# Decision Card {c['pr_id']}", "", c.get("why_plain", ""), ""]
    dis = explain.disagreement_line(c)
    if dis:
        L += [f"**Disagreement:** {dis}", ""]
    L += ["## Memory used"]
    lc = c.get("learnings_cited") or []
    if lc:
        for x in lc:
            L.append(f"- {x['learn_id']} <- {x.get('source_override')} ({x.get('decided_by')}, "
                     f"{x.get('decided_on')}, {x.get('source_pr')}) via {x.get('retrieval_source')}"
                     f" [memory {x.get('memory_id')}]"
                     + (f", found by {x['found_by']} as {x.get('found_by_agent_id')} (returned memory {x.get('policy_memory_id')})" if x.get("found_by") else ""))
        L.append(f"- Without these learnings the outcome would be {(c.get('counterfactual') or {}).get('without_learnings')}.")
    else:
        L.append("- No learning was cited.")
    L += ["", "## Evidence"]
    ev = 0
    for s in c.get("steps") or []:
        for f in s.get("findings") or []:
            ev += 1
            L.append(f"- {f.get('clause')} {f.get('result')} ({f.get('agent')}, {f.get('text_ref')}): "
                     + "; ".join(str(e) for e in f.get("evidence") or []))
    if not ev:
        L.append("- No findings recorded.")
    L += ["", "## Steps"]
    for s in c.get("steps") or []:
        L.append(f"- {s.get('step')} by {s.get('agent')}: {s.get('started_at')} to {s.get('ended_at')}; "
                 f"inputs {', '.join(s.get('inputs_ref') or []) or 'none'}")
    if c.get("resume"):
        L.append(f"- Resumed after a stop: {json.dumps(c['resume'], sort_keys=True)}")
    L += ["", "## Agent proposals and verifier"]
    for p in c.get("agent_proposals") or []:
        L.append(f"- {p.get('agent')} proposed {p.get('proposal')} ({p.get('model')}): {p.get('rationale')}")
    v = c.get("verifier") or {}
    L.append(f"- Verifier decided {v.get('outcome')} under {', '.join(v.get('deciding_clauses') or []) or 'none'}; "
             f"agrees with approver: {v.get('agrees_with_approver')}")
    L += ["", "## Denied access"]
    den = c.get("denials") or []
    L += [f"- {d.get('agent')} asked for {d.get('asked_for')}: refused under clause {d.get('rule')} at {d.get('at')}"
          for d in den] or ["- None."]
    if c.get("supersedes") or c.get("reopened_by"):
        L += ["", f"Status: {c.get('status')}; supersedes {c.get('supersedes')}; reopened by {c.get('reopened_by')}"]
    m, a = c.get("meko") or {}, c.get("audit") or {}
    L += ["", "## Trace and hashes",
          f"- Meko conversation {m.get('conversation_id')} ({m.get('mode')}), messages {', '.join(m.get('message_ids') or [])}",
          f"- card_sha256 {a.get('card_sha256')} at chain seq {a.get('chain_seq')} (tamper-evident log)", ""]
    return "\n".join(L)


def cmd_cards(cfg) -> int:
    n = len(render_cards(cfg.out))
    print(f"rendered {n} cards")
    return 0
