"""WP1 Meko layer: N1, N2, N3, N5 (BUILD-SPEC §d) and the T1 structure. Fake/replay only, no network."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from countersign.config import Config
from countersign.meko import guard, kb, lag, quota, transport
from countersign.meko.client import Meko, MekoError, meko
from countersign.meko.fake import FakeTransport

USED_TOOLS = [
    "conversation_create", "conversation_add_message", "conversation_get", "conversation_list",
    "context_search", "memory_add", "memory_search", "memory_update", "memory_promote", "memory_get_by_id",
    "memory_delete_by_id", "knowledgebase_upload_document", "knowledgebase_document_status", "knowledgebase_search",
    "datapack_list", "datapack_create", "datapack_search", "artifact_put", "artifact_get",
    "selflearning_shortfalls", "selflearning_query_log", "selflearning_status", "track_token_usage",
    "amp_cluster_get", "amp_core_budget", "amp_branch_create",
    "amp_cluster_list", "amp_branch_list", "amp_compute_list",
]

L01 = {"learn_id": "L-01", "kind": "cluster_rule", "clause": "6.3", "params": {"window_days": 30},
       "source_override": "OV-01", "source_pr": "PR-0012", "decided_by": "Rohan Testwell",
       "created_at": "2026-09-09", "expires_at": "2027-03-09", "status": "active", "revoked_at": None,
       "revoked_reason": None, "memory_id": None, "kb_doc_id": None,
       "text": "Laptop refresh split across a cost centre within 30 days is one cluster under clause 6.3."}


def cfg(tmp: Path, mode: str = "fake", phase: str | None = None, scenario: str = "t") -> Config:
    return Config(mode=mode, out=tmp / "out", db_url="sqlite:///:memory:", quota_file=tmp / "ledger.jsonl",
                  quota_phase=phase, llm="off", crash_after=None, fixtures=tmp, scenario=scenario)


def run(coro):
    return asyncio.run(coro)


class Spy:
    def __init__(self, inner=None):
        self.inner, self.calls = inner, []

    async def send(self, tool, args):
        self.calls.append((tool, args))
        return await self.inner.send(tool, args) if self.inner else {"ok": True}


# --- stub of WP4 active_learnings: memory first, KB copy when #548 hides the promoted memory ---
async def active_learnings_stub(m, learn_ids):
    conv = await m.session_conversation()
    res = await m.call("context_search", {"query": "learning " + " ".join(learn_ids), "conversation_id": conv})
    mem = {h["metadata"].get("learn_id"): h for h in res["results"]["memory"]}
    out = []
    for lid in learn_ids:
        if lid in mem:
            out.append({"learn_id": lid, "retrieval": {"source": "memory", "ref": mem[lid]["id"],
                                                        "score": mem[lid]["score"], "score_kind": "rerank",
                                                        "snippet": mem[lid]["memory"][:200]}})
            continue
        hits = [r for r in await kb.search_learnings(m, f"learning {lid}") if lid in r["snippet"]]
        if hits:
            out.append({"learn_id": lid, "retrieval": hits[0]})
    return out


async def _learn(m):
    conv = await m.session_conversation()
    added = await m.call("memory_add", {"memory": f"learning L-01: {L01['text']}", "conversation_id": conv,
                                        "metadata": {"kind": "learning", "learn_id": "L-01"}})
    mid = added["results"][0]["id"]
    await m.call("memory_promote", {"memory_ids": [mid], "conversation_id": conv})
    return mid, await kb.put_learning_doc(m, dict(L01, memory_id=mid))


@pytest.mark.parametrize("bug", [True, False])
def test_promoted_missing_falls_back(tmp_path, bug):
    m = Meko(cfg(tmp_path), transport=FakeTransport(bug_548=bug))

    async def go():
        mid, key = await _learn(m)
        assert key.startswith("fake-knowledgebase_upload_document-")
        return await active_learnings_stub(m, ["L-01"])

    got = run(go())
    assert [g["learn_id"] for g in got] == ["L-01"]
    r = got[0]["retrieval"]
    if bug:
        assert r["source"] == "learning-kb" and r["score_kind"] == "rerank"
        assert 0 < r["score"] <= 1 and len(r["snippet"]) <= 200 and "distance" not in r
    else:
        assert r["source"] == "memory"


def test_kb_doc_hash_size_head_match(tmp_path):
    fake = FakeTransport()
    m = Meko(cfg(tmp_path), transport=fake)
    run(kb.put_learning_doc(m, L01))
    up = [a for t, a in fake.calls if t == "knowledgebase_upload_document"][0]
    raw = kb.learning_text(L01).encode()
    import base64, hashlib
    assert up["size"] == len(raw) and up["content_hash"] == hashlib.sha256(raw).hexdigest()
    assert base64.b64decode(up["content_head_base64"]) == raw[:kb.HEAD_BYTES]
    assert up["filename"] == "learning-L-01.md" and not m.admin  # learning upload allowed without admin


async def _five(m):
    cid = (await m.call("conversation_create", {"title": "PR-0019", "agent_id": "orchestrator"}))["id"]
    for i in range(5):
        await m.call("conversation_add_message", {"conversation_id": cid, "agent_id": "orchestrator",
                                                  "input": f"step {i}", "metadata": {"step": i}})
    return cid


def test_lag_poll(tmp_path):
    fake = FakeTransport(lag_polls=2)
    m = Meko(cfg(tmp_path), transport=fake)

    async def go():
        cid = await _five(m)
        first = await m.call("conversation_get", {"conversation_id": cid, "include_messages": True})
        fake.polls[cid] = 0
        msgs = await lag.wait_messages(m, cid, 5, sleep_s=0)
        return cid, first, msgs

    cid, first, msgs = run(go())
    assert first["message_count"] == 3
    assert len(msgs) == 5 and fake.polls[cid] == 3
    assert isinstance(first["metadata"], str)  # repr string, as live


def test_lag_timeout(tmp_path):
    fake = FakeTransport(lag_polls=100)
    m = Meko(cfg(tmp_path), transport=fake)

    async def go():
        cid = await _five(m)
        with pytest.raises(lag.LagTimeout, match="Fix:"):
            await lag.wait_messages(m, cid, 5, tries=8, sleep_s=0)
        return cid

    cid = run(go())
    assert fake.polls[cid] == 8


def test_quota_refuses(tmp_path):
    c = cfg(tmp_path, mode="record", phase="dev")
    rows = [{"ts": "x", "phase": "dev", "tool": "conversation_add_message", "cost": {"turns": 1, "mem": 1}}] * 30
    c.quota_file.write_text("".join(json.dumps(r) + "\n" for r in rows))
    before = c.quota_file.read_bytes()
    spy = Spy()
    m = Meko(c, transport=spy)
    with pytest.raises(quota.QuotaRefused, match="Fix:"):
        run(m.call("conversation_add_message", {"conversation_id": "c1", "input": "x"}))
    assert spy.calls == [] and c.quota_file.read_bytes() == before
    # uncounted calls still pass; a counted call in another phase is charged once
    run(m.call("conversation_get", {"conversation_id": "c1"}))
    m2 = Meko(cfg(tmp_path, mode="record", phase="record"), transport=spy)
    run(m2.call("context_search", {"conversation_id": "c1", "query": "q"}))
    assert len(c.quota_file.read_text().splitlines()) == 31
    t = {r["phase"]: r for r in quota.table(c)}
    assert t["dev"]["turns"] == 30 and t["dev"]["turns_cap"] == 30  # dev cap 30 since wp8f (leftover moved to record)
    assert t["record"]["searches"] == 1 and t["lifetime"]["turns_left"] == 970


def test_quota_needs_phase_and_skips_fake(tmp_path):
    spy = Spy()
    with pytest.raises(quota.QuotaRefused, match="GB_QUOTA_PHASE"):
        run(Meko(cfg(tmp_path, mode="live", phase=None), transport=spy).call("memory_add", {"conversation_id": "c"}))
    assert spy.calls == []
    run(Meko(cfg(tmp_path, mode="fake"), transport=spy).call("memory_add", {"conversation_id": "c"}))
    assert not (tmp_path / "ledger.jsonl").exists()


def test_seed_from_spike(tmp_path):
    calls = tmp_path / "calls.jsonl"
    tools = ["conversation_add_message"] * 15 + ["context_search"] * 6 + ["memory_add"] * 6 + ["datapack_create"] * 2
    calls.write_text("".join(json.dumps({"tool": t}) + "\n" for t in tools + ["conversation_get"]))
    led = tmp_path / "ledger.jsonl"
    quota.seed_from_spike(calls, led)
    quota.seed_from_spike(calls, led)  # idempotent
    s = {r["phase"]: r for r in quota.table(cfg(tmp_path))}["spike"]
    assert (s["turns"], s["mem"], s["searches"], s["datapacks"]) == (15, 21, 6, 2)


def test_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("GB_ALLOW_ADMIN", "1")
    spy = Spy()
    m = Meko(cfg(tmp_path), transport=spy)
    assert m.admin
    for tool in ["memory_delete_all", "conversation_delete", "datapack_delete", "amp_cluster_delete",
                 "amp_compute_delete", "project_delete"]:
        with pytest.raises(guard.DestructiveToolRefused, match="Fix:") as e:
            run(m.call(tool, {"conversation_id": "c"}))
        assert e.value.tool == tool
    with pytest.raises(guard.DestructiveToolRefused, match="sweep"):
        run(m.call("memory_delete_by_id", {"memory_id": "m-live", "conversation_id": "c"}))
    m.sweep_ids.add("m-expired-L-07")
    run(m.call("memory_delete_by_id", {"memory_id": "m-expired-L-07", "conversation_id": "c"}))
    assert [t for t, _ in spy.calls] == ["memory_delete_by_id"]
    monkeypatch.setenv("GB_ALLOW_ADMIN", "0")
    m = Meko(cfg(tmp_path), transport=spy)
    for tool in ["datapack_create", "amp_branch_create"]:
        with pytest.raises(guard.DestructiveToolRefused, match="GB_ALLOW_ADMIN"):
            run(m.call(tool, {"conversation_id": "c"}))
    with pytest.raises(guard.DestructiveToolRefused):
        run(m.call("knowledgebase_upload_document", {"filename": "policy.md", "conversation_id": "c"}))


def test_fake_handles_every_used_tool(tmp_path):
    fake = FakeTransport()
    m = Meko(cfg(tmp_path), transport=fake)
    m.admin = True

    async def go():
        cid = await m.session_conversation()
        a = await m.call("artifact_put", {"conversation_id": cid, "filename": "card.json", "content": {"x": 1}})
        mid = (await m.call("memory_add", {"conversation_id": cid, "memory": "m"}))["results"][0]["id"]
        m.sweep_ids.add(mid)
        key = (await m.call("knowledgebase_upload_document", {"conversation_id": cid, "filename": "f.md"}))["key"]
        args = {"conversation_id": cid, "query": "m", "content_hash": a["content_hash"], "memory_id": mid,
                "memory_ids": [mid], "document_key": key, "include_messages": True, "input": "hi", "name": "n"}
        seen = {}
        for t in USED_TOOLS:
            if t not in seen:
                seen[t] = await m.call(t, args)
        return seen

    seen = run(go())
    assert set(seen) == set(USED_TOOLS) and all(isinstance(v, dict) for v in seen.values())
    assert seen["amp_core_budget"]["at_limit"] is False
    assert seen["artifact_put"]["stored_in"] == "db"
    assert seen["conversation_add_message"]["status"] == "accepted"


def test_errors_raise_and_metadata_is_string(tmp_path):
    fake = FakeTransport()
    m = Meko(cfg(tmp_path), transport=fake)

    async def go():
        cid = (await m.call("conversation_create", {"agent_id": "orchestrator"}))["id"]
        await m.call("conversation_add_message", {"conversation_id": cid, "agent_id": "orchestrator",
                                                  "input": "x", "metadata": {"agent": "intake"}})
        assert isinstance(fake.calls[-1][1]["metadata"], str)
        with pytest.raises(MekoError, match="agent_id_mismatch") as e:
            await m.call("conversation_add_message", {"conversation_id": cid, "agent_id": "intake", "input": "y"})
        assert e.value.tool == "conversation_add_message"
        with pytest.raises(MekoError, match="conversation_id_required"):
            await m.call("datapack_list", {})

    run(go())

    class IsErr:
        async def send(self, tool, args):
            return {"_isError": True, "error": "boom"}

    with pytest.raises(MekoError, match="boom"):
        run(Meko(cfg(tmp_path), transport=IsErr()).call("conversation_get", {"conversation_id": "c"}))


def test_conversation_reads_carry_datapack(tmp_path):
    """wp8c blocker: live Meko finds a conversation only with its datapack_id and creating agent_id."""
    fake = FakeTransport()

    async def go():
        cid = (await fake.send("conversation_create", {"agent_id": "orchestrator", "datapack_id": "dp-x"}))["id"]
        assert "not_found" in (await fake.send("conversation_get", {"conversation_id": cid})).get("error", "")
        m = Meko(cfg(tmp_path), transport=fake)
        cid = (await m.call("conversation_create", {"agent_id": "orchestrator", "datapack_id": "dp-x"}))["id"]
        await m.call("conversation_get", {"conversation_id": cid})
        assert "agent_id_mismatch" in (await fake.send("conversation_get", {"conversation_id": cid,
                                                                         "datapack_id": "dp-x"})).get("error", "")
        assert fake.calls[-2][1]["datapack_id"] == "dp-x" and fake.calls[-2][1]["agent_id"] == "orchestrator"
        fresh = Meko(cfg(tmp_path), transport=fake)
        fresh.bind_conversation(cid, "dp-x", "orchestrator")
        await fresh.call("conversation_get", {"conversation_id": cid})

    run(go())


def test_record_then_replay(tmp_path):
    c = cfg(tmp_path, scenario="demo")
    fixture = tmp_path / "demo.jsonl"

    class Live(FakeTransport):
        async def send(self, tool, args):
            r = await super().send(tool, args)
            return dict(r, token="sk-secret") if tool == "conversation_create" else r

    async def script(m):
        cid = (await m.call("conversation_create", {"title": "PR-0019", "api_key": "sk-secret"}))["id"]
        await m.call("conversation_add_message", {"conversation_id": cid, "input": "a", "created_at": "t1"})
        return await m.call("conversation_get", {"conversation_id": cid, "include_messages": True})

    rec = transport.RecordTransport(Live(lag_polls=0), fixture)
    got_rec = run(script(Meko(c, transport=rec)))
    run(rec.close())
    text = fixture.read_text()
    assert "sk-secret" not in text and len(text.splitlines()) == 3
    line = json.loads(text.splitlines()[0])
    assert {"tool", "args", "args_key", "result"} <= set(line)

    rep = Meko(cfg(tmp_path, mode="replay", scenario="demo"))
    assert isinstance(rep.transport, transport.ReplayTransport)

    async def replay_script(m):  # volatile created_at differs; still a hit
        cid = (await m.call("conversation_create", {"title": "PR-0019", "api_key": "sk-secret"}))["id"]
        await m.call("conversation_add_message", {"conversation_id": cid, "input": "a", "created_at": "t2"})
        return await m.call("conversation_get", {"conversation_id": cid, "include_messages": True})

    assert run(replay_script(rep)) == got_rec
    rep2 = Meko(cfg(tmp_path, mode="replay", scenario="demo"))
    with pytest.raises(transport.ReplayMiss, match="make record SCENARIO=demo"):
        run(rep2.call("conversation_create", {"title": "PR-9999"}))
    with pytest.raises(transport.ReplayMiss, match="MEKO_MODE=fake"):
        Meko(cfg(tmp_path, mode="replay", scenario="missing"))


def test_args_key_masks_volatile():
    a = transport.args_key("x", {"q": 1, "ts": "a", "nested": {"created_at": "b"}})
    b = transport.args_key("x", {"q": 1, "ts": "z", "nested": {"created_at": "y"}})
    assert a == b != transport.args_key("x", {"q": 2, "ts": "a", "nested": {"created_at": "b"}})


def test_factory_one_per_process(tmp_path):
    c = cfg(tmp_path)
    assert meko(c) is meko(c)


def test_guard_denies_unknown_tools():
    with pytest.raises(guard.DestructiveToolRefused, match="allow-list"):
        guard.check("project_list", {}, admin=True, sweep_ids=set())
    assert set(USED_TOOLS) == guard.ALLOWED | {"datapack_create", "knowledgebase_upload_document", "amp_branch_create"}


def test_guard_update_promote_only_recorded_ids(tmp_path):
    m = Meko(cfg(tmp_path), transport=FakeTransport())
    res = run(m.call("memory_add", {"text": "ours", "conversation_id": "c", "agent_id": "orchestrator"}))
    mid = (res.get("results") or [{}])[0].get("id") or res.get("id")
    assert mid in m.recorded_ids
    run(m.call("memory_promote", {"conversation_id": "c", "memory_ids": [mid]}))
    run(m.call("memory_update", {"memory_id": mid, "conversation_id": "c", "text": "ours, revoked"}))
    with pytest.raises(guard.DestructiveToolRefused):
        run(m.call("memory_update", {"memory_id": "someone-elses", "text": "x"}))
    with pytest.raises(guard.DestructiveToolRefused):
        run(m.call("memory_promote", {"conversation_id": "c", "memory_ids": [mid, "someone-elses"]}))
    # a later process (revoke runs on its own) still knows our ids
    assert mid in Meko(cfg(tmp_path), transport=FakeTransport()).recorded_ids
