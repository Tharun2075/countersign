#!/usr/bin/env python3
"""Zero-quota preflight for one live bench seed (bench seed 1/2).

Runs `python -m countersign bench --runs 1 --seed S` with GB_BENCH_LITE=1 (arms A and B, 8 PRs) in fake Meko in a
child process, on a temp copy of the quota ledger. Claude is never called: GB_LLM=claude builds every prompt the
live run would send, and llm._live is stubbed to record the prompt and answer with no picks (outside fake mode
GB_PICK_SEARCHES=0 stops a pick from adding a search, so the charged counts do not depend on the model).

Checks, each FAIL ending with "Fix: <exact change>":
  counts    charged turns/searches/mem per arm and total; refuse over --max-turns / --max-searches and over what is
            left of the bench phase cap and the lifetime cap in the real ledger
  control   arm B has no memory: no context_search reaches Meko, no memory_* read, no learnings and no memory refs
            in any prompt, and no '## Full policy' in any prompt (either arm)
  payloads  tools/check_live_payloads.py rules on every bench Meko call (GB_CALL_MANIFEST)
  paths     the record fixtures dir and the out dir of the live run are new and never fixtures/meko
  ledger    the real ledger line count is the same after the preflight

    tools/preflight_bench.py --seed 1 --max-turns 96 --max-searches 20 \
        --record-fixtures ../quota/bench-seed1-fx --out ../quota/bench-seed1-out
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEMORY_READS = ("memory_search", "memory_get", "memory_list")
MEMORY_REFS = ("mem:", "kb:learnings")
METRICS = ("turns", "searches", "mem", "datapacks")


def _lines(p: Path) -> int:
    return sum(1 for ln in p.read_text().splitlines() if ln.strip()) if p.exists() else 0


def _cost(tool: str) -> dict:
    sys.path.insert(0, str(ROOT))
    from countersign.meko.quota import cost
    return cost(tool)


def tally(calls: list[dict]) -> dict[str, dict[str, int]]:
    """Charged units per arm and in total, from the child's call log ({"arm", "tool"} rows)."""
    out: dict[str, dict[str, int]] = {"total": dict.fromkeys(METRICS, 0)}
    for c in calls:
        arm = out.setdefault(str(c.get("arm")), dict.fromkeys(METRICS, 0))
        for k, v in _cost(c["tool"]).items():
            arm[k] = arm.get(k, 0) + v
            out["total"][k] = out["total"].get(k, 0) + v
    return out


def check_counts(tot: dict, max_turns: int, max_searches: int, left: dict | None = None) -> list[str]:
    fails = []
    if tot["turns"] > max_turns:
        fails.append(f"seed would charge {tot['turns']} turns > --max-turns {max_turns}. Fix: cut the PR set or "
                     f"agents until the fake count is <= {max_turns}; raise the cap only with an explicit OK")
    if tot["searches"] > max_searches:
        fails.append(f"seed would charge {tot['searches']} searches > --max-searches {max_searches}. Fix: cut "
                     f"context_search calls (keep GB_PICK_SEARCHES=0) until the fake count is <= {max_searches}")
    if tot.get("datapacks"):
        fails.append(f"bench creates {tot['datapacks']} datapacks. Fix: bench must reuse the recorded datapack")
    for k, room in (left or {}).items():
        if tot.get(k, 0) > room:
            fails.append(f"bench {k} {tot.get(k, 0)} > {room} left under the {k} cap in the real ledger. Fix: raise "
                         f"PHASE_CAPS['bench']['{k}'] in countersign/config.py with a dated note, or run fewer PRs")
    return fails


def check_control(calls: list[dict], prompts: list[dict], blocked_b: int | None = None) -> list[str]:
    """Arm B really has no memory; no arm gets the whole policy text."""
    fails = []
    b_calls = [c for c in calls if c.get("arm") == "B"]
    cs = sum(1 for c in b_calls if c["tool"] == "context_search")
    if cs:
        fails.append(f"arm B sent {cs} context_search calls to Meko. Fix: keep CountingMeko(block_search=(arm == 'B')) "
                     f"in countersign/bench.py _run_arm and route every search through it")
    mr = sorted({c["tool"] for c in b_calls if c["tool"] in MEMORY_READS})
    if mr:
        fails.append(f"arm B read memory ({', '.join(mr)}). Fix: arm B gets learnings=[] and no active_learnings / "
                     f"apply_override call in countersign/bench.py _run_arm")
    full = sorted({f"{p.get('arm')}:{p.get('agent')}" for p in prompts if p.get("full_policy")})
    if full:
        fails.append(f"'## Full policy' in prompts {', '.join(full)}. Fix: _run_arm must pass policy_stuff=False "
                     f"(dataclasses.replace in countersign/bench.py) and GB_POLICY_STUFF must be unset")
    b_prompts = [p for p in prompts if p.get("arm") == "B"]
    learn = sorted({p.get("agent") for p in b_prompts if p.get("learnings")})
    if learn:
        fails.append(f"arm B prompts carry learnings ({', '.join(learn)}). Fix: arm B must call decide_pr with "
                     f"learnings=[] in countersign/bench.py _run_arm")
    refs = sorted({r for p in b_prompts for r in p.get("memory_refs", [])})
    if refs:
        fails.append(f"arm B prompts carry memory refs {refs[:3]}. Fix: drop mem:/kb:learnings facts from arm B "
                     f"(agents/base.py prompt memory=False) before the bench runs live")
    if not b_prompts:
        fails.append("no arm B prompt was built, so the control check proved nothing. Fix: run the child with "
                     "GB_LLM=claude (llm._live stubbed) so every agent prompt is built")
    if blocked_b is not None and blocked_b == 0 and not cs:
        print("WARN arm B blocked 0 context_search calls (arm A may not search either)")
    return fails


