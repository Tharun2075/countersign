"""wp9a: shared quota ledger, per-agent ids, SQL in context, separate datapacks, non-decorative agents."""
from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import pytest

from countersign import config
from countersign.config import Config
from countersign.meko import quota
from countersign.meko.client import Meko
from countersign import orchestrator as orch


def cfg(tmp: Path, mode: str = "fake", phase: str | None = "dev", ledger: Path | None = None) -> Config:
    return Config(mode=mode, out=tmp / "out", db_url="sqlite:///:memory:", quota_file=ledger or tmp / "ledger.jsonl",
                  quota_phase=phase, llm="off", crash_after=None, fixtures=tmp, scenario="t")


class Spy:
    def __init__(self):
        self.calls = []

    async def send(self, tool, args):
        self.calls.append(tool)
        return {"ok": True}


# step 1: shared ledger -------------------------------------------------------------------------------------
def test_quota_path_order(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REPO", tmp_path / "repo")
    none = {"GB_CONFIG_FILE": str(tmp_path / "absent")}
    assert config.quota_path(none) == config.LOCAL_QUOTA
    assert config.quota_path({**none, "GB_HOME": "/h"}) == Path("/h/quota/ledger.jsonl")
    assert config.quota_path({**none, "GB_QUOTA_FILE": "/x/l.jsonl", "GB_HOME": "/h"}) == Path("/x/l.jsonl")
    f = tmp_path / "env"
    f.write_text("# shared\nexport GB_QUOTA_FILE='/shared/ledger.jsonl'\n")
    assert config.quota_path({"GB_CONFIG_FILE": str(f)}) == Path("/shared/ledger.jsonl")
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / ".env.local").write_text("GB_HOME=/b\n")
    assert config.quota_path(none) == Path("/b/quota/ledger.jsonl")


@pytest.mark.parametrize("state", ["missing", "empty", "relative"])
@pytest.mark.parametrize("mode", ["record", "live"])
def test_record_live_refuse_without_shared_ledger(tmp_path, monkeypatch, state, mode):
    led = tmp_path / "ledger.jsonl"
    if state == "empty":
        led.write_text("")
    if state == "relative":
        monkeypatch.chdir(tmp_path)
        Path("ledger.jsonl").write_text(json.dumps({"phase": "dev", "tool": "x", "cost": {"turns": 1}}) + "\n")
        led = Path("ledger.jsonl")
    with pytest.raises(quota.QuotaRefused, match="Fix: set GB_QUOTA_FILE to the shared ledger"):
        Meko(cfg(tmp_path, mode=mode, ledger=led))
    spy = Spy()  # an injected transport skips the start check, but the first charged call still refuses
    with pytest.raises(quota.QuotaRefused, match="Fix: set GB_QUOTA_FILE to the shared ledger"):
        asyncio.run(Meko(cfg(tmp_path, mode=mode, ledger=led), transport=spy).call("memory_add", {"conversation_id": "c"}))
    assert spy.calls == []


def test_record_runs_on_shared_ledger_and_fake_needs_none(tmp_path):
    led = tmp_path / "shared.jsonl"
    led.write_text(json.dumps({"phase": "dev", "tool": "x", "cost": {"turns": 1}}) + "\n")
    spy = Spy()
    asyncio.run(Meko(cfg(tmp_path, mode="record", ledger=led), transport=spy).call("memory_add", {"conversation_id": "c"}))
    assert spy.calls == ["memory_add"] and len(led.read_text().splitlines()) == 2
    Meko(cfg(tmp_path, mode="fake", ledger=tmp_path / "nope.jsonl"))  # fake/replay never need it


# step 2: per-agent agent_id --------------------------------------------------------------------------------
def _decide(tmp: Path, monkeypatch, pr: str = "PR-0005", setup: bool = True):
    from countersign import db, live, orchestrator as orch
    monkeypatch.setenv("GB_LLM", "off")
    c = cfg(tmp)
    c = Config(**{**c.__dict__, "fixtures": tmp / "fx", "quota_phase": None})
    if setup:
        assert live.setup(c) == 0
    conn = db.connect(c.db_url)
    db.seed(conn)
    m = Meko(c)
    calls: list = []
    real = m.call

    async def spy(tool, args=None, **kw):
        calls.append((tool, dict(args or {})))
        return await real(tool, args, **kw)
    m.call = spy

    async def go():
        try:
            return (await orch.run_all(c, conn, m, pr=pr))[0]
        finally:
            await m.close()
    return asyncio.run(go()), calls, c


