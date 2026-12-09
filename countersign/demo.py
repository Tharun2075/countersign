"""`make demo`: the whole story in one process (the fake Meko keeps its state in memory only).

40 PRs in date order with OV-01 applied after PR-0012 and OV-02 after PR-0026, the L-02 revoke on its
recorded date and the reopen of its blast radius, a simulated kill after the budget step of PR-0031 and the
resume, the T8 access probe, the audit report, verify_chain and the static site.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from countersign import audit, card, db, learn, orchestrator, site
from countersign.meko.client import meko

ROOT = Path(__file__).resolve().parents[1]
OVERRIDE_AFTER = {"PR-0012": "OV-01", "PR-0026": "OV-02"}
CRASH_PR, CRASH_AFTER = "PR-0031", "budget"


def _line(k: dict) -> str:
    cites = ",".join(f"{c.get('learn_id')}<-{c.get('source_override')}" for c in k.get("learnings_cited") or [])
    return (f"{k['pr_id']} {str(k.get('outcome', '')).upper()} clauses={','.join(k.get('deciding_clauses') or []) or '-'}"
            + (f" cites={cites}" if cites else ""))


def _revocation(learn_id: str) -> tuple[date, str]:
    data = json.loads((ROOT / "data" / "human_overrides.json").read_text(encoding="utf-8"))
    r = next(x for x in data["learnings"] if x.get("learning_id") == learn_id)
    return date.fromisoformat(r["revoked_on"]), r["revocation_reason"]


class _Killed(BaseException):
    pass


async def _crash_then_resume(cfg, conn, m, learnings) -> dict:
    """Same path as GB_CRASH_AFTER=budget: the step checkpoint is stored, then the process dies (os._exit).
    In one process the exit is turned into an exception so the in-memory Meko survives for the resume."""
    real_exit = os._exit

    def _exit(code):
        raise _Killed(code)
    os._exit = _exit
    try:
        await orchestrator.decide_pr(dataclasses.replace(cfg, crash_after=CRASH_AFTER), conn, m, CRASH_PR,
                                     learnings=learnings)
    except _Killed as e:
        print(f"{CRASH_PR} killed after {CRASH_AFTER} (exit {e.args[0]})")
    finally:
        os._exit = real_exit
    return await orchestrator.resume(cfg, conn, m, CRASH_PR, learnings=learnings)


async def _story(cfg, conn, m) -> None:
    db.clear_decided(conn)
    ids = orchestrator.hooks.pr_ids(conn)
    for pr in ids:
        asof = date.fromisoformat(str(orchestrator.hooks.build_facts(conn, pr, []).pr["submitted_at"])[:10])
        learnings = await learn.active_learnings(m, asof)
        if pr == CRASH_PR:
            k = await _crash_then_resume(cfg, conn, m, learnings)
        else:
            k = await orchestrator.decide_pr(cfg, conn, m, pr, learnings=learnings)
        print(_line(k))
        if pr in OVERRIDE_AFTER:
            lr = await learn.apply_override(cfg, m, OVERRIDE_AFTER[pr])
            print(f"learning {lr.learn_id} <- {lr.source_override} ({lr.decided_by}, {lr.source_pr})")
            ov = next(o for o in json.loads((ROOT / "data" / "human_overrides.json").read_text(encoding="utf-8"))["overrides"] if o["override_id"] == OVERRIDE_AFTER[pr])
            db.set_decided(conn, pr, "reject" if "reject" in ov["decision"] else "approve")
    on, reason = _revocation("L-02")
    hit = await learn.revoke(cfg, m, "L-02", reason, on)
    print(f"revoked L-02 on {on}; blast radius: {', '.join(hit) or 'none'}")
    for k in await learn.reopen(cfg, conn, m, hit):
        print("reopened " + _line(k))
    rc = await orchestrator.probe_access(dataclasses.replace(cfg, out=Path(cfg.out) / "probe"), conn, m)
    print("probe-access: cross-cost-centre ask denied and recorded" if rc == 0 else "probe-access: NOT denied")


# What the demo writes under out/. Only these are cleared before a run, so bench output and anything else a
# judge put in out/ (a tampered chain copy, say) survives a re-run.
DEMO_OUTPUTS = ("audit", "cards", "traces", "probe", "site", "learnings.json", "revocations.json",
                "meko-memory-ids.json", "run.log", "ledger.db")


def clear_demo_outputs(out) -> None:
    out = Path(out)
    for name in DEMO_OUTPUTS:
        p = out / name
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        elif p.exists() or p.is_symlink():
            p.unlink()
    for p in out.glob("audit-*.md"):
        p.unlink()


def run_demo(cfg) -> int:
    clear_demo_outputs(cfg.out)
    conn = db.connect(cfg.db_url)
    db.seed(conn)
    m = meko(cfg)

    async def _go():
        try:
            await _story(cfg, conn, m)
        finally:
            await m.close()
    asyncio.run(_go())
    print(f"rendered {len(card.render_cards(cfg.out))} cards")
    for period in ("2026-09", "2026-10"):
        if audit.load_traces(cfg.out, period):      # an empty period would write a report recount cannot check
            print(audit.report(cfg.out, period))
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "verify_chain.py"), str(Path(cfg.out) / "audit" / "chain.jsonl"),
                        "--cards", str(Path(cfg.out) / "cards")], capture_output=True, text=True)
    print((r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr).strip() else f"verify_chain rc={r.returncode}")
    print(site.build_site(cfg.out))
    return r.returncode
