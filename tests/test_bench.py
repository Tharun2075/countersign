"""WP6 tests (T14 fake/replay, T13 part). Other work packages are stubbed; nothing is live."""
import dataclasses
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from countersign import bench, chart_svg, config

ROOT = Path(__file__).resolve().parent.parent
EXP = {r["pr_id"]: r for r in json.loads((ROOT / "data/expected.json").read_text())["requests"]}


class StubMeko:
    async def call(self, tool, args):
        return {"ok": True}

    async def close(self):
        pass


def make_deps(log):
    applied = []

    async def apply_override(cfg, m, ov):
        applied.append(ov)
        log.append(("override", ov))

    async def active(m, as_of):
        return [x for x in ("L-01" if "OV-01" in applied else None, "L-02" if "OV-02" in applied else None) if x]

    async def decide_pr(cfg, conn, m, pr, *, learnings, reopen_of=None):
        log.append(("decide", pr, tuple(learnings)))
        e = EXP[pr]
        if m.block_search is False:
            await m.call("context_search", {"q": pr})
            await m.call("conversation_add_message", {})
        out = e["expected_outcome"] if (e["learning_cited"] is None or learnings) else e["expected_without_learning"]
        cited = [{"learn_id": e["learning_cited"]}] if (learnings and e["learning_cited"]) else []
        if m.block_search:
            await m.call("context_search", {"q": pr})  # blocked by the proxy
        return {"outcome": out, "deciding_clauses": e["deciding_clauses"], "learnings_cited": cited,
                "retrievals": [{"snippet": "abcd"}], "agent_proposals": {"approver": {"outcome": out}},
                "verifier": {"outcome": out}}

    return SimpleNamespace(decide_pr=decide_pr, apply_override=apply_override, active_learnings=active,
                           connect=lambda url: object(), seed=lambda c: None, make_meko=lambda cfg: StubMeko())


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("MEKO_MODE", "fake")
    monkeypatch.setenv("GB_OUT", str(tmp_path / "out"))
    monkeypatch.delenv("GB_BENCH_LITE", raising=False)
    return config.load()


def test_t14_ten_runs_per_arm(cfg, monkeypatch):
    log = []
    monkeypatch.setattr(bench, "_load_deps", lambda: make_deps(log))
    path = bench.run_bench(cfg, runs=10)
    s = json.loads(path.read_text())
    assert s["runs_per_arm"] == 10 and s["seeds"] == list(range(1, 11))
    raw = path.parent / "raw"
    assert sorted(p.name for p in raw.glob("*.json")) == sorted(f"{a}-{i}.json" for a in "AB" for i in range(1, 11))
    assert (path.parent / "chart.svg").read_text().startswith("<svg")
    assert "40" in s["method"] and "8 memory-sensitive" not in s["method"]  # fake mode: no live claim
    assert "no live Meko call" in s["method"]
    assert s["units"]["context_chars"] == "chars, not tokens"
    assert s["arms"]["A"]["metrics"]["outcome_accuracy"]["mean"] == 1.0
    assert s["arms"]["B"]["metrics"]["outcome_accuracy"]["mean"] < 1.0  # arm B loses on the learning PRs
    a = json.loads((raw / "A-1.json").read_text())
    b = json.loads((raw / "B-1.json").read_text())
    assert a["meko_calls_by_tool"].get("context_search", 0) > 0
    assert "context_search" not in b["meko_calls_by_tool"] and b["context_search_blocked"] > 0
    assert a["cost_inr"] == 0 and a["n_prs"] == 40


def test_order_keeps_dependencies_and_varies():
    ids = list(EXP)
    orders = [bench.order_prs(ids, s) for s in range(1, 11)]
    for o in orders:
        assert sorted(o) == sorted(ids)
        for child, parent in bench.PARENT.items():
            assert o.index(parent) < o.index(child)
    assert len({tuple(o) for o in orders}) > 1
    assert bench.order_prs(ids, 3) == bench.order_prs(ids, 3)


def test_lite_subset_runs_eight_prs(cfg, monkeypatch):
    log = []
    monkeypatch.setattr(bench, "_load_deps", lambda: make_deps(log))
    monkeypatch.setenv("GB_BENCH_LITE", "1")
    bench.run_bench(cfg, runs=1)
    decided = {e[1] for e in log if e[0] == "decide"}
    assert decided == set(bench.LITE_PRS)
    # arm A: PR-0019 sees L-01 after the override; arm B never sees a learning
    assert any(e[0] == "decide" and e[1] == "PR-0019" and "L-01" in e[2] for e in log)
    assert any(e[0] == "decide" and e[1] == "PR-0019" and e[2] == () for e in log)  # arm B


def test_needs_wp3_fails_loudly(cfg, monkeypatch):
    def boom():
        raise bench.NeedsWP3("needs WP3")

    monkeypatch.setattr(bench, "_load_deps", boom)
    with pytest.raises(bench.NeedsWP3):
        bench.run_bench(cfg, runs=1)


def test_chart_is_valid_svg_and_escapes():
    import xml.dom.minidom as md

    svg = chart_svg.bar_chart({"A <b>": [1.0, 0.9], "B": [0.5]}, title="x & y", colours=chart_svg.CHART_COLOURS)
    md.parseString(svg)
    assert "&lt;b&gt;" in svg and "#A64476" in svg


def test_t13_no_vendor_figures_or_claims(cfg, monkeypatch):
    monkeypatch.setattr(bench, "_load_deps", lambda: make_deps([]))
    path = bench.run_bench(cfg, runs=2)
    bad = [r"9" + r"3\s*%", r"4" + r"5\s*%", "aud" + "it-grade", "so" + "x-ready", "dp" + "dp compliant"]
    texts = [(ROOT / "countersign/bench.py").read_text(), (ROOT / "countersign/chart_svg.py").read_text(),
             path.read_text(), (path.parent / "chart.svg").read_text()]
    for t in texts:
        for pat in bad:
            assert not re.search(pat, t, re.I), pat


def test_lite_bench_fake_arm_a_applies_learnings(cfg, monkeypatch):
    """Real deps in fake mode: overrides applied mid-run must reach the dependent PRs in arm A only."""
    monkeypatch.setenv("GB_BENCH_LITE", "1")
    monkeypatch.setenv("GB_LLM", "off")
    summary = json.loads(bench.run_bench(cfg, runs=1).read_text())
    a, b = summary["arms"]["A"], summary["arms"]["B"]
    assert a["learning_cited_correct"]["mean"] >= 2
    assert b["learning_cited_correct"]["mean"] == 0
    assert a["metrics"]["outcome_accuracy"]["mean"] > b["metrics"]["outcome_accuracy"]["mean"]
