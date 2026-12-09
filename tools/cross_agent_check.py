#!/usr/bin/env python3
"""Cross-agent proof for learning L-01: one agent writes it, a different agent reads it later and changes its call.

Checks, all offline (zero Meko quota):
  1. Author: the recorded Meko session (fixtures/meko/demo.jsonl) holds a memory_add for L-01
     with agent_id gb-approver and run_id PR-0012 (the override's PR).
  2. Reader: a replay demo (MEKO_MODE=replay, GB_LLM=replay) of the same recording gives a PR-0019
     card where gb-policy cites L-01 and the card cites the same memory id from step 1.
  3. Order: PR-0019 is decided after PR-0012 in the same run.
  4. Effect: a deterministic run (MEKO_MODE=fake, GB_LLM=off) shows gb-policy's proposal on PR-0019
     before memory differs from its proposal after memory.

Each demo writes to its own temp folder (GB_OUT, GB_DB_URL), so out/ is never touched.
Exit 0 when every check passes; otherwise exit 1 and print a "Fix:" line per failure.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "fixtures" / "meko" / "demo.jsonl"
LEARN_ID, AUTHOR, READER, SOURCE_PR, LATER_PR = "L-01", "gb-approver", "gb-policy", "PR-0012", "PR-0019"
fails: list[str] = []


def check(ok: bool, name: str, detail: str, fix: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
    if not ok:
        fails.append(f"Fix: {fix}")


def author_record() -> dict:
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    for line in lines:
        r = json.loads(line)
        a = r.get("args") or {}
        meta = a.get("metadata") or {}
        if isinstance(meta, str):
            meta = json.loads(meta or "{}")
        if r.get("tool") == "memory_add" and meta.get("learn_id") == LEARN_ID:
            res = r.get("result") or {}
            hits = res.get("results") or [res] if isinstance(res, dict) else []
            mid = next((h.get("id") for h in hits if isinstance(h, dict) and h.get("id")), None)
            later = next((json.loads(x)["seq"] for x in lines if f'"run_id": "{LATER_PR}"' in x), None)
            return {"seq": r.get("seq"), "later_seq": later, "agent_id": a.get("agent_id"), "run_id": a.get("run_id"), "memory_id": mid}
    return {}


def run_demo(tmp: Path, mode: str, llm: str) -> dict:
    out = tmp / f"out-{mode}"
    env = {**os.environ, "MEKO_MODE": mode, "GB_LLM": llm, "GB_OUT": str(out),
           "GB_DB_URL": f"sqlite:///{tmp}/ledger-{mode}.db"}
    p = subprocess.run([sys.executable, "-m", "countersign", "demo"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    tail = (p.stdout + p.stderr).strip().splitlines()[-1:] or [f"exit {p.returncode}"]
    run = {"rc": p.returncode, "tail": tail[0][:160], "out": out}
    for slug in (SOURCE_PR, LATER_PR):
        f = out / "cards" / f"{slug}.json"
        run[slug] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    return run


def proposal(card: dict, agent: str) -> dict:
    return next((p for p in card.get("agent_proposals", []) if p.get("agent_id") == agent), {})


def main() -> int:
    a = author_record()
    check(a.get("agent_id") == AUTHOR and a.get("run_id") == SOURCE_PR,
          "author", f"fixture seq {a.get('seq')} memory_add {LEARN_ID} by {a.get('agent_id')} on {a.get('run_id')}",
          f"re-record so learn.apply_override writes {LEARN_ID} with agent_id={AUTHOR}, run_id={SOURCE_PR}")
    tmp = Path(tempfile.mkdtemp(prefix="cross-agent."))
    try:
        rep = run_demo(tmp, "replay", "replay")
        check(rep["rc"] == 0, "replay demo", rep["tail"], "make demo must pass in replay mode first")
        card = rep[LATER_PR]
        pol = proposal(card, READER)
        cited = next((c for c in card.get("learnings_cited", []) if c.get("learn_id") == LEARN_ID), {})
        mid = cited.get("memory_id")
        check(LEARN_ID in (pol.get("learning_ids") or []), "reader",
              f"{READER} on {LATER_PR} learning_ids={pol.get('learning_ids')}",
              f"agent_checks must pass {LEARN_ID} to {READER} on {LATER_PR}")
        check(bool(mid) and a.get("memory_id") == mid and cited.get("source_pr") == SOURCE_PR,
              "memory id cited", f"{LATER_PR} cites {LEARN_ID} memory_id={mid} source_pr={cited.get('source_pr')}"
              f" (author record memory_id={a.get('memory_id')})",
              "learnings_cited must carry the memory id returned by memory_add")
        s0, s1 = a.get("seq"), a.get("later_seq")
        check(bool(rep[SOURCE_PR]) and s0 is not None and s1 is not None and s0 < s1, "order",
              f"{LEARN_ID} written at fixture seq {s0}, first {LATER_PR} call at seq {s1}",
              f"{LATER_PR} must be decided after {SOURCE_PR} wrote {LEARN_ID}")
        det = run_demo(tmp, "fake", "off")
        dpol = proposal(det[LATER_PR], READER)
        before, after = dpol.get("proposal_before_memory"), dpol.get("proposal_after_memory", dpol.get("proposal"))
        check(det["rc"] == 0 and before and after and before != after, "effect",
              f"{READER} on {LATER_PR}: before memory={before} -> after memory={after} (MEKO_MODE=fake GB_LLM=off)",
              f"{READER} must change its proposal on {LATER_PR} once {LEARN_ID} is in memory")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for f in fails:
        print(f)
    print("OK cross-agent L-01" if not fails else f"FAILED {len(fails)} check(s)")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