def scan_prompt(prompt: str) -> dict:
    req = prompt.split("\n## Request\n", 1)[-1].split("\n## Full policy\n", 1)[0]
    try:
        body = json.loads(req)
    except ValueError:
        body = {}
    facts = body.get("facts") or [] if isinstance(body, dict) else []
    return {"full_policy": "## Full policy" in prompt,
            "learnings": bool(isinstance(body, dict) and body.get("learnings")),
            "memory_refs": [str(f.get("ref")) for f in facts
                            if isinstance(f, dict) and str(f.get("ref") or "").startswith(MEMORY_REFS)],
            "chars": len(prompt)}


def check_paths(record_fixtures: str | None, out: str | None) -> list[str]:
    fails = []
    protected = (ROOT / "fixtures").resolve()
    for name, d in (("--record-fixtures", record_fixtures), ("--out", out)):
        if not d:
            continue
        p = Path(d).resolve()
        if p == protected or protected in p.parents:
            fails.append(f"{name} {p} is inside fixtures/. Fix: point GB_FIXTURES/GB_OUT at a new dir outside the "
                         f"repo, e.g. quota/bench-seed1-fx and quota/bench-seed1-out")
        elif p.exists() and any(p.iterdir()):
            fails.append(f"{name} {p} already has files; a record run truncates <dir>/<scenario>.jsonl. Fix: use a "
                         f"new empty dir (add a timestamp to the name)")
    return fails


def check_payloads(manifest: Path) -> tuple[list[str], list[str], int]:
    spec = importlib.util.spec_from_file_location("clp", ROOT / "tools" / "check_live_payloads.py")
    clp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(clp)
    rows = [(i, json.loads(ln)) for i, ln in enumerate(manifest.read_text().splitlines(), 1) if ln.strip()] \
        if manifest.exists() else []
    fails, warns, _tools = clp.check_rows(rows)
    if not rows:
        fails = ["no bench call reached the manifest. Fix: the child must export GB_CALL_MANIFEST"]
    return [f if "Fix:" in f else f"payload {f}. Fix: shrink the call args under the check_live_payloads limits"
            for f in fails], warns, len(rows)


# ---------------------------------------------------------------- child: the fake bench run
def child(work: Path, seed: int) -> int:
    sys.path.insert(0, str(ROOT))
    from countersign import bench, llm
    from countersign.meko import client
    from countersign.__main__ import main

    log: dict = {"calls": [], "prompts": [], "exc": None}
    cur = {"arm": None}
    run_arm, call = bench._run_arm, client.Meko.call

    async def _run_arm(cfg, deps, arm, *a, **k):
        cur["arm"] = arm
        return await run_arm(cfg, deps, arm, *a, **k)

    async def _call(self, tool, args=None):
        log["calls"].append({"arm": cur["arm"], "tool": tool})
        return await call(self, tool, args)

    def _live(agent, prompt, tools, model):
        log["prompts"].append({"arm": cur["arm"], "agent": agent, **scan_prompt(prompt)})
        return {"json": None, "input_tokens": 0, "output_tokens": 0, "model": model}

    bench._run_arm, client.Meko.call, llm._live = _run_arm, _call, _live
    with open(os.devnull, "w") as null:
        stdout, sys.stdout = sys.stdout, null
        try:
            log["rc"] = main(["bench", "--runs", "1", "--seed", str(seed)])
        except BaseException as e:  # noqa: BLE001 - reported, not hidden
            log["exc"] = f"{type(e).__name__}: {str(e)[:300]}"
        finally:
            sys.stdout = stdout
    raw = Path(os.environ["GB_OUT"]) / "bench" / "raw"
    log["blocked"] = {a: json.loads(p.read_text()).get("context_search_blocked")
                      for a in ("A", "B") if (p := raw / f"{a}-{seed}.json").exists()}
    (work / "child.json").write_text(json.dumps(log, default=str))
    return 0


