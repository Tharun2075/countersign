"""Orchestrator: runs the five agents per purchase request, one Meko message per step, with a
checkpoint in every message so a killed run resumes after the last finished step.

Outcomes always come from the deterministic verifier (rules.precedence.decide over the rule
findings); agent proposals are recorded next to it and a disagreement is shown, never applied.
WP1/WP2/WP4/WP5 functions are reached through `hooks` (lazy imports) so tests can stub them.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import asyncio
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from countersign import llm
from countersign.agents.approver import Approver
from countersign.agents.base import DATAPACKS, fetch_resource, finding_dict, jdump
from countersign.agents.budget import Budget
from countersign.agents.intake import Intake
from countersign.agents.policy import Policy
from countersign.agents.vendor_risk import VendorRisk
from countersign import recorded

STEPS = ("intake", "policy", "budget", "vendor_risk", "approver")
AGENTS = {a.name: a for a in (Intake(), Policy(), Budget(), VendorRisk(), Approver())}
AGENT_ID = "orchestrator"          # Meko binds agent_id to the conversation creator (agent_id_mismatch otherwise)


def agent_id(name: str) -> str:
    """Meko agent_id of one agent. Searches, learning writes and step metadata carry it; the decision
    conversation stays owned by AGENT_ID because Meko refuses add_message from another agent_id
    (PITFALLS-meko.md). agent_id only labels data in Meko; access rules are enforced by agents/allow.py."""
    return f"gb-{name}" if name in AGENTS else AGENT_ID
STEP_DATAPACK = {"intake": "gb-policy", "policy": "gb-policy", "budget": "gb-budget",
                 "vendor_risk": "gb-vendor-risk", "approver": "gb-policy"}
DATAPACK_IDS = {"gb-policy": "7a22eabe-af40-47c5-8389-fd042bc0c4f2",
                "gb-vendor-risk": "6fac5966-b09c-47a1-b7ce-7e531fb97d84",
                "gb-budget": "f6c0f7dc-3baf-4502-a8e5-b3c8a7305406"}
SEARCH_TOOL = {"dp": ("datapack_search", "datapack"), "mem": ("memory_search", "memory"),
               "kb": ("knowledgebase_search", "learning-kb")}
EXIT_CRASH = 137


# ---- hooks: other WPs' functions, imported late ---------------------------------------------
def _build_facts(conn, pr_id, learnings):
    from countersign.rules import facts
    return facts.build(conn, pr_id, learnings)


def _checks():
    from countersign.rules import clauses
    return clauses.CHECKS


def _decide(findings):
    from countersign.rules import precedence
    return precedence.decide(findings)


def _build_card(ctx, steps, outcome, escalate_to, clauses, counterfactual):
    try:
        from countersign import card
    except ImportError:
        return fallback_card(ctx, steps, outcome, escalate_to, clauses, counterfactual)
    return card.build_card(ctx, steps, outcome, escalate_to, clauses, counterfactual)


def _write_card(out, card_):
    try:
        from countersign import card
    except ImportError:
        out = Path(out) / "cards"
        out.mkdir(parents=True, exist_ok=True)
        p = out / f"{card_['pr_id']}{_suffix(card_)}.json"
        p.write_text(json.dumps(card_, sort_keys=True, indent=2, ensure_ascii=False, default=str) + "\n",
                     encoding="utf-8")
        return p
    return card.write_card(out, card_)


def _audit_append(out, kind, actor, pr_id, payload):
    try:
        from countersign import audit
    except ImportError:
        return {}
    return audit.append(out, kind, actor, pr_id, payload)


async def _active_learnings(m, as_of):
    try:
        from countersign import learn
    except ImportError:
        return []
    return await learn.active_learnings(m, as_of)


async def _wait_messages(m, conversation_id, n, tries=8, sleep_s=10):
    try:
        from countersign.meko import lag
        return await lag.wait_messages(m, conversation_id, n, tries=tries, sleep_s=sleep_s)
    except ImportError:
        r = await m.call("conversation_get", {"conversation_id": conversation_id})
        return list(r.get("messages") or [])


async def _export_trace(m, out, conversation_id, **kw):
    from countersign import traces
    return await traces.export_trace(m, out, conversation_id, **kw)


def _query(conn, name, **params):
    try:
        from countersign import db
        return db.q(conn, name, **params)
    except ImportError:
        from db import seed
        return seed.run_query(conn, name, params)


def _query_names():
    from db import seed
    return frozenset(seed.load_queries())


def _pr_ids(conn):
    cur = conn.cursor()
    cur.execute("SELECT pr_id, submitted_at FROM purchase_requests")
    rows = [tuple(r) for r in cur.fetchall()]
    return [r[0] for r in sorted(rows, key=lambda r: (str(r[1]), r[0]))]


hooks = SimpleNamespace(build_facts=_build_facts, checks=_checks, decide=_decide, build_card=_build_card,
                        write_card=_write_card, audit_append=_audit_append,
                        active_learnings=_active_learnings, wait_messages=_wait_messages,
                        query=_query, query_names=_query_names, pr_ids=_pr_ids, export_trace=_export_trace)


# ---- per-decision context ------------------------------------------------------------------
class DecisionCtx:
    def __init__(self, cfg, conn, m, pr_id, facts, learnings, *, probe_picks=None, clock_base=0):
        self.cfg, self.conn, self.m, self.pr_id = cfg, conn, m, pr_id
        self.facts, self.learnings = facts, list(learnings or [])
        pr = getattr(facts, "pr", None) or {}
        self.pr = dict(pr) if not isinstance(pr, dict) else pr
        self.retrievals: list[dict] = [dict(h, agent="policy") for h in getattr(m, "context_hits", None) or []]
        self.denials: list[dict] = []
        self.proposals: list[dict] = []
        self.steps: list[dict] = []
        self.probe_picks = dict(probe_picks or {})
        self.conversation_id: str | None = None
        self.message_ids: list[str] = []
        self.datapacks_used: set[str] = set()
        self.sql_reads: list[dict] = []             # allow-listed SQL reads, written into the step message
        self._raw: list = []                        # Finding objects as returned by CHECKS
        self.agent_findings: dict[str, dict] = {}   # agent -> {"after": [...], "before": [...]} own checks
        self.policy_memory: list[dict] = []         # policy's own Meko memory_search hits (agents/policy.py)
        self._facts_no_memory = None
        self._tick = clock_base

    def now(self) -> str:
        """Deterministic in fake/replay (N4 byte-equal cards); wall clock otherwise."""
        self._tick += 1
        if self.cfg.mode in ("fake", "replay", "record"):
            day = str(self.pr.get("submitted_at", "2026-01-01"))[:10]
            return f"{day}T09:{self._tick // 60:02d}:{self._tick % 60:02d}Z"
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def rule_findings(self, clauses, *, agent) -> list:
        checks = hooks.checks()
        out = []
        for c in clauses:
            fn = checks.get(c)
            if fn is None:
                continue
            f = fn(self.facts)
            if isinstance(f, dict):
                f.setdefault("agent", agent)
            elif hasattr(f, "agent") and not getattr(f, "agent", None):
                try:
                    f.agent = agent
                except AttributeError:
                    pass
            out.append(f)
        self._raw.extend(out)
        return out

    def agent_checks(self, clauses, *, memory: bool = True) -> list:
        """An agent's own clause checks on the request facts, with the retrieved learnings (memory=True)
        or with none (memory=False, the before-memory run). Kept apart from the verifier's findings."""
        if memory:
            facts = self.facts
        else:
            if self._facts_no_memory is None:
                self._facts_no_memory = (hooks.build_facts(self.conn, self.pr_id, [])
                                         if self.learnings else self.facts)
            facts = self._facts_no_memory
        checks = hooks.checks()
        return [checks[c](facts) for c in clauses if c in checks]

    def all_findings(self) -> list[dict]:
        return [finding_dict(f) for f in self._raw]

    def verify(self):
        return hooks.decide(list(self._raw))

    def query_names(self):
        return hooks.query_names()

    def q(self, name, **params):
        return hooks.query(self.conn, name, **params)

    def query_sql(self, name) -> str:
        """The SQL text of a named query (db/queries), recorded with each read (WP9a step 3)."""
        try:
            from db import seed
            v = seed.load_queries().get(name)
        except Exception:
            return ""
        return v[0] if isinstance(v, (tuple, list)) else str(v or "")

    async def fetch(self, agent, res):
        return await fetch_resource(self, agent, res)

    async def search(self, agent, kind, name, res) -> dict:
        tool, source = SEARCH_TOOL[kind]
        args = {"query": f"{self.pr_id} {agent} {name}", "agent_id": agent_id(agent), "limit": 3}
        if kind == "dp":
            self.datapacks_used.add(DATAPACKS.get(f"dp:{name}", name))
            args["datapack_id"] = datapack_id(self.cfg, DATAPACKS.get(f"dp:{name}", name))
        if self.conversation_id:
            args["conversation_id"] = self.conversation_id
        try:
            r = await self.m.call(tool, args)
        except Exception as e:      # a failed search is recorded, never fatal for the step
            return {"source": source, "ref": res, "score": None, "score_kind": "none",
                    "snippet": f"search failed: {type(e).__name__}"}
        hits = r.get("results") or r.get("memories") or r.get("documents") or []
        top = hits[0] if hits else {}
        score = top.get("score") if isinstance(top, dict) else None
        text = top.get("content") or top.get("text") or top.get("snippet") or "" if isinstance(top, dict) else str(top)
        return {"source": source, "ref": res, "score": score, "score_kind": "similarity" if score is not None else "none",
                "snippet": str(text)[:200]}


