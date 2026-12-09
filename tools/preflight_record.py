#!/usr/bin/env python3
"""Zero-quota preflight for a resumed `make record SCENARIO=demo`.

Phase A replays the recorded prefix through the real record path (GB_RECORD_RESUME=1, GB_LLM=record) on a
temp copy of fixtures/meko and of the quota ledger. The live Meko transport and the live Claude call are
stubbed: the first call the prefix cannot serve stops the run before any network. Phase B runs the same story
in fake mode and counts what the rest of the run will charge. Each phase runs in its own process because the
transport cursors and the llm cache are module globals.

    tools/preflight_record.py --resume --prefix-lines 505 --expect-turns 67 --expect-max-searches 63

Exit 0 only when every check passes; every FAIL line ends with "Fix: <exact change>".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ("demo.jsonl", "llm-demo.jsonl", "ids.json", "setup-trace.json")
PR_RE = re.compile(r"PR-\d{4}")


class PreflightStop(BaseException):
    """BaseException so the orchestrator's `except Exception` handlers cannot swallow it."""


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _lines(p: Path) -> int:
    return sum(1 for ln in p.read_text().splitlines() if ln.strip()) if p.exists() else 0


def _md(args: dict) -> dict:
    md = args.get("metadata")
    try:
        md = json.loads(md) if isinstance(md, str) else md
    except ValueError:
        md = None
    return md if isinstance(md, dict) else {}


def _instrument(log: dict) -> None:
    """Track the PR and step every Meko call belongs to, and every facts sha the orchestrator computes."""
    from countersign import orchestrator
    from countersign.meko import client, transport

    cur = log.setdefault("cur", {"pr": None, "step": None})
    run_step, facts_sha, call = orchestrator._run_step, orchestrator.facts_sha, client.Meko.call

    async def _run_step(ctx, name):
        cur.update(pr=ctx.pr_id, step=name)
        return await run_step(ctx, name)

    def _facts_sha(facts):
        s = facts_sha(facts)
        log.setdefault("facts", []).append({"pr": cur["pr"], "step": cur["step"], "sha": s})
        return s

    async def _call(self, tool, args=None):
        a = dict(args or {})
        pr = (_md(a).get("pr_id") or a.get("run_id") or (PR_RE.search(json.dumps(a, default=str)) or [None])[0]
              or cur["pr"])
        log.setdefault("calls", []).append({"tool": tool, "pr": pr, "step": cur["step"],
                                            "args_key": transport.args_key(tool, a)})
        return await call(self, tool, args)

    orchestrator._run_step, orchestrator.facts_sha, client.Meko.call = _run_step, _facts_sha, _call


def run_a(work: Path) -> dict:
    from countersign import llm
    from countersign.meko import client, quota, transport
    from countersign.__main__ import main

    log: dict = {"llm_new": [], "charged": [], "exc": None}
    _instrument(log)

    async def _send(self, tool, args):
        log["first_new"] = {"tool": tool, "args_key": transport.args_key(tool, args), "agent_md": _md(args).get("agent"),
                            "step_md": _md(args).get("step"), "pr": log["cur"]["pr"], "step": log["cur"]["step"]}
        raise PreflightStop(tool)

    def _live(agent, prompt, tools, model):
        log["llm_new"].append({"agent": agent, "pr": log["cur"]["pr"]})
        return {"json": None, "input_tokens": 0, "output_tokens": 0, "model": model}

    charge = client.quota.charge

    def _charge(cfg, tool):
        log["charged"].append(tool)
        return charge(cfg, tool)

    transport.LiveTransport.send, llm._live, client.quota.charge = _send, _live, _charge
    assert client.quota is quota
    try:
        log["rc"] = main(["live", "record", "--scenario", "demo"])
    except PreflightStop:
        log["rc"] = "stopped"
    except Exception as e:  # noqa: BLE001 - reported, not hidden
        log["exc"] = f"{type(e).__name__}: {str(e)[:300]}"
    calls = log.get("calls", [])
    log["n_calls"] = len(calls)
    log["matched"] = len(calls) - 1 if "first_new" in log else len(calls)
    return log


def run_b(work: Path) -> dict:
    from countersign.__main__ import main

    log: dict = {"exc": None}
    _instrument(log)
    try:
        log["rc"] = main(["demo"])
    except Exception as e:  # noqa: BLE001
        log["exc"] = f"{type(e).__name__}: {str(e)[:300]}"
    return log


def child(phase: str, work: Path) -> int:
    sys.path.insert(0, str(ROOT))
    with open(os.devnull, "w") as null:
        stdout, sys.stdout = sys.stdout, null       # the demo prints per-card lines: keep the report short
        try:
            log = run_a(work) if phase == "a" else run_b(work)
        finally:
            sys.stdout = stdout
    (work / f"phase-{phase}.json").write_text(json.dumps(log, default=str))
    return 0


