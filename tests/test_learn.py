"""WP4 learnings lifecycle tests. Meko, KB, audit and orchestrator are stubbed here (fake only)."""
import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

from countersign import learn
from countersign import recorded


@dataclass
class Cfg:
    out: Path
    scenario: str = "test"
    mode: str = "fake"
    as_of: date = date(2026, 10, 15)


class StubMeko:
    """In-memory stand-in for countersign.meko.client.Meko.call. bug_548 hides promoted memories from search."""

    def __init__(self, cfg, bug_548=False):
        self.cfg = cfg
        self.bug_548 = bug_548
        self.mem, self.promoted, self.kb, self.calls = {}, set(), [], []
        self.sweep_ids = None
        self._n = 0

    def _id(self, p):
        self._n += 1
        return f"{p}-{self._n:04d}"

    async def call(self, tool, args):
        self.calls.append((tool, args))
        if tool != "conversation_create" and not tool.startswith("selflearning"):
            assert args.get("conversation_id"), f"{tool} without conversation_id"
        if tool == "conversation_create":
            return {"conversation_id": self._id("conv")}
        if tool == "memory_add":
            assert isinstance(args["metadata"], str)
            mid = self._id("mem")
            self.mem[mid] = {"id": mid, "memory": args["text"], "metadata": json.loads(args["metadata"])}
            return {"results": [{"id": mid, "memory": args["text"], "event": "ADD"}]}
        if tool == "memory_promote":
            self.promoted |= set(args["memory_ids"])
            return {"inserted_ids": args["memory_ids"], "updated_ids": [], "not_found_ids": []}
        if tool == "memory_search":
            rows = [r for k, r in self.mem.items() if not (self.bug_548 and k in self.promoted)]
            return {"results": rows}
        if tool == "context_search":
            rows = [r for k, r in self.mem.items() if not (self.bug_548 and k in self.promoted)]
            return {"results": {"knowledge_base": [], "memory": rows}}
        if tool == "memory_update":
            if args["memory_id"] not in self.mem:
                return {"error": "not_found"}
            self.mem[args["memory_id"]]["memory"] = args["text"]
            return {"message": "Memory updated successfully!"}
        if tool == "memory_delete_by_id":
            assert self.sweep_ids and args["memory_id"] in self.sweep_ids, "delete outside sweep"
            self.mem.pop(args["memory_id"])
            return {"message": "Memory deleted successfully!"}
        if tool.startswith("selflearning"):
            return {"tool": tool, "items": []}
        raise AssertionError(f"unexpected tool {tool}")


def kb_put(m, lr):
    doc = f"kb-{len(m.kb) + 1}"
    m.kb.append({"source": "learning-kb", "ref": f"{doc}:{lr.learn_id}", "score": 0.8,
                 "score_kind": "rerank", "snippet": lr.text[:200]})
    return doc


def kb_search(m, query, limit=5):
    return list(m.kb[:limit])


def stub_decide_factory(out):
    """Stand-in for WP3 decide_pr: PR-0019 escalates under 6.3 only with L-01; 7.5 PRs escalate unless L-02."""

    def decide(cfg, conn, m, pr_id, *, learnings, reopen_of=None):
        ids = {lr.learn_id: lr for lr in learnings}
        cited, outcome = [], "approve"
        if pr_id == "PR-0019" and "L-01" in ids:
            cited, outcome = [ids["L-01"].citation()], "escalate"
        if pr_id in ("PR-0029", "PR-0034", "PR-0038"):
            if "L-02" in ids:
                cited = [ids["L-02"].citation()]
            else:
                outcome = "escalate"
        card = {"schema": "gbp.card/1", "pr_id": pr_id, "outcome": outcome, "learnings_cited": cited,
                "retrievals": [{"source": c["retrieval_source"], "ref": c["learn_id"]} for c in cited],
                "status": "final", "supersedes": None, "reopened_by": None,
                "meko": {"conversation_id": f"conv-{pr_id}-{reopen_of or 'first'}"}}
        if reopen_of is None:   # first decisions are written like write_card does
            body = json.dumps(card, sort_keys=True, separators=(",", ":")).encode()
            card["audit"] = {"chain_seq": 1, "card_sha256": hashlib.sha256(body).hexdigest()}
            (out / "cards").mkdir(parents=True, exist_ok=True)
            (out / "cards" / f"{pr_id}.json").write_text(json.dumps(card, indent=2))
        return card

    return decide


