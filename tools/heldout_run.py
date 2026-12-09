#!/usr/bin/env python3
"""Score the frozen held-out set (heldout/) in both arms. Synthetic held-out, wiring evidence, not live Meko efficacy.

Each run seeds a temp database with the 40 shipped requests plus the 20 held-out ones, replays the 40 shipped
requests first (arm A applies the two human overrides, so L-01 exists), then decides the held-out requests on their
own November dates. Only the held-out rows are scored, against heldout/expected.json (labelled before any run).
Forces MEKO_MODE=fake and GB_LLM=off: zero Meko quota, no model call.

Usage: python3 tools/heldout_run.py [--runs 10] [--seed 1]   -> results/heldout/
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELD = ROOT / "heldout"
OUT = ROOT / "results" / "heldout"
os.environ["MEKO_MODE"], os.environ["GB_LLM"] = "fake", "off"
sys.path.insert(0, str(ROOT))

from countersign import bench, config, db, llm  # noqa: E402
seed_mod = db._seed

METRICS = ("outcome_ok", "clauses_ok", "proposal_ok", "verifier_ok", "matches_without_learning")


def merged_data_dir() -> Path:
    """Copy data/ to a temp dir and append the held-out rows to the two request CSVs."""
    tmp = Path(tempfile.mkdtemp(prefix="heldout-data."))
    shutil.copytree(ROOT / "data", tmp / "data")
    for name in ("purchase_requests.csv", "purchase_request_lines.csv"):
        rows = [l for l in (HELD / name).read_text().splitlines()[2:] if l.strip()]
        with open(tmp / "data" / name, "a") as f:
            f.write("\n".join(rows) + "\n")
    return tmp


def check_frozen(exp: dict) -> None:
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    bad = [n for n, h in exp["csv_sha256"].items() if sha(HELD / n) != h]
    if sha(ROOT / exp["policy_file"]) != exp["policy_sha256"]:
        bad.append(exp["policy_file"])
    if bad:
        sys.exit(f"held-out set changed since it was frozen: {bad}. Fix: restore heldout/ and the policy from git")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    held = json.loads((HELD / "expected.json").read_text())
    check_frozen(held)
    held_exp = {r["pr_id"]: r for r in held["requests"]}
    shipped = bench.load_expected()
    expected = {r["pr_id"]: r for r in shipped["requests"]} | held_exp
    tmp = merged_data_dir()
    ship_order = bench.order_prs

    def order(pr_ids, seed):
        rest = [p for p in pr_ids if p in held_exp]
        random.Random(seed).shuffle(rest)
        return ship_order([p for p in pr_ids if p not in held_exp], seed) + rest

    def seed_db(conn):
        seed_mod.apply_schema(conn)
        seed_mod.load_all(conn, "qmark" if db.is_sqlite(conn) else "format", data_dir=str(tmp / "data"))

    bench.order_prs = order
    deps = bench._load_deps()
    deps.seed = seed_db
    llm.configure("off")
    cfg = config.load()
    seeds = list(range(a.seed, a.seed + a.runs))
    raw_dir = OUT / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    summary = {"label": "synthetic held-out, wiring evidence, not live Meko efficacy", "mode": "MEKO_MODE=fake GB_LLM=off",
               "held_out_prs": len(held_exp), "seeds": seeds, "arms": {}, "frozen_commit": frozen_commit(),
               "policy_sha256": held["policy_sha256"], "misses": []}
    try:
        for arm in bench.ARMS:
            per = {k: [] for k in METRICS + ("cite_correct", "cite_spurious")}
            for s in seeds:
                res = asyncio.run(bench._run_arm(cfg, deps, arm, s, list(expected), expected,
                                                 date.fromisoformat(shipped["as_of"])))
                rows = [r for r in res["rows"] if r["pr_id"] in held_exp]
                (raw_dir / f"{arm}-{s}.json").write_text(json.dumps(rows, indent=1, sort_keys=True))
                for k in METRICS:
                    per[k].append(sum(1 for r in rows if r[k]) / len(rows))
                for k in ("cite_correct", "cite_spurious"):
                    per[k].append(sum(1 for r in rows if r[k]))
                summary["misses"] += [f"{arm} seed {s} {r['pr_id']}: got {r.get('outcome')} want {r['expected']}"
                                      f" clauses_ok={r['clauses_ok']}" for r in rows
                                      if not (r["outcome_ok"] and r["clauses_ok"])]
            summary["arms"][arm] = {k: {"mean": round(statistics.fmean(v), 4), "min": min(v), "max": max(v)}
                                    for k, v in per.items()}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    for arm, m in summary["arms"].items():
        print(arm, {k: v["mean"] for k, v in m.items()})
    print(f"misses: {len(summary['misses'])}")
    return 0


def frozen_commit() -> str:
    p = subprocess.run(["git", "log", "-1", "--format=%h %cI", "--", "heldout/expected.json"], cwd=ROOT,
                       capture_output=True, text=True)
    return p.stdout.strip()


if __name__ == "__main__":
    sys.exit(main())