def _env(work: Path, phase: str) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GB_", "MEKO_", "ANTHROPIC_", "AMP_"))}
    env.update(GB_FIXTURES=str(work / "fx"), GB_SCENARIO="demo", GB_COUNTERFACTUAL="0", PYTHONPATH=str(ROOT))
    if phase == "a":
        env.update(GB_OUT=str(work / "out-a"), GB_DB_URL=f"sqlite:///{work}/out-a/ledger.db",
                   GB_QUOTA_FILE=str(work / "ledger.jsonl"), GB_QUOTA_PHASE="record", MEKO_MODE="record",
                   GB_RECORD_RESUME="1", GB_LLM="record", MEKO_API_KEY="preflight-no-network")
    else:
        env.update(GB_OUT=str(work / "out-b"), GB_DB_URL=f"sqlite:///{work}/out-b/ledger.db",
                   GB_QUOTA_FILE=str(work / "ledger-b.jsonl"), MEKO_MODE="fake", GB_LLM="off",
                   GB_CALL_MANIFEST=str(work / "manifest.jsonl"))
    return env


def _cost(tool: str) -> dict:
    sys.path.insert(0, str(ROOT))
    from countersign.meko.quota import cost
    return cost(tool)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--resume", action="store_true", help="required: the record run will use GB_RECORD_RESUME=1")
    ap.add_argument("--prefix-lines", type=int, required=True)
    ap.add_argument("--expect-turns", type=int, required=True)
    ap.add_argument("--expect-max-searches", type=int, required=True)
    ap.add_argument("--expect-max-mem", type=int, default=None)
    ap.add_argument("--fixtures", default=str(ROOT / "fixtures" / "meko"))
    ap.add_argument("--ledger", default=None, help="real quota ledger (default: countersign.config.quota_path())")
    ap.add_argument("--keep", default=None, help="copy the phase logs and the fake manifest here")
    ap.add_argument("--_child", choices=["a", "b"], help=argparse.SUPPRESS)
    ap.add_argument("--_work", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a._child:
        return child(a._child, Path(a._work))
    fails: list[str] = []
    if not a.resume:
        print("FAIL --resume missing. Fix: tools/preflight_record.py --resume --prefix-lines 505 ...")
        return 2
    sys.path.insert(0, str(ROOT))
    from countersign import config
    fx = Path(a.fixtures)
    ledger = Path(a.ledger) if a.ledger else config.quota_path()
    if not ledger.is_absolute() or not ledger.exists():
        print(f"FAIL ledger {ledger} missing or relative. Fix: export GB_QUOTA_FILE=<absolute shared ledger>")
        return 2
    ledger_before = _lines(ledger)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "countersign", "tools", "Makefile"], cwd=ROOT,
                           capture_output=True, text=True).stdout.strip()
    print(f"frozen HEAD {head}{' (code tree DIRTY)' if dirty else ''}")
    for name in FIXTURES:
        p = fx / name
        print(f"fixture {name} sha256 {_sha(p) if p.exists() else 'MISSING'} lines {_lines(p)}")
    n_fixture = _lines(fx / "demo.jsonl")
    if n_fixture != a.prefix_lines:
        fails.append(f"demo.jsonl has {n_fixture} lines, expected {a.prefix_lines}. "
                     f"Fix: restore fixtures/meko from the P1 backup (quota/backup-*/) before recording")

    work = Path(tempfile.mkdtemp(prefix="gb-preflight-"))
    try:
        shutil.copytree(fx, work / "fx")
        shutil.copy2(ledger, work / "ledger.jsonl")
        for ph in ("a", "b"):
            r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--prefix-lines", "0", "--expect-turns",
                                "0", "--expect-max-searches", "0", "--_child", ph, "--_work", str(work)],
                               cwd=ROOT, env=_env(work, ph), capture_output=True, text=True)
            if r.returncode != 0 or not (work / f"phase-{ph}.json").exists():
                print(f"FAIL phase {ph} crashed rc={r.returncode}: {(r.stderr or '').strip().splitlines()[-1:]}. "
                      f"Fix: run the phase by hand and read the traceback")
                return 1
        A = json.loads((work / "phase-a.json").read_text())
        B = json.loads((work / "phase-b.json").read_text())

        # --- phase A: prefix match and the first new call
        print(f"prefix: {A['matched']}/{a.prefix_lines} recorded calls served (args_key match), "
              f"charged during prefix: {len(A['charged']) - (1 if A.get('first_new') else 0)}")
        if A.get("exc"):
            fails.append(f"record path raised before the first new call: {A['exc']}. Fix: reproduce in fake mode "
                         f"(MEKO_MODE=fake make demo), fix the code, rerun this preflight")
        if A["matched"] != a.prefix_lines:
            fails.append(f"only {A['matched']}/{a.prefix_lines} prefix calls matched; recording would truncate "
                         f"demo.jsonl at line {A['matched']}. Fix: do not record; find the first differing call "
                         f"(seq {A['matched']}) and make the code produce the recorded call again")
        fn = A.get("first_new")
        if fn:
            print(f"first new call: {fn['tool']} {fn['args_key'][:12]} pr={fn['pr']} step={fn['step']} "
                  f"(metadata agent={fn['agent_md']})")
        else:
            fails.append("the run ended without a new Meko call. Fix: nothing left to record; check the scenario")
        if A["llm_new"]:
            first = A["llm_new"][0]
            print(f"llm: first Claude call not in llm-demo.jsonl: agent={first['agent']} pr={first['pr']} "
                  f"({len(A['llm_new'])} before the stop)")
        shas = {f["sha"][:12] for f in A.get("facts", []) if f.get("pr") == (fn or {}).get("pr")}
        print(f"facts sha for {(fn or {}).get('pr')}: {', '.join(sorted(shas)) or 'none computed'}")

        # --- phase B: what the rest of the run charges
        calls = B.get("calls", [])
        if B.get("exc") or B.get("rc") not in (0, None):
            fails.append(f"fake run failed rc={B.get('rc')} {B.get('exc') or ''}. "
                         f"Fix: MEKO_MODE=fake GB_LLM=off make demo must pass first (P7)")
        start = None
        if fn and calls:
            same = lambda c: c["tool"] == fn["tool"] and c["pr"] == fn["pr"] and c["step"] == fn["step"]  # noqa: E731
            if len(calls) > A["matched"] and same(calls[A["matched"]]):
                start = A["matched"]
            else:
                hits = [i for i, c in enumerate(calls) if same(c)]
                start = hits[-1] if hits else None
                print(f"WARN fake stream index {A['matched']} is not the first new call; using index {start}")
        if start is None:
            fails.append("first new call not found in the fake run. Fix: the fake and record streams diverge; "
                         "compare the phase-a/phase-b logs (--keep DIR)")
        else:
            rest = calls[start:]
            tot = {"turns": 0, "searches": 0, "mem": 0, "datapacks": 0}
            for c in rest:
                for k, v in _cost(c["tool"]).items():
                    tot[k] = tot.get(k, 0) + v
            canary = [c for c in rest if c["pr"] == fn["pr"]]
            ct = {"turns": 0, "searches": 0}
            for c in canary:
                for k in ct:
                    ct[k] += _cost(c["tool"]).get(k, 0)
            print(f"remaining: {len(rest)} calls = {tot['turns']} t / {tot['searches']} s / {tot['mem']} mem / "
                  f"{tot['datapacks']} dp (fake stream {len(calls)} calls, start index {start})")
            print(f"canary {fn['pr']} alone: {len(canary)} calls = {ct['turns']} t / {ct['searches']} s")
            if tot["turns"] != a.expect_turns:
                fails.append(f"remaining turns {tot['turns']} != expected {a.expect_turns}. Fix: stop; an extra or "
                             f"missing charged call is an anomaly; diff phase-b calls against the plan before spending")
            if tot["searches"] > a.expect_max_searches:
                fails.append(f"remaining searches {tot['searches']} > {a.expect_max_searches}. Fix: stop; cut "
                             f"searches or raise --max-searches only with an explicit OK")
            if a.expect_max_mem is not None and tot["mem"] > a.expect_max_mem:
                fails.append(f"remaining mem {tot['mem']} > {a.expect_max_mem}. Fix: stop and re-plan")
            if tot["datapacks"]:
                fails.append(f"remaining run creates {tot['datapacks']} datapacks. Fix: setup must not run again")
        if a.keep:
            k = Path(a.keep)
            k.mkdir(parents=True, exist_ok=True)
            for n in ("phase-a.json", "phase-b.json", "manifest.jsonl"):
                if (work / n).exists():
                    shutil.copy2(work / n, k / n)
            if start is not None:
                (k / "remaining-start.txt").write_text(f"{start}\n")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if _lines(ledger) != ledger_before:
        fails.append(f"REAL LEDGER MOVED {ledger_before} -> {_lines(ledger)}. Fix: stop everything; find the writer")
    print(f"real ledger {ledger}: {ledger_before} -> {_lines(ledger)} lines")
    for f in fails:
        print(f"FAIL {f}")
    print("PREFLIGHT PASS" if not fails else f"PREFLIGHT FAIL ({len(fails)})")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