def test_each_agent_has_its_own_agent_id(tmp_path, monkeypatch):
    from countersign import orchestrator as orch
    card, calls, _ = _decide(tmp_path, monkeypatch)
    ids = {orch.agent_id(n) for n in orch.STEPS}
    assert len(ids) == len(orch.STEPS) and "orchestrator" not in ids
    assert {p["agent_id"] for p in card["agent_proposals"]} == ids
    steps = [json.loads(a["metadata"]) for t, a in calls if t == "conversation_add_message" and "step" in a.get("metadata", "")]
    assert {s["agent_id"] for s in steps} == ids
    # GB_LLM=off agents make no search of their own; call the search path an LLM pick uses
    from types import SimpleNamespace
    got: list = []

    class M:
        async def call(self, tool, args):
            got.append(args["agent_id"])
            return {"results": []}
    ctx = SimpleNamespace(pr_id="PR-0005", cfg=cfg(tmp_path), m=M(), conversation_id=None, datapacks_used=set())
    asyncio.run(orch.DecisionCtx.search(ctx, "vendor_risk", "kb", "policy", "kb:policy"))
    assert got == ["gb-vendor_risk"], "agent searches carry the searching agent's id"
    # the decision conversation stays owned by one id (Meko refuses add_message from another agent_id)
    assert {a["agent_id"] for t, a in calls if t == "conversation_add_message"} == {"orchestrator"}


def test_learning_write_carries_author_agent_id(tmp_path, monkeypatch):
    from countersign import learn
    c = cfg(tmp_path)
    m = Meko(c)
    seen: list = []
    real = m.call

    async def spy(tool, args=None, **kw):
        seen.append((tool, dict(args or {})))
        return await real(tool, args, **kw)
    m.call = spy
    asyncio.run(learn.apply_override(c, m, "OV-01"))
    adds = [a for t, a in seen if t == "memory_add"]
    assert adds and {a["agent_id"] for a in adds} == {learn.AUTHOR_AGENT_ID} != {"orchestrator"}


# ---- step 3: allow-listed SQL reads are written into Meko and cited by the proposal ----------------
def test_sql_reads_written_to_meko_and_cited(tmp_path, monkeypatch):
    import hashlib
    from db import seed
    card, calls, c = _decide(tmp_path, monkeypatch)
    msgs = [(a, json.loads(a["metadata"])) for t, a in calls if t == "conversation_add_message"]
    by_step = {md["step"]: md for _, md in msgs}
    intake = by_step["intake"]["sql_reads"]
    assert {s["query"] for s in intake} == {"purchase_request", "pr_lines", "employee", "cost_centre"}
    for s in intake:
        sql = seed.load_queries()[s["query"]][0]
        assert "sql" not in s and s["query_sha256"] == hashlib.sha256(sql.encode()).hexdigest()
        assert isinstance(s["row_count"], int) and len(s["rows_sha256"]) == 64
        assert s["rows"] is not None or s["row_count"] > 0
    assert any(s["rows"] for s in intake), "small results travel inline"
    props = {p["agent"]: p for p in card["agent_proposals"]}
    for step in ("intake", "policy", "budget", "vendor_risk"):
        cites = props[step]["sql_cites"]
        assert cites, step
        assert {x["meko_message_id"] for x in cites} == {next(st["message_id"] for st in card["steps"] if st["step"] == step)}
        assert {x["query_sha256"] for x in cites} == {s["query_sha256"] for s in by_step[step]["sql_reads"]}
    assert props["approver"]["sql_cites"] == []