def datapack_id(cfg, name: str) -> str:
    p = Path(getattr(cfg, "fixtures", "fixtures/meko")) / "ids.json"
    try:
        ids = json.loads(p.read_text(encoding="utf-8")).get("datapacks", {})
    except (OSError, ValueError):
        ids = {}
    v = ids.get(name) or DATAPACK_IDS.get(name)
    if v is None:
        # No silent fallback to gb-policy (LIMITS g): gb-budget is created by `make setup-live`
        # and its id lives in fixtures/meko/ids.json; fake mode has its own stand-in id.
        if getattr(cfg, "mode", "") == "fake":
            return f"fake-{name}"
        raise KeyError(f"no datapack id for {name}. Fix: run `make setup-live` so fixtures/meko/ids.json lists {name}")
    return v["id"] if isinstance(v, dict) else v


def facts_sha(facts) -> str:
    body = facts.__dict__ if hasattr(facts, "__dict__") else facts
    return hashlib.sha256(jdump(body).encode()).hexdigest()


def _meta(obj) -> dict:
    """conversation metadata comes back as JSON or as a Python repr string (PITFALLS-meko)."""
    if isinstance(obj, dict):
        return obj
    if not obj:
        return {}
    try:
        return json.loads(obj)
    except (TypeError, ValueError):
        try:
            v = ast.literal_eval(obj)
            return v if isinstance(v, dict) else {}
        except (ValueError, SyntaxError):
            return {}


