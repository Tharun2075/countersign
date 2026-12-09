"""Re-check every recorded Meko id (WP8 step 2): conversation_get on the decision and
setup conversations, artifact_get round-trip on every card, memory_get_by_id on the
learnings. Read-only tools; none of them count against a quota metric."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
from pathlib import Path

from countersign.config import load
from countersign.live import _check_traces
from countersign.meko.client import Meko, MekoError
from countersign.orchestrator import AGENT_ID, datapack_id, verify_artifact

IDS = Path("fixtures/meko/ids.json")


async def main() -> int:
    cfg = load()
    ids = json.loads(IDS.read_text())
    rec = ids["record"]["demo"]
    convs = await _check_traces(cfg, rec["conversations"])
    m = Meko(dataclasses.replace(cfg, mode="live", out=Path(cfg.out) / "trace-check"))
    mem_conv = {}  # memory_get_by_id needs the conversation the memory was added in
    for line in Path("fixtures/meko/demo.jsonl").read_text().splitlines():
        r = json.loads(line)
        if r.get("tool") == "memory_add":
            mid = json.dumps(r.get("result"))
            for x in rec["memories"]:
                if x in mid:
                    mem_conv[x] = r["args"]["conversation_id"]
    arts_ok, arts_bad, mem_ok, mem_bad = 0, [], 0, []
    try:
        # setup conversation was created with no agent_id; Meko stores its owner as the string "None"
        sc = ids["setup_conversation"]
        convs["checked"] += 1
        try:
            r = await m.call("conversation_get", {"conversation_id": sc, "datapack_id": datapack_id(cfg, "gb-policy"), "agent_id": "None"})
            if r.get("id") or r.get("conversation_id") or r.get("title"):
                convs["ok"] += 1
            else:
                convs["failed"].append(f"{sc}: empty")
        except MekoError as e:
            convs["failed"].append(f"{sc}: {e}")
        want = set(rec["artifacts"])
        for p in sorted(Path(cfg.out, "cards").glob("*.json")):
            card = json.loads(p.read_text())
            key = (card.get("meko") or {}).get("artifact_key")
            if key not in want:
                continue
            want.discard(key)
            try:
                arts_ok += 1 if await verify_artifact(m, card) else 0
            except MekoError as e:
                arts_bad.append(f"{key}: {e}")
        arts_bad += [f"{k}: no local card" for k in sorted(want)]
        for mid in rec["memories"]:
            try:
                r = await m.call("memory_get_by_id", {"memory_id": mid, "agent_id": AGENT_ID,
                                                      "conversation_id": mem_conv.get(mid),
                                                      "datapack_id": datapack_id(cfg, "gb-policy")})
                if (r or {}).get("error"):
                    mem_bad.append(f"{mid}: {r['error']}")
                else:
                    mem_ok += 1
            except MekoError as e:
                mem_bad.append(f"{mid}: {e}")
    finally:
        await m.close()
    n_art = len(rec["artifacts"])
    res = {"conversations": convs,
           "artifacts": {"checked": n_art, "ok": arts_ok, "failed": arts_bad},
           "memories": {"checked": len(rec["memories"]), "ok": mem_ok, "failed": mem_bad}}
    total = convs["checked"] + n_art + len(rec["memories"])
    ok = convs["ok"] + arts_ok + mem_ok
    res["total"] = f"{ok}/{total}"
    rec["trace_check_wp8"] = res
    IDS.write_text(json.dumps(ids, indent=2) + "\n")
    print(json.dumps(res)[:1500])
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