def test_sql_read_digest_only_above_inline_limit():
    from countersign.agents.base import sql_read, SQL_INLINE_MAX
    big = [{"x": "a" * 100} for _ in range(SQL_INLINE_MAX // 50)]
    r = sql_read("budget", "budget_remaining", "SELECT 1", big)
    assert r["rows"] is None and r["row_count"] == len(big) and len(r["rows_sha256"]) == 64


# ---- step 4: every datapack has its own id; a missing id fails with a Fix line --------------------
def test_datapacks_are_separate_and_missing_id_fails(tmp_path, monkeypatch):
    import dataclasses
    ids = {k: orch.datapack_id(cfg(tmp_path), k) for k in ("gb-policy", "gb-budget", "gb-vendor-risk")}
    assert len(set(ids.values())) == 3, "no pack shares the gb-policy id"
    live = dataclasses.replace(cfg(tmp_path), mode="live")
    for name in ("gb-budget", "gb-vendor-risk"):
        monkeypatch.delitem(orch.DATAPACK_IDS, name)
        with pytest.raises(KeyError, match="Fix:"):
            orch.datapack_id(live, name)
    got: list = []

    class M:
        async def call(self, tool, args):
            got.append(args["datapack_id"])
            return {"results": []}
    from types import SimpleNamespace
    ctx = SimpleNamespace(pr_id="PR-0005", cfg=cfg(tmp_path), m=M(), conversation_id=None, datapacks_used=set())
    asyncio.run(orch.DecisionCtx.search(ctx, "budget", "dp", "gb-budget", "dp:gb-budget:CC-1"))
    assert got == ["fake-gb-budget"] and got[0] != orch.datapack_id(cfg(tmp_path), "gb-policy")


# step 5: agents are not decorative -------------------------------------------------------------------------
def _l01():
    from countersign.learn import Learning
    return Learning(learn_id="L-01", kind="cluster_rule", clause="6.3",
                    params={"window_days": 14, "threshold_inr": 200000}, source_override="OV-01",
                    source_pr="PR-0012", decided_by="t", created_at="2026-01-01", expires_at="2027-03-08")


def _card(tmp: Path, monkeypatch, pr: str, learnings):
    from countersign import db, orchestrator as orch
    monkeypatch.setenv("GB_LLM", "off")
    c = Config(**{**cfg(tmp).__dict__, "quota_phase": None})
    conn = db.connect(c.db_url)
    db.seed(conn)
    m = Meko(c)

    async def go():
        try:
            return await orch.decide_pr(c, conn, m, pr, learnings=learnings)
        finally:
            await m.close()
    return asyncio.run(go())


def _props(card):
    return {p["agent"]: p for p in card["agent_proposals"]}


def test_learning_changes_agent_proposal_and_card_shows_before_after(tmp_path, monkeypatch):
    with_l = _props(_card(tmp_path / "a", monkeypatch, "PR-0019", [_l01()]))
    without = _props(_card(tmp_path / "b", monkeypatch, "PR-0019", []))
    ap = with_l["approver"]
    assert ap["proposal_after_memory"] == "escalate" and ap["proposal_before_memory"] == "approve"
    assert without["approver"]["proposal"] == "approve"          # a missing learning changes the proposal
    assert "L-01" in ap["learning_ids"] and ap["agent_id"].endswith("approver")
    assert any("L-01" in p["learning_ids"] for a, p in with_l.items() if a != "approver")
    for p in with_l.values():
        assert {"proposal_before_memory", "proposal_after_memory", "learning_ids", "agent_id"} <= set(p)


def test_agent_proposals_do_not_use_verifier(tmp_path, monkeypatch):
    from countersign.agents import approver, base
    state = {"in_agent": False}
    real_act = base.Agent.act

    async def act(self, ctx, *a, **k):
        state["in_agent"] = True
        try:
            return await real_act(self, ctx, *a, **k)
        finally:
            state["in_agent"] = False

    def guard(name):
        real = getattr(orch.DecisionCtx, name)

        def f(self, *a, **k):
            if state["in_agent"] and name == "verify":
                raise AssertionError("agent proposal used the verifier")
            return real(self, *a, **k)
        return f
    monkeypatch.setattr(base.Agent, "act", act)
    monkeypatch.setattr(orch.DecisionCtx, "verify", guard("verify"))
    card = _card(tmp_path, monkeypatch, "PR-0019", [_l01()])
    assert _props(card)["approver"]["proposal"] == "escalate"
    assert "ctx.verify" not in Path(approver.__file__).read_text()


def test_bench_arm_b_same_prompts_no_policy_stuffing(tmp_path, monkeypatch):
    """Run bench._run_arm for arm B (fake Meko, model call stubbed: no LLM spend) and check every prompt."""
    import dataclasses
    from types import SimpleNamespace
    from countersign import bench, llm
    from countersign.agents.base import Agent
    monkeypatch.setenv("GB_LLM", "off")
    prompts: list[str] = []
    monkeypatch.setattr(llm, "mode", lambda: "replay")
    monkeypatch.setattr(llm, "ask", lambda name, prompt, tools, model=None: prompts.append(prompt) or {"json": {}})
    deps = bench._load_deps()
    seen_cfg: list = []
    real_decide = deps.decide_pr

    async def decide(rcfg, *a, **kw):
        seen_cfg.append(rcfg)
        return await real_decide(rcfg, *a, **kw)
    deps.decide_pr = decide
    c = dataclasses.replace(cfg(tmp_path), quota_phase=None)
    exp = {r["pr_id"]: r for r in bench.load_expected()["requests"]}
    res = asyncio.run(bench._run_arm(c, deps, "B", 0, ["PR-0005"], exp, date(2026, 9, 1)))
    assert res["n_prs"] == 1 and seen_cfg and all(rc.policy_stuff is False for rc in seen_cfg)
    assert prompts and not any("## Full policy" in p for p in prompts)
    # control: the marker is what policy stuffing would add, so its absence above is meaningful
    stuffed = Agent().prompt(SimpleNamespace(pr_id="PR-0005", cfg=SimpleNamespace(policy_stuff=True)), [], [])
    assert "## Full policy" in stuffed


# ---- recfix: Meko's firewall 403s SQL text; no request may carry it, and a live HTTP error says what it was ----
def test_no_meko_payload_carries_sql_text(tmp_path, monkeypatch):
    from countersign.meko.guard import SQL_TEXT, _strings
    card, calls, c = _decide(tmp_path, monkeypatch)
    adds = [a for t, a in calls if t == "conversation_add_message"]
    assert adds
    for a in adds:
        md = json.loads(a["metadata"])
        assert all("sql" not in s for s in md.get("sql_reads", [])), md["step"]
        assert not [s for s in _strings(a) if SQL_TEXT.search(s)], md["step"]


def test_firewall_shape_refused_before_quota():
    import pytest
    from countersign.meko.guard import FirewallShapeRefused, check_firewall_shape
    with pytest.raises(FirewallShapeRefused, match="Fix:"):
        check_firewall_shape("conversation_add_message",
                             {"metadata": json.dumps({"sql": "SELECT 'PO' AS source FROM po UNION ALL SELECT 1"})})
    check_firewall_shape("conversation_add_message", {"reasoning": "select a vendor from the approved list"})


def test_live_send_error_shows_http_status_and_body():
    import pytest
    from countersign.meko.transport import LiveSendError, LiveTransport

    class _Resp:
        status_code, headers = 403, {"server": "awselb/2.0", "content-type": "text/html"}

        async def aread(self):
            return b"<html><title>403 Forbidden</title> key-abc</html>"

    class _Err(Exception):
        class error:
            code, message, data = -32603, "Server returned an error response", None

    t = LiveTransport("key-abc")

    class _Sess:
        async def call_tool(self, tool, args):
            await t._on_response(_Resp())
            raise _Err()

    t._session = _Sess()
    with pytest.raises(LiveSendError) as e:
        asyncio.run(t.send("conversation_add_message", {"x": 1}))
    d = json.loads(e.value.detail)
    assert d["http"]["status"] == 403 and "403 Forbidden" in d["http"]["body"] and d["code"] == -32603
    assert "key-abc" not in e.value.detail