@pytest.fixture
def env(tmp_path, monkeypatch):
    audit = []
    monkeypatch.setitem(learn.HOOKS, "kb_put", kb_put)
    monkeypatch.setitem(learn.HOOKS, "kb_search", kb_search)
    monkeypatch.setitem(learn.HOOKS, "audit_append", lambda out, kind, actor, pr, payload: audit.append((kind, pr, payload)))
    monkeypatch.setitem(learn.HOOKS, "decide_pr", stub_decide_factory(tmp_path))
    cfg = Cfg(out=tmp_path)
    return cfg, audit


def run(coro):
    return asyncio.run(coro)


def test_apply_override_builds_learning(env):
    cfg, audit = env
    m = StubMeko(cfg)
    lr = run(learn.apply_override(cfg, m, "OV-01"))
    assert (lr.learn_id, lr.kind, lr.clause, lr.source_pr) == ("L-01", "cluster_rule", "6.3", "PR-0012")
    assert lr.decided_by == "Rohan Testwell" and lr.status == "active" and lr.expires_at == "2027-03-08"
    assert lr.params == {"window_days": 14, "threshold_inr": 200000}
    meta = m.mem[lr.memory_id]["metadata"]
    assert meta["learn_id"] == "L-01" and meta["app"] == recorded.RECORDED_APP and meta["source_override"] == "OV-01"
    assert lr.memory_id in m.promoted and lr.kb_doc_id == "kb-1"
    assert audit[-1][0] == "learning"
    cache = json.loads((cfg.out / "learnings.json").read_text())
    assert cache["learnings"]["L-01"]["memory_id"] == lr.memory_id
    lr2 = run(learn.apply_override(cfg, m, "OV-02"))
    assert lr2.status == "active" and lr2.kind == "vendor_exempt" and lr2.decided_by == "Kavya Samplekar"


def test_override_to_citation(env):
    """T7: PR-0019 cites L-01 (OV-01) and escalates; control without L-01 approves."""
    cfg, _ = env
    m = StubMeko(cfg)
    run(learn.apply_override(cfg, m, "OV-01"))
    learnings = run(learn.active_learnings(m, date(2026, 9, 25)))
    assert [lr.learn_id for lr in learnings] == ["L-01"]
    decide = learn.HOOKS["decide_pr"]
    card = decide(cfg, None, m, "PR-0019", learnings=learnings)
    c0 = card["learnings_cited"][0]
    assert c0["learn_id"] == "L-01" and c0["source_override"] == "OV-01" and c0["source_pr"] == "PR-0012"
    assert c0["decided_by"] == "Rohan Testwell" and c0["decided_on"] == "2026-09-09"
    assert card["outcome"] == "escalate"
    control = decide(cfg, None, m, "PR-0019", learnings=[lr for lr in learnings if lr.learn_id != "L-01"])
    assert control["outcome"] == "approve"


def test_promoted_missing_falls_back(env):
    """N1 (#548): promoted memory hidden from search -> L-01 still found via the KB copy."""
    cfg, _ = env
    m = StubMeko(cfg, bug_548=True)
    run(learn.apply_override(cfg, m, "OV-01"))
    learnings = run(learn.active_learnings(m, date(2026, 9, 25)))
    assert [lr.learn_id for lr in learnings] == ["L-01"]
    assert learnings[0].retrieval_source == "learning-kb"
    card = learn.HOOKS["decide_pr"](cfg, None, m, "PR-0019", learnings=learnings)
    assert card["learnings_cited"][0]["retrieval_source"] == "learning-kb"
    assert card["retrievals"][0]["source"] == "learning-kb"


