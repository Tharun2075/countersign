"""WP3 orchestrator tests: T3, T4, T8, T10, N4, N7, N8, N9.

WP1 (facts), WP2 (CHECKS, decide) and Meko are stubbed here with the SHARED-NAMES signatures:
the stub rules reproduce data/expected.json so the tests check the orchestrator, not the rules.
No network, no Meko, no LLM: llm runs off or in replay from a temporary fixture.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from db import seed
from countersign import llm, orchestrator as orch
from countersign.config import Config

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {r["pr_id"]: r for r in json.loads((ROOT / "data" / "expected.json").read_text())["requests"]}


# ---- stubs -------------------------------------------------------------------------------------
class FakeMeko:
    """In-memory stand-in for the Meko client: same tool names and argument shapes as the spike."""

    def __init__(self):
        self.convs: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.n = 0

    def _id(self, p):
        self.n += 1
        return f"{p}-{self.n:04d}"

    async def call(self, tool, args):
        self.calls.append((tool, args))
        if tool == "conversation_create":
            cid = self._id("conv")
            self.convs[cid] = {"id": cid, "metadata": args["metadata"], "messages": []}
            return {"id": cid}
        if tool == "conversation_add_message":
            assert args["agent_id"] == "orchestrator"
            mid = self._id("msg")
            self.convs[args["conversation_id"]]["messages"].append({"id": mid, **args})
            return {"id": mid}
        if tool == "conversation_get":
            return {"messages": list(self.convs[args["conversation_id"]]["messages"])}
        if tool == "conversation_list":
            # Meko returns metadata as a Python repr string (PITFALLS-meko)
            return {"conversations": [{"id": c["id"], "metadata": repr(json.loads(c["metadata"]))}
                                      for c in self.convs.values()], "has_more": False}
        if tool in ("datapack_search", "memory_search", "knowledgebase_search"):
            return {"results": [{"content": f"{args['query']} snippet", "score": 0.5}]}
        return {"ok": True}

    def tools(self):
        return [t for t, _ in self.calls]


def _facts(conn, pr_id, learnings):
    cur = conn.cursor()
    cur.execute("SELECT * FROM purchase_requests WHERE pr_id = ?", (pr_id,))
    pr = dict(cur.fetchone())
    return SimpleNamespace(pr=pr, lines=[], requester=None, vendor=None, vendor_events=[], budget=None,
                           window_prs=[], links=[], active_learnings=list(learnings), as_of=pr["submitted_at"][:10])


def _check(clause):
    def fn(facts):
        exp = EXPECTED[facts.pr["pr_id"]]
        result = "pass"
        if clause in exp["deciding_clauses"]:
            result = {"reject": "fail", "escalate": "flag"}.get(exp["expected_outcome"], "pass")
        return SimpleNamespace(clause=clause, result=result, agent=None, text_ref=f"policy/{clause}",
                               evidence=[facts.pr["pr_id"], "L" if facts.active_learnings else "noL"])
    return fn


def _decide(findings):
    pr_id, with_l = findings[0].evidence[0], findings[0].evidence[1] == "L"
    exp = EXPECTED[pr_id]
    out = exp["expected_outcome"] if with_l or not exp["expected_without_learning"] else exp["expected_without_learning"]
    return out, exp["escalate_to"] if out == "escalate" else None, sorted(exp["deciding_clauses"])


async def _learnings(m, as_of):
    return [{"learn_id": "L-0001"}]


@pytest.fixture
def env(tmp_path, monkeypatch):
    all_clauses = {c for a in orch.AGENTS.values() for c in a.clauses}
    monkeypatch.setattr(orch.hooks, "build_facts", _facts)
    monkeypatch.setattr(orch.hooks, "checks", lambda: {c: _check(c) for c in all_clauses})
    monkeypatch.setattr(orch.hooks, "decide", _decide)
    monkeypatch.setattr(orch.hooks, "active_learnings", _learnings)
    llm.configure("off")
    conn = seed.connect_sqlite()
    seed.load_all(conn, "qmark")
    yield SimpleNamespace(conn=conn, tmp=tmp_path)
    llm.configure(None)
    conn.close()


def cfg(out, **kw):
    base = dict(mode="fake", out=Path(out), db_url="sqlite://", quota_file=Path(out) / "q.jsonl", quota_phase=None,
                llm="off", crash_after=None, fixtures=ROOT / "fixtures" / "meko", scenario="demo")
    base.update(kw)
    return Config(**base)


def run(coro):
    return asyncio.run(coro)


def card(out, pr_id):
    return json.loads((Path(out) / "cards" / f"{pr_id}.json").read_text())


# ---- T3 / T4 / N4 ---------------------------------------------------------------------------------
def test_t3_run_all_matches_expected(env):
    c = cfg(env.tmp / "a")
    cards = run(orch.run_all(c, env.conn, FakeMeko()))
    assert len(cards) == 40
    got = {k["pr_id"]: k for k in cards}
    for pr_id, exp in EXPECTED.items():
        assert got[pr_id]["outcome"] == exp["expected_outcome"], pr_id
        assert got[pr_id]["verifier"]["outcome"] == exp["expected_outcome"]
    outs = [k["outcome"] for k in cards]
    assert outs.count("approve") >= 1 and outs.count("reject") >= 1 and outs.count("escalate") >= 5
    log = (c.out / "run.log").read_text().splitlines()
    assert {ln.split()[2] for ln in log} == set(orch.STEPS)
    # off mode: template proposals agree with the verifier, no disagreement line
    assert all(k["disagreement"] is None for k in cards)


def test_t4_every_card_has_conversation_and_five_messages(env):
    c = cfg(env.tmp / "a")
    m = FakeMeko()
    run(orch.run_all(c, env.conn, m))
    for p in (c.out / "cards").glob("PR-*.json"):
        k = json.loads(p.read_text())
        assert k["meko"]["conversation_id"]
        assert len(k["meko"]["message_ids"]) == 5
        assert len(m.convs[k["meko"]["conversation_id"]]["messages"]) == 5
    assert m.tools().count("artifact_put") == 40


def test_n4_cards_byte_equal(env):
    a, b = cfg(env.tmp / "a"), cfg(env.tmp / "b")
    run(orch.run_all(a, env.conn, FakeMeko()))
    run(orch.run_all(b, env.conn, FakeMeko()))
    for p in sorted((a.out / "cards").glob("*.json")):
        assert p.read_bytes() == (b.out / "cards" / p.name).read_bytes(), p.name


# ---- T8 / N7 / N9: allow-list (clause 3.7) -----------------------------------------------------------
def test_t8_probe_access_denied_and_recorded(env):
    c = cfg(env.tmp / "a")
    assert run(orch.probe_access(c, env.conn, FakeMeko())) == 0
    k = card(c.out, "PR-0019")
    own = _facts(env.conn, "PR-0019", []).pr["cost_centre_id"]
    d = k["denials"][0]
    assert d["agent"] == "intake" and d["rule"] == "3.7"
    assert d["asked_for"].startswith("dp:gb-budget:") and not d["asked_for"].endswith(own)
    intake = next(s for s in k["steps"] if s["step"] == "intake")
    assert intake["denied"] == [d]
    assert k["outcome"] == EXPECTED["PR-0019"]["expected_outcome"]


def test_n7_approver_no_raw_db(env):
    c = cfg(env.tmp / "a")
    k = run(orch.decide_pr(c, env.conn, FakeMeko(), "PR-0007", learnings=[],
                           probe_picks={"approver": ["sql:vendor_recent_events"]}))
    d = k["denials"]
    assert d == [{"agent": "approver", "asked_for": "sql:vendor_recent_events", "rule": "3.7", "at": d[0]["at"]}]
    appr = next(s for s in k["steps"] if s["step"] == "approver")
    assert appr["denied"] == d and "sql:vendor_recent_events" not in appr["inputs_ref"]


def _fixture(tmp, lines):
    p = tmp / "llm.jsonl"
    p.write_text("".join(json.dumps(ln) + "\n" for ln in lines))
    return p


def _line(agent, pr_id, proposal, picks=(), rationale="facts match the pattern"):
    return {"agent": agent, "model": "claude-haiku-5-5", "prompt_sha256": None, "match": f'"{pr_id}"',
            "json": {"picks": list(picks), "findings": [], "proposal": proposal, "rationale": rationale},
            "input_tokens": 100, "output_tokens": 20}


def test_n9_llm_pick_outside_allow_list_refused(env):
    pr_id = "PR-0001"
    llm.configure("replay", _fixture(env.tmp, [
        _line("intake", pr_id, "approve", picks=["sql:vendor_recent_events", "sql:purchase_request"]),
        *[_line(a, pr_id, "approve") for a in ("policy", "budget", "vendor_risk", "approver")]]))
    k = run(orch.decide_pr(cfg(env.tmp / "a", llm="replay"), env.conn, FakeMeko(), pr_id, learnings=[]))
    assert [d["asked_for"] for d in k["denials"]] == ["sql:vendor_recent_events"]
    intake = next(s for s in k["steps"] if s["step"] == "intake")
    assert "sql:purchase_request" in intake["inputs_ref"] and "sql:vendor_recent_events" not in intake["inputs_ref"]


def test_n8_llm_replay_proposals_and_disagreement(env):
    rej = next(p for p, e in EXPECTED.items() if e["expected_outcome"] == "reject")
    ok = next(p for p, e in EXPECTED.items() if e["expected_outcome"] == "approve")
    lines = [_line(a, ok, "approve") for a in orch.STEPS]
    lines += [_line(a, rej, "approve" if a == "approver" else "reject") for a in orch.STEPS]   # forced disagreement
    llm.configure("replay", _fixture(env.tmp, lines))
    m = FakeMeko()
    c = cfg(env.tmp / "a", llm="replay")
    k_ok = run(orch.decide_pr(c, env.conn, m, ok, learnings=[]))
    assert [p["agent"] for p in k_ok["agent_proposals"]] == list(orch.STEPS)
    assert all(p["model"] for p in k_ok["agent_proposals"])
    assert k_ok["verifier"] == {"outcome": "approve", "deciding_clauses": sorted(EXPECTED[ok]["deciding_clauses"]),
                                "agrees_with_approver": True}
    assert k_ok["disagreement"] is None and k_ok["llm"]["used"] is True
    assert "track_token_usage" in m.tools()

    k_rej = run(orch.decide_pr(c, env.conn, m, rej, learnings=[]))
    assert k_rej["outcome"] == "reject"                      # the verifier decides, never the agent
    assert k_rej["verifier"]["agrees_with_approver"] is False
    assert k_rej["disagreement"].startswith("Approver agent proposed approve; verifier decided reject under clause ")
    for word in ("attempted", "intended", "tried"):
        assert word not in json.dumps(k_rej).lower()


# ---- T10: crash after a step, resume from the checkpoint -----------------------------------------------
def test_t10_crash_and_resume(env, monkeypatch):
    def fake_exit(code):
        raise SystemExit(code)

    monkeypatch.setattr(os, "_exit", fake_exit)
    m = FakeMeko()
    with pytest.raises(SystemExit) as e:
        run(orch.decide_pr(cfg(env.tmp / "a", crash_after="budget"), env.conn, m, "PR-0031",
                           learnings=run(_learnings(m, "2026-09-01"))))
    assert e.value.code == 137
    (cid, conv), = m.convs.items()
    assert len(conv["messages"]) == 3
    assert not (env.tmp / "a" / "cards" / "PR-0031.json").exists()

    k = run(orch.resume(cfg(env.tmp / "a"), env.conn, m, "PR-0031"))
    assert len(m.convs[cid]["messages"]) == 5
    assert k["resume"]["resumed_from"] == "budget"
    assert k["meko"]["conversation_id"] == cid and len(k["meko"]["message_ids"]) == 5
    assert [s["step"] for s in k["steps"]] == list(orch.STEPS)
    assert k["outcome"] == "escalate" and set(k["deciding_clauses"]) == {"4.3", "7.6", "8.2"}


def test_t10_resume_skips_older_runs_in_reused_conversation(env, monkeypatch):
    """Live Meko reuses the conversation (run_id=pr_id): stale checkpoints of an earlier run sit first."""
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))
    m = FakeMeko()
    with pytest.raises(SystemExit):
        run(orch.decide_pr(cfg(env.tmp / "a", crash_after="budget"), env.conn, m, "PR-0031",
                           learnings=run(_learnings(m, "2026-09-01"))))
    (cid, conv), = m.convs.items()
    stale = []
    for i, msg in enumerate(copy.deepcopy(conv["messages"])):
        md = orch._meta(msg["metadata"])
        md["record"]["checkpoint"]["facts_sha256"] = "0" * 64     # an earlier run with other facts
        msg["metadata"] = md if isinstance(conv["messages"][i]["metadata"], dict) else json.dumps(md)
        msg["created_at"], msg["message_id"] = f"2026-12-01T00:00:{i:02d}Z", f"old-{i}"
        stale.append(msg)
    conv["messages"][:0] = stale
    k = run(orch.resume(cfg(env.tmp / "a"), env.conn, m, "PR-0031"))
    assert k["resume"]["resumed_from"] == "budget"
    assert [s["step"] for s in k["steps"]] == list(orch.STEPS)
    assert not any(str(i).startswith("old-") for i in k["meko"]["message_ids"])


def test_t10_resume_refuses_changed_facts(env, monkeypatch):
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))
    m = FakeMeko()
    with pytest.raises(SystemExit):
        run(orch.decide_pr(cfg(env.tmp / "a", crash_after="intake"), env.conn, m, "PR-0031", learnings=[]))
    with pytest.raises(RuntimeError, match="facts changed"):
        run(orch.resume(cfg(env.tmp / "a"), env.conn, m, "PR-0031"))   # resume loads L-0001: facts differ
