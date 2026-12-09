#!/usr/bin/env python3
"""One-command judge check: run the replay demo, then check every theme-07 expected outcome.

Usage:  make judge                 (runs the demo, builds the viewer, checks)
        python3 tools/judge_check.py --no-run   (checks the out/ folder that is already there)

Prints one line per item with the file to open, and exits 1 if any item is missing.
Network is not needed: MEKO_MODE=replay reads fixtures/meko/demo.jsonl.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
results: list[tuple[bool, str, str, str]] = []


def item(ok: bool, name: str, where: str, detail: str = "") -> None:
    results.append((ok, name, where, detail))


def card(slug: str) -> dict:
    p = OUT / "cards" / f"{slug}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def run_demo() -> None:
    env = {**os.environ, "MEKO_MODE": os.environ.get("MEKO_MODE", "replay")}
    p = subprocess.run([sys.executable, "-m", "countersign", "demo"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    lines = (p.stdout + p.stderr).strip().splitlines()
    ok_line = next((ln for ln in reversed(lines) if ln.startswith("OK records=")), "")
    good = p.returncode == 0 and bool(re.search(r"cards=43\b", ok_line))
    item(good, f"Replay demo (MEKO_MODE={env['MEKO_MODE']}) ends with OK ... cards=43", "out/run.log",
         ok_line or (lines[-1][:160] if lines else f"exit {p.returncode}"))
    s = subprocess.run([sys.executable, "-m", "countersign", "site"], cwd=ROOT, capture_output=True, text=True)
    item(s.returncode == 0 and (OUT / "site" / "index.html").exists(), "Static viewer built",
         "out/site/index.html", "serve with: python3 -m http.server -d out/site")


def check() -> None:
    cards = sorted((OUT / "cards").glob("*.json"))
    traced = [c for c in (json.loads(p.read_text(encoding="utf-8")) for p in cards)
              if len(c.get("steps") or []) >= 5 and (c.get("meko") or {}).get("conversation_id")
              and (c.get("meko") or {}).get("message_ids")]
    traces = list((OUT / "traces").glob("*.json"))
    item(len(traced) >= 10 and len(traces) >= 10, "10+ traced decisions (5 agent steps, Meko conversation + message ids)",
         "out/cards/*.md, out/traces/", f"{len(traced)} traced cards, {len(traces)} stored traces")

    audit = OUT / "audit-2026-09.md"
    text = audit.read_text(encoding="utf-8") if audit.exists() else ""
    item("Built only from the stored Meko conversation traces" in text, "Audit report built from trace data",
         "out/audit-2026-09.md")

    chain = OUT / "audit" / "chain.jsonl"
    v = subprocess.run([sys.executable, "tools/verify_chain.py", str(chain), "--cards", str(OUT / "cards")],
                       cwd=ROOT, capture_output=True, text=True)
    item(v.returncode == 0, "Audit chain verifies (make verify)", "out/audit/chain.jsonl",
         (v.stdout.strip().splitlines() or [""])[-1][:120])
    tampered_fails = False
    if chain.exists():  # flip one byte in a copy; the verifier must refuse it
        tmp = Path(tempfile.mkdtemp(prefix="gb-judge-"))
        try:
            raw = bytearray(chain.read_bytes())
            i = raw.find(b'"pr_id"')
            raw[i + 12] = ord("X") if raw[i + 12] != ord("X") else ord("Y")
            (tmp / "chain.jsonl").write_bytes(bytes(raw))
            t = subprocess.run([sys.executable, "tools/verify_chain.py", str(tmp / "chain.jsonl"),
                                "--cards", str(OUT / "cards")], cwd=ROOT, capture_output=True, text=True)
            tampered_fails = t.returncode != 0
        finally:
            shutil.rmtree(tmp)
    item(tampered_fails, "Editing one byte of the chain makes verify fail", "tools/verify_chain.py")

    walk = ROOT / "WALKTHROUGH.md"
    item(walk.exists() and "PR-0019" in walk.read_text(encoding="utf-8"),
         "Non-technical walkthrough", "WALKTHROUGH.md, out/site/index.html")

    c = card("PR-0019")
    item(c.get("outcome") == "escalate" and {"4.4", "6.3"} <= set(c.get("deciding_clauses") or [])
         and any(lc.get("learn_id") == "L-01" for lc in c.get("learnings_cited") or [])
         and (c.get("counterfactual") or {}).get("without_learnings") == "approve",
         "PR-0019: ESCALATE on 4.4 + 6.3, cites L-01, counterfactual APPROVE", "out/cards/PR-0019.md")
    c = card("PR-0023")
    item(c.get("outcome") == "reject" and "7.3" in (c.get("deciding_clauses") or []) and c.get("vendor_id") == "V-007",
         "PR-0023: REJECT on 7.3, vendor V-007 blacklisted", "out/cards/PR-0023.md")

    c = card("PR-0031")
    item(bool((c.get("resume") or {}).get("resumed_from")) and c.get("outcome") == "escalate"
         and {"4.3", "7.6", "8.2"} <= set(c.get("deciding_clauses") or []),
         "Replay/resume: PR-0031 killed mid-run, resumed from checkpoint, ESCALATE on 4.3, 7.6, 8.2",
         "out/cards/PR-0031.md", f"resumed_from={(c.get('resume') or {}).get('resumed_from')}")

    rev_p = OUT / "revocations.json"
    rev = json.loads(rev_p.read_text(encoding="utf-8")) if rev_p.exists() else {}
    r1 = [card(f"PR-00{n}.r1") for n in ("29", "34", "38")]
    item("L-02" in rev and all(r.get("outcome") == "escalate" and "7.5" in (r.get("deciding_clauses") or [])
                               and r.get("supersedes") for r in r1),
         "Revocation: L-02 revoked, PR-0029/0034/0038 reopened as *.r1 and ESCALATE on 7.5",
         "out/revocations.json, out/site/learnings/L-02.html")

    denial = any('"kind":"denial"' in Path(p).read_text(encoding="utf-8").replace(" ", "")
                 for p in glob.glob(str(OUT / "probe" / "audit" / "*.jsonl")))
    item(denial, "Access probe: the denied read is logged as a denial record", "out/probe/audit/chain.jsonl")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-run", action="store_true", help="check the existing out/ folder without running the demo")
    a = ap.parse_args()
    if not a.no_run:
        run_demo()
    check()
    for ok, name, where, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}\n      -> {where}{'  (' + detail + ')' if detail else ''}")
    bad = sum(1 for r in results if not r[0])
    print(f"\njudge: {len(results) - bad}/{len(results)} items pass" + ("" if not bad else f"; {bad} missing"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
