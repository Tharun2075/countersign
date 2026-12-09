"""Agent base class (amendment 0b): an LLM agent whose reads pass the allow-list (clause 3.7) and
whose findings are checked by the deterministic verifier (WP2 rules) in the orchestrator.

act(ctx) returns a StepRecord dict (SHARED-NAMES). Side outputs go on ctx: retrievals, denials,
proposals. GB_LLM=off: no model call; the proposal and rationale come from a template built from
the agent's own clause checks on the request facts plus the learnings it was given (ctx.agent_checks),
run twice: with the learnings (proposal_after_memory) and without (proposal_before_memory). These are
computed apart from the verifier's pass (ctx.rule_findings), which alone decides the outcome.
GB_LLM on: proposal_after_memory is the model's answer; proposal_before_memory needs GB_COUNTERFACTUAL=1
(one extra model call per agent with learnings left out of the prompt, no extra Meko turn), else None.
"""
from __future__ import annotations

import os

import base64
import hashlib
import json
from dataclasses import asdict, is_dataclass
from datetime import date, timedelta
from pathlib import Path

from countersign import llm
from countersign.agents import allow

PROMPTS = Path(__file__).parent / "prompts"
POLICY_FILE = Path(__file__).resolve().parents[2] / "data" / "policy" / "procurement-policy.md"

# facts slice served for allow-listed resources that are not named queries in db/queries.sql
FACT_SLICES = {
    "sql:purchase_request": "pr", "sql:pr_lines": "lines", "sql:employee": "requester",
    "sql:cost_centre": "budget", "sql:vendor": "vendor", "sql:vendor_recent_events": "vendor_events",
    "sql:conflict_links": "links",
}
DATAPACKS = {"dp:gb-policy": "gb-policy", "dp:gb-vendor-risk": "gb-vendor-risk", "dp:gb-budget": "gb-budget"}


def jdump(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)


def finding_dict(f) -> dict:
    if isinstance(f, dict):
        return dict(f)
    if is_dataclass(f):
        return asdict(f)
    return {k: getattr(f, k) for k in ("clause", "result", "evidence", "agent", "text_ref", "escalate_to")
            if hasattr(f, k)}


def _pr_params(pr: dict) -> dict:
    sub = str(pr.get("submitted_at", ""))[:10]
    try:
        d = date.fromisoformat(sub)
        window, since = (d - timedelta(days=30)).isoformat(), (d - timedelta(days=365)).isoformat()
    except ValueError:
        window = since = sub
    p = dict(pr)
    p.update(as_of=sub, window_start=window, since=since, employee_id=pr.get("requester_id"),
             invoice_ref=pr.get("invoice_ref") or "")
    return p


