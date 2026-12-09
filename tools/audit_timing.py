#!/usr/bin/env python3
"""Audit-evidence timing: how long it takes to answer fixed audit questions from the evidence a run leaves.

Software timing, not a user study. Builds one fresh demo (MEKO_MODE=fake, GB_LLM=off: zero Meko quota, no model
call) in a temp folder, then answers 24 fixed questions straight from out/cards/*.json, revocations.json and the
hash chain, 10 reps each (files re-read every rep). Answers are scored against data/expected.json.

Usage: python3 tools/audit_timing.py [--reps 10]   -> results/audit-timing/summary.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results" / "audit-timing"
PRS = [f"PR-{n:04d}" for n in range(1, 41, 2)]  # 20 fixed requests, every other one


def card(out: Path, pr: str) -> dict:
    return json.loads((out / "cards" / f"{pr}.json").read_text(encoding="utf-8"))


def questions(exp: dict, env: dict) -> list[tuple[str, callable, object]]:
    qs = []
    for pr in PRS:
        e = exp[pr]
        want = (e["expected_outcome"], sorted(e["deciding_clauses"]), e.get("escalate_to"))

        def ask(out, pr=pr, e=e):
            c = card(out, pr)
            return (c["outcome"], sorted(c["deciding_clauses"]), c.get("escalate_to") if e.get("escalate_to") else None)
        qs.append((f"What was decided on {pr}, under which clauses, and who decides next?", ask, want))

    want_l01 = sorted(p for p, e in exp.items() if e.get("learning_cited") == "L-01")

    def l01(out):
        hits = []
        for f in (out / "cards").glob("PR-*.json"):
            c = json.loads(f.read_text(encoding="utf-8"))
            if "." not in c["pr_id"] and any(x.get("learn_id") == "L-01" for x in c.get("learnings_cited", [])):
                hits.append(c["pr_id"])
        return sorted(hits)
    qs.append(("Which decisions cited learning L-01?", l01, want_l01))

    def l01_source(out):
        x = next(x for x in card(out, "PR-0019")["learnings_cited"] if x["learn_id"] == "L-01")
        return (x["source_pr"], x["source_override"], bool(x.get("memory_id")))
    qs.append(("Where did the L-01 rule used on PR-0019 come from?", l01_source, ("PR-0012", "OV-01", True)))

    want_blast = sorted(p for p, e in exp.items() if e.get("learning_cited") == "L-02" and e.get("expected_after_revocation"))

    def blast(out):
        if "L-02" not in json.loads((out / "revocations.json").read_text(encoding="utf-8")):
            return []
        hits = []
        for f in (out / "cards").glob("PR-*.r*.json"):
            c = json.loads(f.read_text(encoding="utf-8"))
            if "L-02" in json.dumps(c.get("reopened_by")):
                hits.append(c["pr_id"].split(".")[0])
        return sorted(hits)
    qs.append(("Which decisions were reopened when L-02 was revoked?", blast, want_blast))

    def verify(out):
        return subprocess.run([sys.executable, "-m", "countersign", "verify"], cwd=ROOT, env=env,
                              capture_output=True, text=True).returncode == 0
    qs.append(("Is the audit chain intact (countersign verify)?", verify, True))
    return qs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=10)
    a = ap.parse_args()
    exp = {r["pr_id"]: r for r in json.loads((ROOT / "data" / "expected.json").read_text())["requests"]}
    tmp = Path(tempfile.mkdtemp(prefix="audit-timing."))
    out = tmp / "out"
    env = {**os.environ, "MEKO_MODE": "fake", "GB_LLM": "off", "GB_OUT": str(out),
           "GB_DB_URL": f"sqlite:///{tmp}/ledger.db"}
    try:
        p = subprocess.run([sys.executable, "-m", "countersign", "demo"], cwd=ROOT, env=env, capture_output=True, text=True)
        if p.returncode:
            sys.exit(f"demo failed rc={p.returncode}. Fix: run `make demo` and repair it first")
        rows = []
        for text, fn, want in questions(exp, env):
            ms, got = [], None
            for _ in range(a.reps):
                t = time.perf_counter()
                got = fn(out)
                ms.append((time.perf_counter() - t) * 1000)
            ms.sort()
            ok = json.loads(json.dumps(got)) == json.loads(json.dumps(want))
            rows.append({"question": text, "correct": ok, "median_ms": round(statistics.median(ms), 3),
                         "p95_ms": round(ms[min(len(ms) - 1, int(round(0.95 * (len(ms) - 1))))], 3),
                         **({} if ok else {"got": got, "want": want})})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    meds = sorted(r["median_ms"] for r in rows)
    summary = {"label": "software timing, not a user study", "mode": "MEKO_MODE=fake GB_LLM=off (one fresh demo run)",
               "questions": len(rows), "reps": a.reps, "correct": sum(r["correct"] for r in rows),
               "median_of_medians_ms": round(statistics.median(meds), 3),
               "max_p95_ms": max(r["p95_ms"] for r in rows), "rows": rows}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"correct {summary['correct']}/{len(rows)}  median {summary['median_of_medians_ms']} ms  "
          f"max p95 {summary['max_p95_ms']} ms")
    for r in rows:
        if not r["correct"]:
            print("WRONG", r["question"], "got", r["got"], "want", r["want"])
    return 0 if summary["correct"] == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
