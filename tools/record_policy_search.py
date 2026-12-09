#!/usr/bin/env python3
"""Record policy's own Meko memory_search (agent gb-policy) into fixtures/meko/policy-search.jsonl.

The demo runs from the committed replay (fixtures/meko/demo.jsonl, untouched); only memory_search goes to the
keyed side file. Modes:
  count            no network: count the memory_search calls the demo makes (unique tool+args keys)
  canary           live for PR-0019's search only (1 search), others answered empty and not recorded
  rest --max N     live for every search not yet in the side file, refused past N live calls
  golden           replay with the side file and rewrite fixtures/meko/demo-cards.sha256 from the cards
Live modes need MEKO_MODE=record, GB_QUOTA_PHASE=polsearch, GB_QUOTA_FILE=<shared ledger>, MEKO_API_KEY.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from countersign import config  # noqa: E402
from countersign.meko import client, quota, transport as tr  # noqa: E402

TOOL = "memory_search"
POLICY_AGENT_ID = "gb-policy"


class _Empty:
    """Stand-in for memory_search when not recording it: an empty result, counted by key."""

    def __init__(self) -> None:
        self.keys: list[str] = []

    async def send(self, tool, args):
        self.keys.append(tr.args_key(tool, args))
        return {"results": []}


class _Router:
    """policy's memory_search -> `pick(args)`; every other call -> the ordered demo replay."""

    def __init__(self, main, pick) -> None:
        self.main, self.pick = main, pick

    async def send(self, tool, args):
        if tool == TOOL and args.get("agent_id") == POLICY_AGENT_ID:  # other memory_search calls are recorded
            return await self.pick(args).send(tool, args)
        return await self.main.send(tool, args)

    async def close(self):
        for t in {id(x): x for x in getattr(self, "closers", [])}.values():
            if hasattr(t, "close"):
                await t.close()


def _run(cfg, router) -> int:
    from countersign import demo
    client._ONE = client.Meko(cfg, transport=router)
    return demo.run_demo(cfg)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("count", "canary", "rest", "golden"))
    ap.add_argument("--max", type=int, default=0, help="live call cap (rest)")
    a = ap.parse_args(argv)
    base = config.load()
    cfg = dataclasses.replace(base, mode="replay", scenario="demo")
    side = cfg.fixtures / client.POLICY_SEARCH_FIXTURE
    main_tr = tr.ReplayTransport(cfg.fixtures / "demo.jsonl")

    if a.mode == "golden":
        rc = _run(cfg, tr.SideReplay(main_tr, side))
        cards = Path(cfg.out) / "cards"
        rows = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in sorted(cards.iterdir()) if p.is_file()]
        if rc == 0:
            (cfg.fixtures / "demo-cards.sha256").write_text("\n".join(rows) + "\n")
        print(f"golden rc={rc} cards={len(rows)}")
        return rc

    empty = _Empty()
    if a.mode == "count":
        rc = _run(cfg, _Router(main_tr, lambda args: empty))
        print(f"count rc={rc} memory_search calls={len(empty.keys)} unique={len(set(empty.keys))} "
              f"in side file={sum(1 for k in set(empty.keys) if (TOOL, k) in tr._keyed(side))}")
        return rc

    if os.environ.get("MEKO_MODE") != "record" or os.environ.get("GB_QUOTA_PHASE") != "polsearch":
        print("Fix: run live modes via quota/record-policy-search.sh (MEKO_MODE=record GB_QUOTA_PHASE=polsearch)")
        return 2
    if Path.home().joinpath(".workflow/state/OUTBOUND-PAUSE").exists():
        print("paused (OUTBOUND-PAUSE)")
        return 3
    live_cfg = dataclasses.replace(base, mode="record", quota_phase="polsearch")
    quota.require_ledger(live_cfg)
    cap = 1 if a.mode == "canary" else a.max
    rec = tr.KeyedRecord(tr.LiveTransport(os.environ.get("MEKO_API_KEY", "")), side)

    def charge(tool):
        if rec.live_calls >= cap:
            raise quota.QuotaRefused(f"{tool}: record_policy_search cap {cap} live calls reached. "
                                     "Fix: stop; count again with `count` and rerun `rest --max <left>`")
        quota.charge(live_cfg, tool)
    rec.charge = charge

    def pick(args):
        if a.mode == "canary" and not str(args.get("query", "")).startswith("PR-0019 "):
            return empty
        return rec
    router = _Router(main_tr, pick)
    router.closers = [rec]
    rc = _run(cfg, router)
    print(f"{a.mode} rc={rc} live calls={rec.live_calls} side lines={len(tr._keyed(side))}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
