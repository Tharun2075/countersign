#!/usr/bin/env python3
"""Check the one live PR-0019 SQL-in-context trace in results/live-pr-0019 (kept apart from fixtures/meko).

    python3 tools/live_pr0019_check.py results/live-pr-0019            # offline check, exit 0 = trace holds
    python -m ... tools/live_pr0019_check.py --fetch results/live-pr-0019  # live conversation_get read-back
                                                                           # (needs MEKO_API_KEY; 0 turns, 0 searches)

The offline check needs, all from files in the folder:
  1. mode record: fixtures/live-pr-0019.jsonl holds recorded calls and out/cards/PR-0019.json says meko.mode=live-recorded;
  2. real ids: no fake-/replay- ids; conversation and message ids are 32-hex Meko ids;
  3. read-back: readback.json (a fresh live session, after the run) holds the conversation and every message id
     the card names, each with the same step metadata the run sent;
  4. SQL in context: each read-back message's sql_reads carry query_text_b64 whose SHA-256 equals query_sha256,
     equals the hash of the named query in db/queries.sql, plus row_count and rows or rows_sha256;
  5. the card's sql_cites point at exactly those conversation/message ids, same query, hash and row count;
  6. quota-pre.json passed the guard and quota-post.json shows this run within its cap.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEX32 = re.compile(r"^[0-9a-f]{32}$")


def _queries() -> dict[str, str]:
    """{name: SQL text} from db/queries.sql, the same text the run hashed (orchestrator.query_sql)."""
    sys.path.insert(0, str(ROOT))
    from db import seed
    return {k: v[0] for k, v in seed.load_queries().items()}


def _md(v) -> dict:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return ast.literal_eval(v)
    return v or {}


def _card(d: Path) -> dict:
    return json.loads((d / "out" / "cards" / "PR-0019.json").read_text(encoding="utf-8"))


def fetch(d: Path) -> int:
    """Fresh live session, conversation_get on the card's conversation, keep only this run's messages."""
    import asyncio
    import dataclasses
    import os

    sys.path.insert(0, str(ROOT))
    from countersign import config
    from countersign.meko.client import Meko
    from countersign.orchestrator import datapack_id

    if not os.environ.get("MEKO_API_KEY"):
        print("FAIL fetch: no MEKO_API_KEY. Fix: run under secret-get meko-contextcon-apikey ... --env MEKO_API_KEY")
        return 2
    mk = _card(d)["meko"]
    cfg = dataclasses.replace(config.load(), mode="live", fixtures=d / "fixtures", out=d / "out" / "trace-check")

    async def go():
        m = Meko(cfg)
        try:
            return await m.call("conversation_get", {"conversation_id": mk["conversation_id"], "include_messages": True,
                                                     "datapack_id": datapack_id(cfg, "gb-policy"),
                                                     "agent_id": "orchestrator"})
        finally:
            await m.close()

    r = asyncio.run(go())
    want = set(mk["message_ids"])
    keep = [m for m in r.get("messages") or [] if m.get("message_id") in want]
    out = {"tool": "conversation_get", "conversation_id": r.get("id"), "title": r.get("title"),
           "message_count_total": r.get("message_count"), "messages": keep}
    (d / "readback.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"readback: {len(keep)}/{len(want)} messages of this run in conversation {r.get('id')}")
    return 0 if len(keep) == len(want) else 1


def check(d: Path) -> list[str]:
    bad: list[str] = []
    rec_f = d / "fixtures" / "live-pr-0019.jsonl"
    rec = [json.loads(ln) for ln in rec_f.read_text(encoding="utf-8").splitlines() if ln.strip()] if rec_f.exists() else []
    if not rec:
        return [f"no recording {rec_f}. Fix: run the live record step in results/live-pr-0019/README.md"]
    card = _card(d)
    mk = card.get("meko") or {}
    # 1. mode
    if mk.get("mode") != "live-recorded":  # what MEKO_MODE=record stamps on a card
        bad.append(f"card meko.mode={mk.get('mode')!r}, want live-recorded. Fix: re-run with MEKO_MODE=record")
    if not all(r.get("recorded_at") for r in rec):
        bad.append("recording rows without recorded_at: not a record-mode capture")
    # 2. real ids
    blob = json.dumps(card) + rec_f.read_text(encoding="utf-8")
    if re.search(r"\b(fake|replay)-[a-z_]+-\d+", blob):
        bad.append("fake/replay ids in card or recording. Fix: this trace must come from MEKO_MODE=record")
    cid, mids = mk.get("conversation_id") or "", mk.get("message_ids") or []
    if not HEX32.match(cid) or not mids or not all(HEX32.match(m or "") for m in mids):
        bad.append(f"conversation/message ids are not Meko ids: {cid!r} {mids!r}")
    sent = {r["result"].get("message_id"): r for r in rec if r["tool"] == "conversation_add_message"}
    if set(sent) != set(mids):
        bad.append("card message_ids differ from the recorded conversation_add_message results")
    # 3. read-back
    rb_f = d / "readback.json"
    if not rb_f.exists():
        return bad + ["no readback.json. Fix: python tools/live_pr0019_check.py --fetch results/live-pr-0019"]
    rb = json.loads(rb_f.read_text(encoding="utf-8"))
    if rb.get("conversation_id") != cid:
        bad.append(f"read-back conversation {rb.get('conversation_id')} != card {cid}")
    got = {m["message_id"]: m for m in rb.get("messages") or []}
    for mid in mids:
        if mid not in got:
            bad.append(f"message {mid} missing from read-back")
            continue
        if got[mid].get("conversation_id") != cid:
            bad.append(f"message {mid} read back under another conversation")
        sent_md = _md(sent[mid]["args"].get("metadata")) if mid in sent else {}
        md = _md(got[mid].get("metadata"))
        if md.get("sql_reads") != sent_md.get("sql_reads"):
            bad.append(f"message {mid}: read-back sql_reads differ from what the run sent")
    # 4. SQL text in the message metadata, hash-matched to the repo's query file
    queries = _queries()
    n_sql, cites_want = 0, {}
    for mid in mids:
        md = _md((got.get(mid) or {}).get("metadata"))
        for s in md.get("sql_reads") or []:
            n_sql += 1
            q = s.get("query")
            if not s.get("query_text_b64"):
                bad.append(f"{mid} {q}: no query_text_b64. Fix: run with GB_SQL_TEXT=b64")
                continue
            text = base64.b64decode(s["query_text_b64"]).decode()
            h = hashlib.sha256(text.encode()).hexdigest()
            if h != s.get("query_sha256"):
                bad.append(f"{mid} {q}: sha256(text) != query_sha256")
            if q not in queries or hashlib.sha256(queries[q].encode()).hexdigest() != h:
                bad.append(f"{mid} {q}: text differs from db/queries.sql {q}")
            if not isinstance(s.get("row_count"), int) or not (s.get("rows") is not None or s.get("rows_sha256")):
                bad.append(f"{mid} {q}: no row_count with rows or rows_sha256")
            cites_want.setdefault((md.get("agent"), q), (s.get("query_sha256"), s.get("row_count"), mid))
    if n_sql == 0:
        bad.append("no SQL reads in the read-back messages")
    # 5. card sql_cites point at the exact live message
    n_cite = 0
    for p in card.get("agent_proposals") or []:
        for c in p.get("sql_cites") or []:
            n_cite += 1
            w = cites_want.get((p.get("agent"), c.get("query")))
            if w != (c.get("query_sha256"), c.get("row_count"), c.get("meko_message_id")):
                bad.append(f"card sql_cite {p.get('agent')}/{c.get('query')} -> {c.get('meko_message_id')} "
                           f"does not match the live message metadata")
    if n_cite != n_sql:
        bad.append(f"card has {n_cite} sql_cites, read-back has {n_sql} SQL reads")
    # 6. quota receipts
    try:
        pre = json.loads((d / "quota-pre.json").read_text())
        post = json.loads((d / "quota-post.json").read_text())
        if not pre.get("pass"):
            bad.append("quota-pre.json guard did not pass")
        if not (post.get("this_run") or {}).get("within_run_cap"):
            bad.append("quota-post.json: run outside its cap")
    except (OSError, ValueError) as e:
        bad.append(f"quota receipts unreadable: {e}")
    print(f"live PR-0019: conversation {cid}, {len(mids)} messages, {n_sql} SQL reads with text, {n_cite} card cites, "
          f"outcome {card.get('outcome')}")
    return bad


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--fetch":
        return fetch(Path(argv[1]))
    d = Path(argv[0]) if argv else ROOT / "results" / "live-pr-0019"
    bad = check(d)
    for b in bad:
        print("FAIL", b)
    print("OK" if not bad else f"{len(bad)} failure(s)")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
