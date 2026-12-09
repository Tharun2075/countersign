"""Free-tier lifetime quota ledger. Meko free quotas never reset, so every
counted call in live/record is checked against a phase cap and the lifetime
cap before it is sent, then appended to the ledger."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from countersign.config import LIFETIME, PHASE_CAPS, SAFETY_MARGIN, Config

METRICS = ("turns", "searches", "mem", "datapacks")
PHASES = tuple(PHASE_CAPS)


class QuotaRefused(Exception):
    pass


def cost(tool: str) -> dict[str, int]:
    if tool == "conversation_add_message":
        return {"turns": 1, "mem": 1}
    if tool.endswith("_search"):
        return {"searches": 1}
    if tool == "memory_add":
        return {"mem": 1}
    if tool == "datapack_create":
        return {"datapacks": 1}
    return {}


def _lifetime_cap(metric: str) -> int:
    # The margin only makes sense for the large counters; 10 datapacks minus 50 would block everything.
    cap = LIFETIME[metric]
    return cap - SAFETY_MARGIN if cap > SAFETY_MARGIN * 2 else cap


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def _sum(rows: list[dict], phase: str | None = None) -> dict[str, int]:
    tot = dict.fromkeys(METRICS, 0)
    for r in rows:
        if phase is None or r.get("phase") == phase:
            for k, v in r.get("cost", {}).items():
                tot[k] = tot.get(k, 0) + int(v)
    return tot


def _append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


def require_ledger(cfg: Config) -> None:
    """live/record spend lifetime quota: refuse unless the shared ledger exists and has rows. A fresh worktree
    with the relative default would start at 0 used and overspend (wp9a)."""
    if cfg.mode in ("fake", "replay"):
        return
    p = Path(cfg.quota_file)
    if not p.is_absolute() or not p.exists() or not _rows(p):
        raise QuotaRefused(f"MEKO_MODE={cfg.mode}: quota ledger {p} is missing, empty or relative. "
                           "Fix: set GB_QUOTA_FILE to the shared ledger (env, GB_HOME, ~/.config/countersign/env "
                           "or .env.local)")


RUN_CAPS = {"turns": "GB_RUN_MAX_TURNS", "searches": "GB_RUN_MAX_SEARCHES"}


def run_cap(rows: list[dict], tool: str, c: dict[str, int]) -> None:
    """Per-run stop-loss set by tools/quota-run: counts only the ledger rows this run added (from
    GB_RUN_LEDGER_START) and refuses the call that would pass the cap. Never retries."""
    caps = {k: os.environ.get(v) for k, v in RUN_CAPS.items() if os.environ.get(v) not in (None, "")}
    if not caps:
        return
    start = os.environ.get("GB_RUN_LEDGER_START")
    if start is None or not start.isdigit():
        raise QuotaRefused(f"{tool}: GB_RUN_MAX_* set without GB_RUN_LEDGER_START. "
                           "Fix: start the run through tools/quota-run --max-turns N --max-searches M -- <cmd>")
    used = _sum(rows[int(start):])
    for k, cap in caps.items():
        if k in c and used[k] + c[k] > int(cap):
            raise QuotaRefused(f"{tool}: run cap {k} {used[k]}+{c[k]} > {cap} (this run). "
                               f"Fix: stop here; check the run, then start a new tools/quota-run with the counted rest")


def charge(cfg: Config, tool: str) -> None:
    if cfg.mode in ("fake", "replay"):
        return
    c = cost(tool)
    if not c:
        return
    phase = cfg.quota_phase
    if phase not in PHASE_CAPS:
        raise QuotaRefused(f"{tool}: no valid quota phase ({phase!r}). Fix: set GB_QUOTA_PHASE=dev|test|record|bench|demo|reserve")
    require_ledger(cfg)
    rows = _rows(cfg.quota_file)
    run_cap(rows, tool, c)
    used_p, used_all = _sum(rows, phase), _sum(rows)
    for k, v in c.items():
        if used_p[k] + v > PHASE_CAPS[phase][k]:
            raise QuotaRefused(f"{tool}: phase {phase} {k} {used_p[k]}+{v} > cap {PHASE_CAPS[phase][k]}. "
                               f"Fix: use another phase budget (make quota) or stay in MEKO_MODE=replay")
        if used_all[k] + v > _lifetime_cap(k):
            raise QuotaRefused(f"{tool}: lifetime {k} {used_all[k]}+{v} > {_lifetime_cap(k)} (cap {LIFETIME[k]} minus margin). "
                               f"Fix: stop live calls; use MEKO_MODE=replay")
    _append(cfg.quota_file, {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                             "phase": phase, "tool": tool, "cost": c})


def table(cfg: Config) -> list[dict]:
    rows = _rows(cfg.quota_file)
    out = []
    for phase in ("spike",) + PHASES:
        used = _sum(rows, phase)
        cap = PHASE_CAPS.get(phase)
        out.append({"phase": phase, **{k: used[k] for k in METRICS},
                    **{f"{k}_cap": (cap[k] if cap else None) for k in METRICS}})
    used = _sum(rows)
    out.append({"phase": "lifetime", **{k: used[k] for k in METRICS},
                **{f"{k}_cap": LIFETIME[k] for k in METRICS},
                **{f"{k}_left": LIFETIME[k] - used[k] for k in METRICS}})
    return out


def seed_from_spike(calls_jsonl: Path, ledger: Path | None = None) -> None:
    """Recount the spike's real calls into phase "spike" (once)."""
    if ledger is None:
        from countersign.config import load
        ledger = load().quota_file
    if any(r.get("phase") == "spike" for r in _rows(ledger)):
        return
    seeded = []
    for line in Path(calls_jsonl).read_text().splitlines():
        if not line.strip():
            continue
        tool = json.loads(line).get("tool", "")
        c = cost(tool)
        if c:
            seeded.append({"ts": "spike", "phase": "spike", "tool": tool, "cost": c})
    turns = sum(r["cost"].get("turns", 0) for r in seeded)
    if turns > 300:
        raise QuotaRefused(f"spike recount shows {turns} turns (> 300). Fix: check {calls_jsonl} before seeding")
    for r in seeded:
        _append(ledger, r)