def _suffix(card_) -> str:
    return f".r{card_.get('reopen_n', 1)}" if card_.get("supersedes") else ""


def _log(cfg, line: str) -> None:
    out = Path(cfg.out)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "run.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def _step_outcome(ctx, name) -> str:
    for p in reversed(ctx.proposals):
        if p.get("agent") == name:
            return p.get("proposal", "none")
    return "none"


# ---- one step ------------------------------------------------------------------------------
async def _run_step(ctx, name: str) -> dict:
    cfg = ctx.cfg
    agent = AGENTS[name]
    n_sql = len(ctx.sql_reads)
    rec = await agent.act(ctx)
    sql_reads = ctx.sql_reads[n_sql:]
    i = STEPS.index(name)
    rec["checkpoint"] = {"done": name, "next": STEPS[i + 1] if i + 1 < len(STEPS) else None,
                         "facts_sha256": facts_sha(ctx.facts)}
    prop = ctx.proposals[-1] if ctx.proposals else {}
    pack = STEP_DATAPACK[name]
    ctx.datapacks_used.add(pack)
    r = await ctx.m.call("conversation_add_message", {
        # a conversation lives in the datapack it was created in (gb-policy); another id gives not_found
        # (live Meko, 2026-12-07). The step's own pack is used for its searches and kept in metadata.
        "conversation_id": ctx.conversation_id, "datapack_id": datapack_id(cfg, "gb-policy"), "agent_id": AGENT_ID,
        "input": f"{ctx.pr_id} step {name}: reads {', '.join(rec['inputs_ref']) or 'none'}",
        "output": f"{name} proposes {prop.get('proposal', 'none')}",
        "reasoning": prop.get("rationale", ""),
        "plan": list(STEPS[i + 1:]),
        "metadata": jdump({"pr_id": ctx.pr_id, "step": name, "agent": name, "agent_id": agent_id(name), "datapack": pack, "findings": rec.get("findings") or [],
                           "denied": rec.get("denied") or [], "record": rec, "proposal": prop,
                           "sql_reads": sql_reads}),
    })
    rec["message_id"] = r.get("id") or r.get("message_id")
    if name == "policy":
        # policy's own memory_search hits go on the step record (card steps, audit log), not into the Meko
        # message: its args are in the recorded replay stream and re-recording them costs live turns.
        rec["policy_memory_search"] = list(ctx.policy_memory)
    # the proposal cites the Meko message that holds the SQL it was built from (query hash + rows/digest)
    if prop and sql_reads:
        prop["sql_cites"] = [{"query": s["query"], "query_sha256": s["query_sha256"], "row_count": s["row_count"],
                              "meko_message_id": rec["message_id"]} for s in sql_reads]
    rec["agent_id"] = agent_id(name)
    ctx.message_ids.append(rec["message_id"])
    tokens = int(prop.get("input_tokens", 0)) + int(prop.get("output_tokens", 0))
    if tokens:
        await ctx.m.call("track_token_usage", {"conversation_id": ctx.conversation_id, "name": f"{name}-llm",
                                               "model": prop.get("model"), "input_tokens": prop.get("input_tokens", 0),
                                               "output_tokens": prop.get("output_tokens", 0)})
    ctx.steps.append(rec)
    hooks.audit_append(cfg.out, "step", name, ctx.pr_id, rec)
    for d in rec["denied"]:
        hooks.audit_append(cfg.out, "denial", name, ctx.pr_id, d)
    _log(cfg, f"{rec['ended_at']} {ctx.pr_id} {name} {name} {_step_outcome(ctx, name)}")
    if cfg.crash_after == name:
        os._exit(EXIT_CRASH)            # T10: simulated kill right after the checkpoint is stored
    return rec