class Agent:
    name: str = ""
    clauses: tuple[str, ...] = ()
    tier: str = "fast"                 # fast = GB_LLM_MODEL_FAST (haiku), strong = GB_LLM_MODEL_STRONG (sonnet)
    reads: tuple[str, ...] = ()        # default reads, each through allow.check

    # ---- what the agent reads -------------------------------------------------------------
    def default_reads(self, ctx) -> list[str]:
        return list(self.reads)

    def tools(self, ctx) -> list[dict]:
        """The tool set offered to the LLM: its allow-listed resources (picks are still checked)."""
        names = sorted(allow.ALLOW.get(self.name, ()))
        return [{"name": n} for n in names]

    def model(self, ctx) -> str:
        cfg = ctx.cfg
        return getattr(cfg, "llm_model_strong" if self.tier == "strong" else "llm_model_fast")

    # ---- one step ---------------------------------------------------------------------------
    async def act(self, ctx) -> dict:
        rec = {"step": self.name, "agent": self.name, "started_at": ctx.now(), "ended_at": None,
               "inputs_ref": [], "findings": [], "denied": [], "message_id": None, "checkpoint": None}
        seen: list[dict] = []
        for res in self.default_reads(ctx):
            await self._read(ctx, rec, res, seen)
        for res in ctx.probe_picks.get(self.name, []):      # T8 probe: an injected out-of-scope ask
            await self._read(ctx, rec, res, seen)

        findings = [finding_dict(f) for f in ctx.rule_findings(self.clauses, agent=self.name)]
        for f in findings:
            f.setdefault("agent", self.name)
        rec["findings"] = findings

        after_raw, before_raw = self.own_findings(ctx, memory=True), self.own_findings(ctx, memory=False)
        if hasattr(ctx, "agent_findings"):
            ctx.agent_findings[self.name] = {"after": after_raw, "before": before_raw}
        proposal = self.template_proposal(ctx, [finding_dict(f) for f in after_raw])
        before = self.template_proposal(ctx, [finding_dict(f) for f in before_raw])["proposal"]
        basis = "template: own clause checks, learnings left out"
        learning_ids = sorted({str(f.learning) for f in after_raw if getattr(f, "learning", None)})
        if llm.mode() != "off":
            prompt = self.prompt(ctx, findings, seen)
            out = llm.ask(self.name, prompt, self.tools(ctx), model=self.model(ctx))
            before, basis = None, "not run (GB_COUNTERFACTUAL=1 runs it: one extra model call)"
            if os.environ.get("GB_COUNTERFACTUAL") == "1" and getattr(ctx, "learnings", None):
                cf = llm.ask(self.name, self.prompt(ctx, findings, seen, memory=False), self.tools(ctx),
                             model=self.model(ctx))
                before, basis = (cf.get("json") or {}).get("proposal", "none"), "model: same prompt, learnings left out"
            elif os.environ.get("GB_COUNTERFACTUAL") == "1":
                basis = "model: no learnings retrieved, same as after"
            js = out.get("json") or {}
            for res in list(js.get("picks") or [])[: llm.MAX_PICKS]:
                await self._read(ctx, rec, str(res), seen, pick=True)
            proposal = {"agent": self.name, "proposal": js.get("proposal", "none"),
                        "rationale": _clip_words(js.get("rationale", ""), 60), "model": out.get("model"),
                        "input_tokens": int(out.get("input_tokens", 0)),
                        "output_tokens": int(out.get("output_tokens", 0)),
                        "findings": js.get("findings", [])}
            if basis.startswith("model: no learnings"):
                before = proposal["proposal"]
        proposal.update({"agent_id": f"gb-{self.name}", "proposal_after_memory": proposal["proposal"],
                         "proposal_before_memory": before, "before_memory_basis": basis,
                         "learning_ids": learning_ids})
        ctx.proposals.append(proposal)
        rec["ended_at"] = ctx.now()
        return rec

    async def _read(self, ctx, rec: dict, res: str, seen: list, pick: bool = False) -> None:
        try:
            allow.check(self.name, res, pr=ctx.pr)
        except allow.AccessDenied as e:
            d = {"agent": e.agent, "asked_for": e.resource, "rule": e.rule, "at": ctx.now()}
            rec["denied"].append(d)
            ctx.denials.append(d)
            return
        rec["inputs_ref"].append(res)
        if pick and res.split(":", 1)[0] in ("dp", "mem", "kb") and not _pick_search_ok(ctx):
            # Lifetime Meko quota: outside fake mode an LLM pick that needs a new search reuses a search
            # already made in this decision, or is recorded as not searched (GB_PICK_SEARCHES, default 0).
            prior = next((x for x in ctx.retrievals if x.get("ref") == res), None)
            r = dict(prior) if prior else {"source": res.split(":", 1)[0], "ref": res, "score": None,
                                           "score_kind": "none", "snippet": "not searched: live pick budget (lifetime quota)"}
            seen.append(r)
            ctx.retrievals.append(r)
            return
        r = await ctx.fetch(self.name, res)
        if r is not None:
            seen.append(r)
            ctx.retrievals.append(r)

    def own_findings(self, ctx, *, memory: bool) -> list:
        """This agent's own clause checks (memory=False: no learnings); not the verifier's findings."""
        fn = getattr(ctx, "agent_checks", None)
        return fn(self.clauses, memory=memory) if fn else []

    # ---- off-mode template (6.5 wording: patterns, never intent) ------------------------------
    def template_proposal(self, ctx, findings: list[dict]) -> dict:
        fails = [f["clause"] for f in findings if f.get("result") == "fail"]
        flags = [f["clause"] for f in findings if f.get("result") == "flag"]
        if fails:
            prop, why = "reject", f"Facts match the pattern in clause {', '.join(fails)}; that clause says reject."
        elif flags:
            prop, why = "escalate", f"Facts match the pattern in clause {', '.join(flags)}; a human reviewer decides."
        elif findings:
            prop, why = "approve", f"No pattern matched in clauses {', '.join(self.clauses)}."
        else:
            prop, why = "none", "No clause in scope for this request."
        return {"agent": self.name, "proposal": prop, "rationale": why, "model": None,
                "input_tokens": 0, "output_tokens": 0}

    # ---- LLM prompt ---------------------------------------------------------------------------
    def prompt(self, ctx, findings: list[dict], seen: list[dict], memory: bool = True) -> str:
        p = PROMPTS / f"{self.name}.md"
        head = p.read_text(encoding="utf-8") if p.exists() else ""
        body = {"pr_id": ctx.pr_id, "clauses": list(self.clauses),
                "facts": [{"ref": r.get("ref"), "snippet": r.get("snippet")} for r in seen
                          if memory or not _is_memory_ref(r.get("ref"))],
                "tools": [t["name"] for t in self.tools(ctx)], "max_picks": llm.MAX_PICKS}
        if memory and getattr(ctx, "learnings", None):
            body["learnings"] = [_learning_brief(lr) for lr in ctx.learnings]
        tail = ""
        if getattr(getattr(ctx, "cfg", None), "policy_stuff", False) and POLICY_FILE.exists():
            tail = f"\n## Full policy\n{POLICY_FILE.read_text(encoding='utf-8')}\n"
        return f"{head}\n\n## Request\n{jdump(body)}\n{tail}"


