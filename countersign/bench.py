"""Honest baseline bench: arm A (Meko memory) against arm B (same agents and prompts, memory retrieval off).

Synthetic data, fake/replay by default. Needs the orchestrator (WP3), learn (WP4), db and the Meko
client (WP1); they are imported lazily in `_load_deps`, which tests replace. No fallback decider:
without them `run_bench` stops with "needs WP3" rather than print numbers that look real.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import random
import shutil
import statistics
import tempfile
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from countersign.chart_svg import CHART_COLOURS, bar_chart

ROOT = Path(__file__).resolve().parent.parent
LITE_PRS = ["PR-0005", "PR-0012", "PR-0019", "PR-0023", "PR-0026", "PR-0029", "PR-0031", "PR-0034"]
# A dependent PR must come after its parent (the human override that creates the learning).
PARENT = {"PR-0019": "PR-0012", "PR-0029": "PR-0026", "PR-0034": "PR-0026", "PR-0038": "PR-0026"}
OVERRIDE_AFTER = {"PR-0012": "OV-01", "PR-0026": "OV-02"}
ARMS = ("A", "B")


class NeedsWP3(RuntimeError):
    pass


def _load_deps() -> SimpleNamespace:
    """Lazy import of the other work packages' APIs (tests monkeypatch this)."""
    try:
        from countersign import db, learn, orchestrator
        from countersign.meko.client import meko
    except ImportError as e:  # pragma: no cover - depends on merge state
        raise NeedsWP3(f"bench needs WP3 (orchestrator), WP4 (learn), WP1 (meko client): {e}") from e
    return SimpleNamespace(
        decide_pr=orchestrator.decide_pr,
        apply_override=learn.apply_override,
        active_learnings=learn.active_learnings,
        connect=db.connect,
        seed=db.seed,
        make_meko=meko,
        pr_as_of=lambda conn, pr: date.fromisoformat(
            str(orchestrator.hooks.build_facts(conn, pr, []).pr["submitted_at"])[:10]),
    )


def tool_class(tool: str) -> str:
    if tool == "conversation_add_message":
        return "turns"
    if tool.endswith("_search"):
        return "searches"
    if tool.startswith("memory_"):
        return "mem"
    return "other"


class CountingMeko:
    """Wraps a Meko client: counts every call by tool; arm B has context_search blocked."""

    def __init__(self, inner, *, block_search: bool):
        self._inner = inner
        self.block_search = block_search
        self.calls: dict[str, int] = {}
        self.blocked = 0

    async def call(self, tool: str, args: dict) -> dict:
        if self.block_search and tool == "context_search":
            self.blocked += 1
            return {"results": []}
        self.calls[tool] = self.calls.get(tool, 0) + 1
        return await self._inner.call(tool, args)

    async def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if close:
            await close()

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def by_class(self) -> dict[str, int]:
        out = {"turns": 0, "searches": 0, "mem": 0, "other": 0}
        for t, n in self.calls.items():
            out[tool_class(t)] += n
        return out


def load_expected() -> dict:
    return json.loads((ROOT / "data" / "expected.json").read_text())


def order_prs(pr_ids: list[str], seed: int) -> list[str]:
    """Seeded shuffle of the non-dependent PRs; each dependent is placed right after its parent."""
    rng = random.Random(seed)
    free = [p for p in pr_ids if p not in PARENT]
    rng.shuffle(free)
    out: list[str] = []
    for p in free:
        out.append(p)
        for child in sorted(c for c, par in PARENT.items() if par == p and c in pr_ids):
            out.append(child)
    # a dependent whose parent is not in the subset still runs, at the end
    out += [p for p in pr_ids if p not in out]
    return out


def _get(card, key, default=None):
    if isinstance(card, dict):
        return card.get(key, default)
    return getattr(card, key, default)


def proposal_outcome(card) -> str | None:
    """The approver agent's own proposal (amendment 0b); tolerant of dict or list shapes."""
    ap = _get(card, "agent_proposals")
    if isinstance(ap, dict):
        if "outcome" in ap:
            return ap["outcome"]
        pick = ap.get("approver", None)
        if isinstance(pick, dict):
            return pick.get("outcome")
        return pick if isinstance(pick, str) else None
    if isinstance(ap, list):
        for item in reversed(ap):
            if isinstance(item, dict) and item.get("agent") == "approver" and item.get("proposal"):
                return str(item["proposal"])
        for item in reversed(ap):
            if isinstance(item, dict) and item.get("outcome"):
                return item["outcome"]
    return None