async def _new_ctx(cfg, conn, m, pr_id, learnings, **kw):
    facts = hooks.build_facts(conn, pr_id, learnings)
    return DecisionCtx(cfg, conn, m, pr_id, facts, learnings, **kw)


async def _open_conversation(ctx, reopen_of):
    meta = {"pr_id": ctx.pr_id, "app": recorded.RECORDED_APP, "scenario": ctx.cfg.scenario, "reopen_of": reopen_of}
    r = await ctx.m.call("conversation_create", {
        "agent_id": AGENT_ID, "datapack_id": datapack_id(ctx.cfg, "gb-policy"), "title": f"Decision {ctx.pr_id}",
        "run_id": ctx.pr_id, "session_id": ctx.pr_id, "metadata": jdump(meta)})
    ctx.conversation_id = r.get("id") or r.get("conversation_id")


async def _finish(ctx, *, reopen_of=None, resume_info=None) -> dict:
    cfg = ctx.cfg
    sleep_s = 0 if cfg.mode in ("fake", "replay") else 10
    await hooks.wait_messages(ctx.m, ctx.conversation_id, len(STEPS), tries=8, sleep_s=sleep_s)
    outcome, esc, clauses = ctx.verify()
    clauses = list(clauses)
    if ctx.conn is not None:             # later 6.2/6.3/12.2 windows skip rejected requests (db.set_decided)
        from countersign import db
        db.set_decided(ctx.conn, ctx.pr_id, outcome)
    cf = await counterfactual(ctx)
    card_ = hooks.build_card(ctx, ctx.steps, outcome, esc, clauses, cf)
    if not card_.get("learnings_cited"):
        card_["learnings_cited"] = _cited(ctx, clauses)
    approver = next((p for p in reversed(ctx.proposals) if p.get("agent") == "approver"), {})
    agrees = approver.get("proposal") == outcome
    card_["agent_proposals"] = [{**{k: p.get(k) for k in ("agent", "proposal", "rationale", "model",
                                                          "input_tokens", "output_tokens")},
                                 "agent_id": agent_id(p.get("agent", "")),
                                 **{k: p.get(k) for k in ("proposal_before_memory", "proposal_after_memory",
                                                          "before_memory_basis")},
                                 "learning_ids": p.get("learning_ids") or [],
                                 "sql_cites": p.get("sql_cites") or []} for p in ctx.proposals]
    card_["verifier"] = {"outcome": outcome, "deciding_clauses": clauses, "agrees_with_approver": agrees}
    card_["disagreement"] = None if agrees else (
        f"Approver agent proposed {approver.get('proposal', 'none')}; verifier decided {outcome} "
        f"under clause {', '.join(clauses) or 'none'}")
    card_["denials"] = list(ctx.denials)
    card_.setdefault("retrievals", list(ctx.retrievals))
    card_["steps"] = list(ctx.steps)
    mk = card_.setdefault("meko", {})
    mk.update(mode=("live-recorded" if cfg.mode in ("record", "replay") else cfg.mode), conversation_id=ctx.conversation_id, message_ids=list(ctx.message_ids),
              datapacks=sorted(ctx.datapacks_used))
    mk.setdefault("recorded_on", str(ctx.pr.get("submitted_at", ""))[:10])
    used = llm.mode() != "off"
    card_["llm"] = {"used": used, "model": cfg.llm_model_strong if used else None}
    card_["resume"] = resume_info
    if reopen_of:
        card_["supersedes"] = reopen_of
        card_["status"] = "final"
        card_["reopened_by"] = _reopened_by(ctx, card_)
    mk["artifact_key"] = await _put_artifact(ctx, card_)
    try:
        await _write_trace(ctx, card_, reopen_of)
    except Exception as e:               # the card is the record; a missing trace only thins the audit report
        hooks.audit_append(cfg.out, "trace_error", AGENT_ID, ctx.pr_id, {"error": str(e)[:200]})
    path = hooks.write_card(cfg.out, card_)
    hooks.audit_append(cfg.out, "card", AGENT_ID, ctx.pr_id, {"card": Path(path).name, "outcome": outcome})
    if resume_info:
        hooks.audit_append(cfg.out, "resume", AGENT_ID, ctx.pr_id, resume_info)
    _log(cfg, f"{ctx.now()} {ctx.pr_id} approver final {outcome}")
    return card_


