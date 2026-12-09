#!/usr/bin/env python3
"""Check every payload a record run will send, at zero quota.

Input is the call manifest of a fake run (GB_CALL_MANIFEST=<file>, written by countersign.meko.client._manifest;
tools/preflight_record.py --keep DIR leaves one plus remaining-start.txt). Each row goes through the same
guard.check and guard.check_firewall_shape the live client runs, a broader SQL-text scan, and a size check.

    tools/check_live_payloads.py --manifest DIR/manifest.jsonl [--start N | --start-file DIR/remaining-start.txt]

Exit 0 only when every row passes; every FAIL line ends with "Fix: <exact change>".
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from countersign.meko import guard  # noqa: E402
from countersign.meko.client import _is_learning_upload  # noqa: E402

SOFT, HARD = 16 * 1024, 30 * 1024
# artifact_put carries the base64 card file, not a message body: the live prefix (fixtures/meko/demo.jsonl) already
# has 30 accepted artifact_put calls of 31-35 KB, so it gets its own ceiling with margin over that proof
ARTIFACT_TOOLS, ARTIFACT_MAX = {"artifact_put"}, 40 * 1024
# broader than guard.SQL_TEXT on purpose: any statement shape, any case, anywhere in a string
SQL_ANY = re.compile(r"\b(select\s+[\w*,\s.()]+\s+from|insert\s+into|update\s+\w+\s+set|delete\s+from|"
                     r"create\s+table|drop\s+table)\b", re.I)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
        try:  # metadata and other fields are JSON strings: scan inside them too
            inner = json.loads(obj)
        except ValueError:
            return
        if not isinstance(inner, str):
            yield from _strings(inner)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def check_rows(rows: list[dict]) -> tuple[list[str], list[str], Counter]:
    fails, warns, tools = [], [], Counter()
    for i, r in rows:
        tool, args = r["tool"], r.get("args") or {}
        tools[tool] += 1
        where = f"row {i} {tool}"
        try:
            # the delete sweep set and the recorded memory ids exist only at run time; the live client checks them
            guard.check(tool, args, admin=_is_learning_upload(tool, args),
                        sweep_ids={args.get("memory_id")} if tool == "memory_delete_by_id" else set())
        except Exception as e:  # noqa: BLE001
            fails.append(f"{where}: guard refuses: {e}")
        try:
            guard.check_firewall_shape(tool, args)
        except Exception as e:  # noqa: BLE001
            fails.append(f"{where}: {e}")
        for s in _strings(args):
            m = SQL_ANY.search(s)
            if m:
                fails.append(f"{where}: SQL text {m.group(0)[:40]!r} in payload. Fix: send the query name and "
                             f"query_sha256 (agents.base.sql_read), never the SQL text")
                break
        size = r.get("bytes") or len(json.dumps(args, sort_keys=True, default=str).encode())
        if tool in ARTIFACT_TOOLS:
            if size >= ARTIFACT_MAX:
                fails.append(f"{where}: artifact {size} B >= {ARTIFACT_MAX} B (largest live-accepted 35176 B). "
                             f"Fix: split the card file or drop the raw trace from it before artifact_put")
        elif size >= HARD:
            fails.append(f"{where}: payload {size} B >= hard guard {HARD} B. Fix: send a reference "
                         f"(artifact_put key) instead of the body, or trim findings before the call")
        elif size >= SOFT:
            fails.append(f"{where}: payload {size} B >= {SOFT} B target. Fix: trim the body below 16 KB "
                         f"(move the bulk to artifact_put and send the key)")
        if tool == "memory_delete_by_id":
            warns.append(f"{where}: delete id checked against the run-time sweep set only at run time")
    return fails, warns, tools


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--start", type=int, default=None, help="first manifest row the record run will send live")
    ap.add_argument("--start-file", default=None, help="file holding --start (preflight_record.py --keep)")
    a = ap.parse_args(argv)
    p = Path(a.manifest)
    if not p.exists():
        print(f"FAIL manifest {p} missing. Fix: tools/preflight_record.py --resume ... --keep DIR, "
              f"then --manifest DIR/manifest.jsonl")
        return 2
    start = a.start
    if start is None and a.start_file:
        start = int(Path(a.start_file).read_text().strip())
    rows = [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()]
    sel = list(enumerate(rows))[start or 0:]
    fails, warns, tools = check_rows(sel)
    sizes = sorted((r.get("bytes") or 0) for _, r in sel)
    print(f"checked {len(sel)} of {len(rows)} rows (from {start or 0}); max payload {sizes[-1] if sizes else 0} B; "
          f"tools: {', '.join(f'{t}={n}' for t, n in tools.most_common())}")
    for w in warns[:5]:
        print(f"WARN {w}")
    for f in fails[:20]:
        print(f"FAIL {f}")
    print("PAYLOADS PASS" if not fails else f"PAYLOADS FAIL ({len(fails)})")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