def score_card(card, exp: dict) -> dict:
    ver = _get(card, "verifier") or {}
    cited = sorted({c.get("learn_id") for c in (_get(card, "learnings_cited") or []) if isinstance(c, dict)})
    want = [exp["learning_cited"]] if exp.get("learning_cited") else []
    outcome = _get(card, "outcome")
    return {
        "pr_id": exp["pr_id"],
        "outcome": outcome,
        "expected": exp["expected_outcome"],
        "outcome_ok": outcome == exp["expected_outcome"],
        "clauses_ok": sorted(_get(card, "deciding_clauses") or []) == sorted(exp.get("deciding_clauses") or []),
        "proposal": proposal_outcome(card),
        "proposal_ok": proposal_outcome(card) == exp["expected_outcome"],
        "verifier_outcome": ver.get("outcome"),
        "verifier_ok": ver.get("outcome") == exp["expected_outcome"],
        "learnings_cited": cited,
        "cite_correct": bool(want) and want[0] in cited,
        "cite_spurious": (not want) and bool(cited),
        "matches_without_learning": outcome == exp.get("expected_without_learning"),
        "context_chars": sum(len(r.get("snippet") or "") for r in (_get(card, "retrievals") or []) if isinstance(r, dict)),
    }


def _rate(rows: list[dict], key: str) -> float:
    return sum(1 for r in rows if r[key]) / len(rows) if rows else 0.0


async def _run_arm(cfg, deps, arm: str, seed: int, pr_ids: list[str], expected: dict, as_of: date) -> dict:
    run_dir = Path(tempfile.mkdtemp(prefix=f"gb-bench-{arm}{seed}-"))
    try:
        rcfg = dataclasses.replace(cfg, out=run_dir, db_url=f"sqlite:///{run_dir}/ledger.db",
                                   policy_stuff=False)
        conn = deps.connect(rcfg.db_url)
        deps.seed(conn)
        m = CountingMeko(deps.make_meko(rcfg), block_search=(arm == "B"))
        # Learnings are judged on each PR's own business date, as in `make demo`; the file-wide as_of
        # (2026-09-01) predates L-01/L-02, so using it for every PR dropped every learning in arm A.
        pr_as_of = getattr(deps, "pr_as_of", None)
        rows: list[dict] = []
        t0 = time.perf_counter()
        try:
            for pr in order_prs(pr_ids, seed):
                day = pr_as_of(conn, pr) if pr_as_of else as_of
                learnings = [] if arm == "B" else await deps.active_learnings(m, day)
                card = await deps.decide_pr(rcfg, conn, m, pr, learnings=learnings)
                rows.append(score_card(card, expected[pr]))
                if arm == "A" and pr in OVERRIDE_AFTER:
                    await deps.apply_override(rcfg, m, OVERRIDE_AFTER[pr])
        finally:
            await m.close()
        wall = time.perf_counter() - t0
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)
    return {
        "arm": arm,
        "seed": seed,
        "prs": [r["pr_id"] for r in rows],
        "n_prs": len(rows),
        "outcome_accuracy": _rate(rows, "outcome_ok"),
        "clause_accuracy": _rate(rows, "clauses_ok"),
        "agent_proposal_accuracy": _rate(rows, "proposal_ok"),
        "verifier_accuracy": _rate(rows, "verifier_ok"),
        "learning_cited_correct": sum(1 for r in rows if r["cite_correct"]),
        "learning_cited_spurious": sum(1 for r in rows if r["cite_spurious"]),
        "agreement_with_expected_without_learning": _rate(rows, "matches_without_learning"),
        "context_chars": sum(r["context_chars"] for r in rows),
        "wall_seconds": round(wall, 4),
        "meko_calls_by_class": m.by_class(),
        "meko_calls_by_tool": dict(sorted(m.calls.items())),
        "context_search_blocked": m.blocked,
        "cost_inr": 0,
        "rows": rows,
    }


def _stats(vals: list[float]) -> dict:
    return {
        "mean": statistics.fmean(vals) if vals else None,
        "stdev": statistics.stdev(vals) if len(vals) >= 2 else None,
        "min": min(vals) if vals else None,
        "max": max(vals) if vals else None,
    }