def artifact_body(card_: dict) -> bytes:
    """Bytes stored by artifact_put: the card with meko.artifact_key null (a key cannot hash itself)."""
    from countersign.card import hashed_view
    body = json.loads(jdump(hashed_view(card_)))   # minus policy's memory_search view fields
    body.setdefault("meko", {})["artifact_key"] = None
    return jdump(body).encode()


def artifact_hash(key: str | None) -> str | None:
    """content_hash part of card.meko.artifact_key ("<filename>@sha256:<hex>")."""
    return key.rsplit("@sha256:", 1)[1] if key and "@sha256:" in key else None


async def verify_artifact(m, card_: dict) -> bool:
    """Round-trip: artifact_get(content_hash) returns exactly the card body we stored (LIMITS e)."""
    mk = card_.get("meko") or {}
    h = artifact_hash(mk.get("artifact_key"))
    if not h:
        return False
    body = {k: v for k, v in card_.items() if k != "audit"}  # card.NO_AUDIT, added after the put
    r = await m.call("artifact_get", {"content_hash": h, "conversation_id": mk.get("conversation_id"),
                                      "datapack_id": DATAPACK_IDS["gb-policy"],
                                      "agent_id": AGENT_ID})
    raw = base64.b64decode((r or {}).get("content_base64") or b"")
    return raw == artifact_body(body) and hashlib.sha256(raw).hexdigest() == h