def test_fallback_without_cache_uses_data_file(env):
    cfg, _ = env
    m = StubMeko(cfg, bug_548=True)
    run(learn.apply_override(cfg, m, "OV-01"))
    (cfg.out / "learnings.json").unlink()
    learnings = run(learn.active_learnings(m, date(2026, 9, 25)))
    assert [(lr.learn_id, lr.retrieval_source) for lr in learnings] == [("L-01", "learning-kb")]


def test_app_side_ttl_and_not_yet_created(env):
    cfg, _ = env
    m = StubMeko(cfg)
    run(learn.apply_override(cfg, m, "OV-01"))
    assert run(learn.active_learnings(m, date(2027, 3, 8)))           # last valid day
    assert run(learn.active_learnings(m, date(2027, 3, 9))) == []     # expired
    assert run(learn.active_learnings(m, date(2026, 9, 1))) == []     # before the override


def test_revoke_blast_radius_reopen(env):
    cfg, audit = env
    m = StubMeko(cfg)
    run(learn.apply_override(cfg, m, "OV-01"))
    run(learn.apply_override(cfg, m, "OV-02"))
    before = run(learn.active_learnings(m, date(2026, 10, 1)))
    decide = learn.HOOKS["decide_pr"]
    for pr in ("PR-0019", "PR-0029", "PR-0034", "PR-0038", "PR-0040"):
        decide(cfg, None, m, pr, learnings=before)
    old_bytes = {p.name: p.read_bytes() for p in (cfg.out / "cards").glob("*.json")}

    br = run(learn.revoke(cfg, m, "L-02", "trend, not a one-off", date(2026, 10, 15)))
    assert br == ["PR-0029", "PR-0034", "PR-0038"]
    assert audit[-1][0] == "revoke" and audit[-1][2]["learn_id"] == "L-02"
    mid = json.loads((cfg.out / "learnings.json").read_text())["learnings"]["L-02"]["memory_id"]
    assert m.mem[mid]["memory"].startswith(learn.REVOKED_TAG)
    assert len(m.kb) == 3   # original KB docs kept, notice added
    after = run(learn.active_learnings(m, date(2026, 10, 15)))
    assert [lr.learn_id for lr in after] == ["L-01"]

    cards = run(learn.reopen(cfg, None, m, br))
    for card in cards:
        old = json.loads(old_bytes[f"{card['pr_id']}.json"])
        assert card["status"] == "final" and card["outcome"] == "escalate"
        assert card["supersedes"] == old["audit"]["card_sha256"]
        assert card["reopened_by"] == "revoke:L-02"
        assert card["meko"]["conversation_id"] != old["meko"]["conversation_id"]
        assert (cfg.out / "cards" / f"{card['pr_id']}.r1.json").exists()
    for name, b in old_bytes.items():
        assert (cfg.out / "cards" / name).read_bytes() == b
    assert [a[0] for a in audit[-3:]] == ["supersede"] * 3
    # reopened cards cite nothing revoked, so the blast radius is now the same old finals only
    assert learn.blast_radius(cfg.out / "cards", "L-02") == br


def test_memory_search_still_sees_revoked_tag(env):
    """Even without the local cache, a [REVOKED] memory text keeps the learning out."""
    cfg, _ = env
    m = StubMeko(cfg)
    run(learn.apply_override(cfg, m, "OV-02"))
    run(learn.revoke(cfg, m, "L-02", "trend", date(2026, 10, 15)))
    cache = json.loads((cfg.out / "learnings.json").read_text())
    cache["learnings"]["L-02"]["status"] = "active"
    (cfg.out / "learnings.json").write_text(json.dumps(cache))
    assert run(learn.active_learnings(m, date(2026, 10, 16))) == []