def _method(cfg, lite: bool, n_prs: int, runs: int, seeds: list[int]) -> str:
    live = cfg.mode in ("live", "record")
    where = (
        f"Mode {cfg.mode}: both arms ran the full decision flow against live Meko on the 8 memory-sensitive "
        f"PRs ({', '.join(LITE_PRS)}); arm B gets no learnings and no override turns."
        if live and lite
        else f"Mode {cfg.mode} (fake/replay, no live Meko call): both arms ran on {n_prs} synthetic purchase requests."
    )
    return (
        f"{where} {runs} seeds per arm ({seeds[0]}..{seeds[-1]}); each seed shuffles the order of the "
        "non-dependent PRs and keeps PR-0012 before PR-0019 and PR-0026 before PR-0029/34/38. "
        "Arm A: agents with Meko memory (learnings from approved human overrides, context_search). "
        "Arm B: the same agents and the same prompts with memory retrieval off (empty learnings list, "
        "context_search blocked); no policy text is added. Both arms are scored "
        "against data/expected.json; the rules engine is the verifier. The agents' own proposal accuracy and the "
        "verifier outcome accuracy are reported separately. Synthetic data; no vendor figure is used."
    )


def write_chart(bench_dir: Path, per_arm: dict[str, list[dict]] | None = None) -> Path:
    """Write bench_dir/chart.svg; per_arm defaults to the run files in bench_dir/raw/ (redraws a committed bench)."""
    if per_arm is None:
        per_arm = {a: [json.loads(f.read_text()) for f in sorted((bench_dir / "raw").glob(f"{a}-*.json"))] for a in ARMS}
    chart = bar_chart(
        {
            "A outcome": [r["outcome_accuracy"] for r in per_arm["A"]],
            "B outcome": [r["outcome_accuracy"] for r in per_arm["B"]],
            "A clauses": [r["clause_accuracy"] for r in per_arm["A"]],
            "B clauses": [r["clause_accuracy"] for r in per_arm["B"]],
        },
        title="Accuracy vs answer key: Meko memory (A) and no memory (B)",
        colours=CHART_COLOURS,
    )
    (bench_dir / "chart.svg").write_text(chart)
    return bench_dir / "chart.svg"


def run_bench(cfg, runs: int = 10, seed: int = 1) -> Path:
    deps = _load_deps()
    exp = load_expected()
    expected = {r["pr_id"]: r for r in exp["requests"]}
    as_of = date.fromisoformat(exp["as_of"])
    lite = os.environ.get("GB_BENCH_LITE", "0") == "1"
    pr_ids = list(LITE_PRS) if lite else list(expected)
    seeds = list(range(seed, seed + runs))
    bench_dir = Path(cfg.out) / "bench"
    raw_dir = bench_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    per_arm: dict[str, list[dict]] = {a: [] for a in ARMS}
    for arm in ARMS:
        for seed in seeds:
            res = asyncio.run(_run_arm(cfg, deps, arm, seed, pr_ids, expected, as_of))
            (raw_dir / f"{arm}-{seed}.json").write_text(json.dumps(res, indent=1, sort_keys=True))
            per_arm[arm].append(res)

    metrics = ["outcome_accuracy", "clause_accuracy", "agent_proposal_accuracy", "verifier_accuracy",
               "agreement_with_expected_without_learning", "context_chars"]
    arms_out = {}
    for arm, rs in per_arm.items():
        arms_out[arm] = {
            "label": "A: Meko memory" if arm == "A" else "B: same prompts, memory retrieval off",
            "runs": len(rs),
            "seeds": [r["seed"] for r in rs],
            "metrics": {k: _stats([r[k] for r in rs]) for k in metrics},
            "learning_cited_correct": _stats([r["learning_cited_correct"] for r in rs]),
            "learning_cited_spurious": _stats([r["learning_cited_spurious"] for r in rs]),
            "meko_calls_by_class_total": {
                c: sum(r["meko_calls_by_class"][c] for r in rs) for c in ("turns", "searches", "mem", "other")
            },
            "context_search_blocked_total": sum(r["context_search_blocked"] for r in rs),
            "cost_inr": 0,
        }
    summary = {
        "mode": cfg.mode,
        "subset": "bench-lite 8 PRs" if lite else "all PRs in expected.json",
        "n_prs": len(pr_ids),
        "runs_per_arm": runs,
        "seeds": seeds,
        "method": _method(cfg, lite, len(pr_ids), runs, seeds),
        "units": {
            "context_chars": "chars, not tokens" if getattr(cfg, "llm", "off") == "off" else "chars (LLM on; token counts are in the cards)",
            "wall_seconds": "kept per run in raw/ only; not compared across arms (arm B makes fewer Meko calls, so time is not like for like)",
            "cost": "Rs 0 (free tier)",
        },
        "arms": arms_out,
    }
    (bench_dir / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True))
    write_chart(bench_dir, per_arm)
    return bench_dir / "summary.json"
