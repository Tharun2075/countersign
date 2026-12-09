"""WP8 gap tests (LIMITS.md b, c, e, g), all in fake mode: no network, no key, no quota."""
from __future__ import annotations

import asyncio
import dataclasses
import json

import pytest

from countersign import db, live, orchestrator as orch
from countersign.config import Config
from countersign.meko.client import Meko


def _cfg(tmp, **kw) -> Config:
    base = dict(mode="fake", out=tmp / "out", db_url="sqlite:///:memory:", quota_file=tmp / "ledger.jsonl",
                quota_phase=None, llm="off", crash_after=None, fixtures=tmp / "fx", scenario="demo")
    base.update(kw)
    return Config(**base)


def _one_card(cfg, pr="PR-0005"):
    conn = db.connect(cfg.db_url)
    db.seed(conn)
    m = Meko(cfg)

    async def go():
        try:
            card = (await orch.run_all(cfg, conn, m, pr=pr))[0]
            return card, await orch.verify_artifact(m, card)
        finally:
            await m.close()
    return asyncio.run(go())


def test_gap_e_artifact_key_is_content_hash_and_round_trips(tmp_path, monkeypatch):
    monkeypatch.setenv("GB_LLM", "off")
    card, ok = _one_card(_cfg(tmp_path))
    key = card["meko"]["artifact_key"]
    assert key and key.startswith("PR-0005.json@sha256:") and len(orch.artifact_hash(key)) == 64
    assert ok, "artifact_get(content_hash) must return the exact stored card body"


def test_gap_c_context_search_hits_land_in_retrievals(tmp_path, monkeypatch):
    monkeypatch.setenv("GB_LLM", "off")
    cfg = _cfg(tmp_path)
    assert live.setup(cfg) == 0          # uploads the policy doc into the fake KB, as setup-live does
    card, _ = _one_card(cfg)
    rows = [r for r in card.get("retrievals") or [] if r.get("source") == "context_search"]
    assert rows, "context_search hits must be on the card"
    assert all(r["ref"].split(":")[0] in ("knowledge_base", "memory") for r in rows)
    assert {r["score_kind"] for r in rows} <= {"rerank", "similarity", "none"}


def test_gap_b_setup_finds_amp_compute_and_logs_trace(tmp_path, monkeypatch):
    monkeypatch.delenv("AMP_PW", raising=False)
    cfg = _cfg(tmp_path)
    assert live.setup(cfg) == 0
    ids = json.loads((cfg.fixtures / "ids.json").read_text())
    assert ids["amp"]["compute_id"] == "fake-compute" and ids["amp"]["address"] == "localhost:5432"
    assert set(ids["datapacks"]) == {"gb-policy", "gb-vendor-risk", "gb-budget"}
    trace = json.loads((cfg.fixtures / "setup-trace.json").read_text())
    tools = [s["tool"] for s in trace["steps"]]
    assert tools[:4] == ["amp_core_budget", "amp_cluster_list", "amp_branch_list", "amp_compute_list"]
    assert "datapack_create" in tools and len(trace["docs"]) == 3
    url = live._pg_url({"address": "h.example:20017", "database": "postgres"}, "admin", "p@ss/w:rd")
    assert url.endswith("@h.example:20017/postgres?sslmode=require") and "p%40ss%2Fw%3Ard" in url


def test_gap_g_budget_datapack_has_no_silent_fallback(tmp_path, monkeypatch):
    monkeypatch.delitem(orch.DATAPACK_IDS, "gb-budget")
    live_cfg = _cfg(tmp_path, mode="live")
    with pytest.raises(KeyError, match="setup-live"):
        orch.datapack_id(live_cfg, "gb-budget")
    assert orch.datapack_id(_cfg(tmp_path), "gb-budget") == "fake-gb-budget"
    (tmp_path / "fx").mkdir()
    (tmp_path / "fx" / "ids.json").write_text(json.dumps({"datapacks": {"gb-budget": "real-id"}}))
    assert orch.datapack_id(live_cfg, "gb-budget") == "real-id"
    assert orch.datapack_id(dataclasses.replace(live_cfg), "gb-policy") == orch.DATAPACK_IDS["gb-policy"]