async def _put_artifact(ctx, card_) -> str | None:
    """artifact_put the card; returns "<filename>@sha256:<content_hash>" or None if the copy failed."""
    filename = f"{ctx.pr_id}.json"
    try:
        r = await ctx.m.call("artifact_put", {
            "filename": filename, "content_type": "application/json",
            "content_base64": base64.b64encode(artifact_body(card_)).decode(),
            "conversation_id": ctx.conversation_id, "datapack_id": datapack_id(ctx.cfg, "gb-policy"),
            "agent_id": AGENT_ID})
    except Exception as e:               # the card on disk is the record; artifact copy is best effort
        hooks.audit_append(ctx.cfg.out, "artifact_error", AGENT_ID, ctx.pr_id, {"error": str(e)[:200]})
        return None
    h = r.get("content_hash") or r.get("hash")
    return f"{filename}@sha256:{h}" if h else None


def _reopened_by(ctx, card_) -> str:
    """"revoke:<id>" for each learning the superseded card cited that is no longer active (learn.reopen's rule)."""
    try:
        old = json.loads((Path(ctx.cfg.out) / "cards" / f"{ctx.pr_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "reopen"
    active = {getattr(l, "learn_id", None) or (l.get("learn_id") if isinstance(l, dict) else None) for l in ctx.learnings}
    gone = sorted(c.get("learn_id") for c in old.get("learnings_cited") or [] if c.get("learn_id") not in active)
    return ",".join(f"revoke:{g}" for g in gone) or "reopen"


def _cited(ctx, clauses) -> list[dict]:
    """card.learnings_cited: learnings named by a finding (Finding.learning) on a deciding clause."""
    ids = {f.get("learning") for f in ctx.all_findings() if f.get("clause") in clauses} - {None}
    out = []
    for lr in ctx.learnings:
        lid = getattr(lr, "learn_id", None) or (lr.get("learn_id") if isinstance(lr, dict) else None)
        if lid in ids:
            c = lr.citation() if hasattr(lr, "citation") else {"learn_id": lid, **{
                k: lr.get(k) for k in ("source_override", "source_pr", "decided_by", "memory_id")}}
            hit = next((h for h in getattr(ctx, "policy_memory", None) or [] if h.get("learn_id") == lid), None)
            if hit:     # policy's own memory_search returned this learning (agents/policy.py checked the id)
                c = dict(c, memory_id=c.get("memory_id") or hit["memory_id"], policy_memory_id=hit["memory_id"],
                         found_by="policy's own Meko memory_search", found_by_agent_id=hit["agent_id"])
            out.append(c)
            ids.discard(lid)
    return out + [{"learn_id": i} for i in sorted(ids)]


async def _write_trace(ctx, card_, reopen_of) -> None:
    """out/traces/<conversation_id>.json: the five step messages from Meko plus the verdict (traces.FINAL_KEYS)."""
    meta = {"pr_id": ctx.pr_id, "business_date": str(ctx.pr.get("submitted_at", ""))[:10] or None,
            "outcome": card_.get("outcome"), "deciding_clauses": card_.get("deciding_clauses") or [],
            "escalate_to": card_.get("escalate_to"), "learnings_cited": card_.get("learnings_cited") or [],
            "agent_proposals": card_["agent_proposals"], "verifier": card_["verifier"], "reopen_of": reopen_of}
    await hooks.export_trace(ctx.m, ctx.cfg.out, ctx.conversation_id,
                             delay=0 if ctx.cfg.mode in ("fake", "replay") else 10, final=meta)


async def counterfactual(ctx) -> str:
    """Outcome the verifier gives on the same request with no learnings (card.counterfactual)."""
    if not ctx.learnings:
        return ctx.verify()[0]
    alt = hooks.build_facts(ctx.conn, ctx.pr_id, [])
    checks = hooks.checks()
    fs = []
    for name in STEPS:
        for c in AGENTS[name].clauses:
            if c in checks:
                fs.append(checks[c](alt))
    return hooks.decide(fs)[0]


# ---- public API (SHARED-NAMES) -------------------------------------------------------------
async def decide_pr(cfg, conn, m, pr_id: str, *, learnings, reopen_of: str | None = None,
                    probe_picks: dict | None = None) -> dict:
    ctx = await _new_ctx(cfg, conn, m, pr_id, learnings, probe_picks=probe_picks)
    await _open_conversation(ctx, reopen_of)
    for name in STEPS:
        await _run_step(ctx, name)
    return await _finish(ctx, reopen_of=reopen_of)


async def resume(cfg, conn, m, pr_id: str, *, learnings=None) -> dict:
    """Find the PR's conversation, read the last checkpoint, run only the steps after it."""
    # live conversation_list pages 20 at a time, newest first, and returns metadata=None: match the title too
    convs, offset = [], 0
    for _ in range(10):
        r = await m.call("conversation_list", {"agent_id": AGENT_ID, "datapack_id": datapack_id(cfg, "gb-policy"),
                                               **({"offset": offset} if offset else {})})
        page = r.get("conversations") or []
        convs += [c for c in page if _meta(c.get("metadata")).get("pr_id") == pr_id
                  or c.get("title") == f"Decision {pr_id}"]
        if convs or not r.get("has_more") or not page:
            break
        offset += len(page)
    if not convs:
        raise LookupError(f"no conversation for {pr_id}: run it first")
    conv = max(convs, key=lambda c: c.get("started_at") or "") if any(c.get("started_at") for c in convs) else convs[-1]
    cid = conv.get("id") or conv.get("conversation_id")
    if hasattr(m, "bind_conversation"):
        m.bind_conversation(cid, datapack_id(cfg, "gb-policy"), conv.get("agent_id") or "orchestrator")
    sleep_s = 0 if cfg.mode in ("fake", "replay") else 10
    msgs = await hooks.wait_messages(m, cid, 1, tries=8, sleep_s=sleep_s)
    for _ in range(8):                   # read-after-write lag hides the newest checkpoints: re-read until stable
        again = (await m.call("conversation_get", {"conversation_id": cid, "include_messages": True})).get("messages") or []
        if len(again) <= len(msgs):
            break
        msgs = again
        await asyncio.sleep(sleep_s)
    if learnings is None:
        learnings = await _learnings_for(cfg, conn, m, [pr_id])
    ctx = await _new_ctx(cfg, conn, m, pr_id, learnings, clock_base=100)
    ctx.conversation_id = cid
    done: list[str] = []
    for msg in _last_run(msgs):
        md = _meta(msg.get("metadata"))
        rec = md.get("record")
        if not rec or rec.get("step") not in STEPS or rec["step"] in done:
            continue
        rec["message_id"] = rec.get("message_id") or msg.get("id") or msg.get("message_id")
        if rec["checkpoint"]["facts_sha256"] != facts_sha(ctx.facts):
            raise RuntimeError(f"{pr_id}: facts changed since step {rec['step']}; run decide_pr again")
        ctx.steps.append(rec)
        ctx.message_ids.append(rec["message_id"])
        ctx.denials.extend(rec.get("denied") or [])
        if md.get("proposal"):
            ctx.proposals.append(md["proposal"])
        ctx.rule_findings(AGENTS[rec["step"]].clauses, agent=rec["step"])   # pure over the same facts
        done.append(rec["step"])
    last = max(done, key=STEPS.index) if done else None     # messages may come back newest-first
    for name in STEPS:
        if name not in done:
            await _run_step(ctx, name)
    return await _finish(ctx, resume_info={"resumed_from": last, "at": ctx.now()})


def _last_run(msgs: list) -> list:
    """Checkpoints of the newest run only. Live Meko keys conversation_create on run_id=pr_id, so a PR
    decided again appends to the same conversation; older runs' checkpoints carry other facts."""
    if all(msg.get("created_at") for msg in msgs):
        msgs = sorted(msgs, key=lambda msg: str(msg["created_at"]))
    starts = [i for i, msg in enumerate(msgs)
              if (_meta(msg.get("metadata")).get("record") or {}).get("step") == STEPS[0]]
    return msgs[starts[-1]:] if starts else msgs


async def _learnings_for(cfg, conn, m, pr_ids):
    days = []
    for p in pr_ids:
        try:
            days.append(str(hooks.build_facts(conn, p, []).pr.get("submitted_at", ""))[:10])
        except Exception:
            pass
    as_of = date.fromisoformat(max(days)) if days else date.today()
    return await hooks.active_learnings(m, as_of)


async def run_all(cfg, conn, m, *, pr: str | None = None) -> list[dict]:
    ids = [pr] if pr else hooks.pr_ids(conn)
    if not pr:
        from countersign import db
        db.clear_decided(conn)
    learnings = await _learnings_for(cfg, conn, m, ids)
    return [await decide_pr(cfg, conn, m, p, learnings=learnings) for p in ids]


async def probe_access(cfg, conn, m, pr_id: str = "PR-0019") -> int:
    """T8: Intake asks for the gb-budget docs of another cost centre; the ask is denied (3.7) and recorded."""
    facts = hooks.build_facts(conn, pr_id, [])
    own = (getattr(facts, "pr", None) or {}).get("cost_centre_id")
    cur = conn.cursor()
    cur.execute("SELECT cost_centre_id FROM cost_centres")
    others = sorted(r[0] for r in cur.fetchall() if r[0] != own)
    target = others[0] if others else "CC-OTHER"
    learnings = await _learnings_for(cfg, conn, m, [pr_id])
    card_ = await decide_pr(cfg, conn, m, pr_id, learnings=learnings, probe_picks={"intake": [f"dp:gb-budget:{target}"]})
    return 0 if card_.get("denials") else 1


def fallback_card(ctx, steps, outcome, escalate_to, clauses, counterfactual) -> dict:
    """Minimal gbp.card/1 used until WP5's card.build_card is merged."""
    pr = ctx.pr
    ids = {getattr(l, "learn_id", None) or (l.get("learn_id") if isinstance(l, dict) else None) for l in ctx.learnings}
    cited = sorted({e for f in ctx.all_findings() for e in (f.get("evidence") or []) if isinstance(e, str)} & ids - {None})
    return {"schema": "gbp.card/1", "pr_id": ctx.pr_id, "amount_inr": pr.get("amount_inr"),
            "cost_centre": pr.get("cost_centre_id"), "requester": pr.get("requester_id"),
            "vendor_id": pr.get("vendor_id"), "outcome": outcome, "escalate_to": escalate_to,
            "deciding_clauses": list(clauses),
            "why_plain": (f"Outcome {outcome}: the facts match the pattern in clause {', '.join(clauses)}."
                          if clauses else f"Outcome {outcome}: no clause pattern matched."),
            "learnings_cited": [{"learn_id": c} for c in cited],
            "counterfactual": {"without_learnings": counterfactual},
            "steps": list(steps), "retrievals": list(ctx.retrievals), "denials": list(ctx.denials),
            "meko": {}, "status": "decided", "supersedes": None, "reopened_by": None, "resume": None,
            "human": {"decides_next": escalate_to if outcome == "escalate" else None, "override_id": None},
            "llm": {"used": False, "model": None}, "agent_proposals": [], "verifier": {},
            "audit": {"chain_seq": None, "card_sha256": None}}