def _env(work: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GB_", "MEKO_", "ANTHROPIC_", "AMP_"))}
    env.update(PYTHONPATH=str(ROOT), MEKO_MODE="fake", GB_LLM="claude", GB_BENCH_LITE="1", GB_COUNTERFACTUAL="0",
               GB_OUT=str(work / "out"), GB_DB_URL=f"sqlite:///{work}/out/ledger.db", GB_QUOTA_PHASE="bench",
               GB_QUOTA_FILE=str(work / "ledger.jsonl"), GB_CALL_MANIFEST=str(work / "manifest.jsonl"),
               GB_FIXTURES=str(work / "fx"), GB_SCENARIO="bench")
    return env


def _room(ledger: Path) -> dict:
    """Units left in the bench phase and in the lifetime cap of the real ledger (the tighter of the two)."""
    sys.path.insert(0, str(ROOT))
    from countersign.config import PHASE_CAPS
    from countersign.meko import quota
    rows = quota._rows(ledger)
    used_p, used_all = quota._sum(rows, "bench"), quota._sum(rows)
    return {k: min(PHASE_CAPS["bench"][k] - used_p.get(k, 0), quota._lifetime_cap(k) - used_all.get(k, 0))
            for k in ("turns", "searches", "mem")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--max-turns", type=int, default=96)
    ap.add_argument("--max-searches", type=int, default=20)
    ap.add_argument("--record-fixtures", default=None, help="GB_FIXTURES of the live run (must be new, not fixtures/)")
    ap.add_argument("--out", default=None, help="GB_OUT of the live run (must be new, not fixtures/)")
    ap.add_argument("--ledger", default=None, help="real quota ledger (default: countersign.config.quota_path())")
    ap.add_argument("--keep", default=None, help="copy child.json and manifest.jsonl here")
    ap.add_argument("--_child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--_work", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a._child:
        return child(Path(a._work), a.seed)
    sys.path.insert(0, str(ROOT))
    from countersign import config
    ledger = Path(a.ledger) if a.ledger else config.quota_path()
    if not ledger.is_absolute() or not ledger.exists():
        print(f"FAIL ledger {ledger} missing or relative. Fix: export GB_QUOTA_FILE=<absolute shared ledger>")
        return 2
    before = _lines(ledger)
    fails = check_paths(a.record_fixtures, a.out)
    work = Path(tempfile.mkdtemp(prefix="gb-preflight-bench-"))
    try:
        shutil.copy2(ledger, work / "ledger.jsonl")
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--seed", str(a.seed), "--_child",
                            "--_work", str(work)], cwd=ROOT, env=_env(work), capture_output=True, text=True)
        if r.returncode != 0 or not (work / "child.json").exists():
            print(f"FAIL fake bench child crashed rc={r.returncode}: {(r.stderr or '').strip().splitlines()[-1:]}. "
                  f"Fix: run MEKO_MODE=fake GB_BENCH_LITE=1 python -m countersign bench --runs 1 --seed {a.seed}")
            return 1
        log = json.loads((work / "child.json").read_text())
        if log.get("exc") or log.get("rc") not in (0, None):
            fails.append(f"fake bench failed rc={log.get('rc')} {log.get('exc') or ''}. Fix: make "
                         f"MEKO_MODE=fake GB_BENCH_LITE=1 python -m countersign bench --runs 1 --seed {a.seed} pass first")
        t = tally(log["calls"])
        for arm in ("A", "B", "total"):
            c = t.get(arm, dict.fromkeys(METRICS, 0))
            print(f"counts seed {a.seed} {arm}: {c['turns']} t / {c['searches']} s / {c['mem']} mem / "
                  f"{c['datapacks']} dp")
        print(f"context_search blocked in arm B: {log.get('blocked', {}).get('B')}; prompts built: "
              f"{len(log['prompts'])} (A {sum(p['arm'] == 'A' for p in log['prompts'])}, "
              f"B {sum(p['arm'] == 'B' for p in log['prompts'])})")
        room = _room(ledger)
        print(f"room left (bench phase and lifetime): {room['turns']} t / {room['searches']} s / {room['mem']} mem")
        fails += check_counts(t["total"], a.max_turns, a.max_searches, room)
        cf = check_control(log["calls"], log["prompts"], log.get("blocked", {}).get("B"))
        print(f"control check: {'PASS' if not cf else 'FAIL'}")
        fails += cf
        pf, pw, n = check_payloads(work / "manifest.jsonl")
        print(f"payload check: {n} calls, {len(pf)} fail, {len(pw)} warn")
        for w in pw[:5]:
            print(f"WARN {w}")
        fails += pf
        if a.keep:
            k = Path(a.keep)
            k.mkdir(parents=True, exist_ok=True)
            for n_ in ("child.json", "manifest.jsonl"):
                if (work / n_).exists():
                    shutil.copy2(work / n_, k / n_)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if _lines(ledger) != before:
        fails.append(f"REAL LEDGER MOVED {before} -> {_lines(ledger)}. Fix: stop everything; find the writer")
    print(f"real ledger {ledger}: {before} -> {_lines(ledger)} lines")
    for f in fails:
        print(f"FAIL {f}")
    print("PREFLIGHT BENCH PASS" if not fails else f"PREFLIGHT BENCH FAIL ({len(fails)})")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
