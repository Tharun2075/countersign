"""Export one Meko conversation to out/traces/<conversation_id>.json (WP5).

The audit report is built from these files only. Contract with WP3 (see NAMES-PROPOSAL.md): the final message's
metadata (or any message's, later ones win) may carry pr_id, business_date, outcome, deciding_clauses, escalate_to,
learnings_cited, agent_proposals, verifier, reopen_of; per-step messages carry agent, step, findings, denied.
"""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

from countersign import audit

FINAL_KEYS = ("pr_id", "business_date", "outcome", "deciding_clauses", "escalate_to", "learnings_cited",
              "agent_proposals", "verifier", "reopen_of")


def _obj(x):
    """Meko returns metadata as a dict, a JSON string or a Python repr string."""
    if isinstance(x, (dict, list)):
        return x
    if isinstance(x, str) and x.strip():
        for parse in (json.loads, ast.literal_eval):
            try:
                return parse(x)
            except (ValueError, SyntaxError):
                pass
    return {}


def build_trace(conversation_id: str, conv) -> dict:
    conv = _obj(conv) if isinstance(conv, str) else (conv or {})
    meta = _obj(conv.get("metadata"))
    msgs = conv.get("messages") or []
    t = {"conversation_id": conversation_id, "message_ids": [], "steps": [], "denials": [],
         **{k: None for k in FINAL_KEYS}}
    t["deciding_clauses"], t["learnings_cited"], t["agent_proposals"] = [], [], []
    for k in FINAL_KEYS:
        if meta.get(k) is not None:
            t[k] = meta[k]
    for m in msgs:
        md = _obj(m.get("metadata"))
        t["message_ids"].append(m.get("id") or m.get("message_id"))
        if md.get("step"):
            t["steps"].append({"step": md["step"], "agent": md.get("agent"),
                               "findings": md.get("findings") or [], "message_id": t["message_ids"][-1]})
        t["denials"] += md.get("denied") or []
        for k in FINAL_KEYS:
            if md.get(k) is not None:
                t[k] = md[k]
    if not t["agent_proposals"]:
        t["agent_proposals"] = []
    return t


async def export_trace(m, out, conversation_id: str, *, tries: int = 3, delay: float = 10.0,
                       final: dict | None = None) -> Path:
    """conversation_get(include_messages=True), retried a few times: Meko reads can lag behind writes.
    final: FINAL_KEYS values known locally (the verdict); they win over metadata read back from Meko."""
    for n in range(tries):
        conv = await m.call("conversation_get", {"conversation_id": conversation_id, "include_messages": True})
        trace = build_trace(conversation_id, conv)
        trace.update({k: v for k, v in (final or {}).items() if k in FINAL_KEYS})
        if trace["outcome"] is not None or n == tries - 1:
            break
        await asyncio.sleep(delay)
    d = Path(out) / "traces"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{conversation_id}.json"
    p.write_bytes(audit.canonical(trace) + b"\n")
    return p