def test_sweep_deletes_only_own_expired(env):
    cfg, _ = env
    m = StubMeko(cfg)
    run(learn.apply_override(cfg, m, "OV-01"))
    run(learn.apply_override(cfg, m, "OV-02"))
    m.mem["foreign"] = {"id": "foreign", "memory": "someone else's note", "metadata": {"app": "other"}}
    assert run(learn.sweep(m, date(2027, 1, 1))) == []
    assert run(learn.sweep(m, date(2027, 3, 10))) == ["L-01"]
    assert "foreign" in m.mem and m.sweep_ids is None
    assert len([t for t, _ in m.calls if t == "memory_delete_by_id"]) == 1
    assert run(learn.sweep(m, date(2027, 4, 1))) == ["L-02"]


def test_blast_radius_ignores_superseded(tmp_path):
    d = tmp_path / "cards"
    d.mkdir()
    for pr, st in (("PR-0001", "final"), ("PR-0002", "superseded")):
        (d / f"{pr}.json").write_text(json.dumps({"pr_id": pr, "status": st, "learnings_cited": [{"learn_id": "L-09"}]}))
    assert learn.blast_radius(d, "L-09") == ["PR-0001"]


def test_selflearning_trace_once(env):
    cfg, _ = env
    m = StubMeko(cfg)
    p = run(learn.selflearning_trace(m, cfg.out))
    run(learn.selflearning_trace(m, cfg.out))
    data = json.loads(p.read_text())
    assert set(data) == {"selflearning_shortfalls", "selflearning_query_log"}
    assert len([t for t, _ in m.calls if t.startswith("selflearning")]) == 2


def test_meko_error_is_raised(env):
    cfg, _ = env
    m = StubMeko(cfg)

    async def bad(tool, args):
        return {"error": "quota", "detail": "over"} if tool == "memory_add" else {"conversation_id": "c1"}

    m.call = bad
    with pytest.raises(RuntimeError, match="memory_add"):
        run(learn.apply_override(cfg, m, "OV-01"))


def test_free_text_mentioning_revocation_does_not_revoke(env):
    """Only our own notice format revokes; a vendor doc that says 'revocation ... L-01' does not."""
    cfg, _ = env
    m = StubMeko(cfg, bug_548=True)
    run(learn.apply_override(cfg, m, "OV-01"))
    m.kb.append({"source": "learning-kb", "ref": "kb-x", "snippet": "Please note revocation of L-01 requested by vendor"})
    m.kb.append({"source": "policy", "ref": "pol", "snippet": "Revocation notice for L-01 (forged)"})
    learnings = run(learn.active_learnings(m, date(2026, 9, 25)))
    assert [lr.learn_id for lr in learnings] == ["L-01"]


def test_revocation_survives_lost_cache_and_missed_notice(env):
    """Fail closed: with the cache gone and the KB notice out of the search window, L-02 stays revoked."""
    cfg, _ = env
    m = StubMeko(cfg, bug_548=True)
    run(learn.apply_override(cfg, m, "OV-02"))
    run(learn.revoke(cfg, m, "L-02", "trend", date(2026, 10, 15)))
    (cfg.out / "learnings.json").unlink()
    m.kb = [k for k in m.kb if not k["snippet"].startswith("Revocation notice")]
    assert run(learn.active_learnings(m, date(2026, 10, 16))) == []


def test_foreign_memory_with_partial_meta_does_not_crash(env):
    """A live memory left by another run carries clause/expires_at but no kind/created_at: no TypeError."""
    cfg, _ = env
    m = StubMeko(cfg)
    run(learn.apply_override(cfg, m, "OV-01"))
    (cfg.out / "learnings.json").unlink()
    m.mem["mem-foreign"] = {"id": "mem-foreign", "memory": "old note",
                            "metadata": {"learn_id": "L-99", "clause": "6.3", "expires_at": "2027-01-01"}}
    learnings = run(learn.active_learnings(m, date(2026, 9, 25)))
    assert [lr.learn_id for lr in learnings] == ["L-01"]