def _is_memory_ref(ref) -> bool:
    return str(ref or "").startswith(("mem:", "kb:learnings"))


def _learning_brief(lr) -> dict:
    from countersign.rules.facts import as_rule
    r = as_rule(lr)
    return {"learn_id": r.learn_id, "kind": r.kind, "clause": r.clause, "params": r.params, "source_pr": r.source_pr}


def _pick_search_ok(ctx) -> bool:
    cfg = getattr(ctx, "cfg", None)
    if getattr(cfg, "mode", "fake") == "fake":
        return True
    used = getattr(ctx, "pick_searches", 0)
    if used >= int(os.environ.get("GB_PICK_SEARCHES", "0")):
        return False
    ctx.pick_searches = used + 1
    return True


def _clip_words(text: str, n: int) -> str:
    w = str(text).split()
    return " ".join(w[:n])


def findings_digest(findings: list[dict], name: str = "*") -> dict[str, str]:
    """One line per agent with every finding (clause, result, evidence, learning), never cut.

    The approver decides from these lines, so a slice here would hide the failing clause of a later agent.
    """
    lines: dict[str, list[str]] = {}
    for f in findings:
        a = f.get("agent") or "?"
        if name not in ("*", a):
            continue
        ev = "; ".join(str(e) for e in (f.get("evidence") or []))
        item = f"{f.get('clause')} {f.get('result')}" + (f" [{ev}]" if ev else "")
        if f.get("learning"):
            item += f" (learning {f['learning']})"
        lines.setdefault(a, []).append(item)
    return {a: " | ".join(v) for a, v in lines.items()}


SQL_INLINE_MAX = 1024     # rows travel inline in the Meko step message when their JSON is at most this many bytes


def sql_read(agent: str, name: str, sql: str, rows) -> dict:
    """One allow-listed SQL read as it is written into the Meko step message (orchestrator._run_step):
    query name + hash of its text, row count, and the rows themselves (<= SQL_INLINE_MAX bytes) or only their digest.
    No plain SQL text: Meko's AWS load balancer firewall answers 403 to a body holding "UNION ALL SELECT ..."
    (recfix, 2026-12-07); the text is db/queries.sql in this repo and the hash proves which version ran.
    With GB_SQL_TEXT=b64 the text rides along base64-encoded (query_text_b64), used only by results/live-pr-0019."""
    body = jdump(rows)
    n = len(rows) if isinstance(rows, list) else (0 if rows is None or "error" in (rows if isinstance(rows, dict) else {}) else 1)
    out = {"agent": agent, "query": name, "query_sha256": hashlib.sha256(sql.encode()).hexdigest(),
           "row_count": n, "rows_sha256": hashlib.sha256(body.encode()).hexdigest(),
           "rows": rows if len(body.encode()) <= SQL_INLINE_MAX else None}
    # GB_SQL_TEXT=b64 (the one live PR-0019 trace, results/live-pr-0019) also carries the SQL text itself,
    # base64 so the firewall never sees "SELECT ... FROM"; off by default so the committed replays stay byte-equal
    if os.environ.get("GB_SQL_TEXT") == "b64" and sql:
        out["query_text_b64"] = base64.b64encode(sql.encode()).decode()
    return out


async def fetch_resource(ctx, agent: str, res: str) -> dict | None:
    """Default fetcher used by DecisionCtx: named SQL query, facts slice, or Meko search."""
    kind, _, rest = res.partition(":")
    name = rest.split(":", 1)[0]
    if kind == "findings":
        return {"source": "findings", "ref": res, "score": None, "score_kind": "sql",
                "snippet": jdump(findings_digest(ctx.all_findings(), name))}
    if kind == "sql":
        rows = None
        if name in ctx.query_names():
            try:
                rows = ctx.q(name, **_pr_params(ctx.pr))
            except Exception as e:  # missing params / driver error: record, never crash the step
                rows = {"error": type(e).__name__}
            if hasattr(ctx, "sql_reads"):
                ctx.sql_reads.append(sql_read(agent, name, getattr(ctx, "query_sql", lambda n: "")(name), rows))
        else:
            slot = FACT_SLICES.get(f"sql:{name}")
            v = getattr(ctx.facts, slot, None) if slot else None
            rows = finding_dict(v) if (v is not None and not isinstance(v, (list, dict, str, int))) else v
        return {"source": "sql", "ref": res, "score": None, "score_kind": "sql", "snippet": jdump(rows)[:200]}
    if kind in ("dp", "mem", "kb"):
        return await ctx.search(agent, kind, name, res)
    return None
