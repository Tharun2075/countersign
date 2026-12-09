#!/usr/bin/env python3
"""Independent recount: usage recount_traces.py TRACES_DIR REPORT.md. Stdlib only, no countersign imports.

Recomputes every count from the trace files, compares with the report's table rows in both directions
(missing, extra or different rows fail) and fails on any number in the prose that is not an id or the period.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROW = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|\s*$")
ID = re.compile(r"\b(?:PR|L|OV|M)-\d+\b|\b\d+\.\d+(?:\.\d+)?\b|\b\d{4}-\d{2}(?:-\d{2})?\b")


def recount(traces_dir, period):
    c = Counter()
    for f in sorted(Path(traces_dir).glob("*.json")):
        t = json.loads(f.read_text(encoding="utf-8"))
        if not str(t.get("business_date") or "").startswith(period):
            continue
        c[("decisions", "total")] += 1
        c[("outcome", str(t.get("outcome")))] += 1
        for cl in t.get("deciding_clauses") or []:
            c[("deciding clause", cl)] += 1
        for s in t.get("steps") or []:
            c[("agent steps", str(s.get("agent")))] += 1
        for d in t.get("denials") or []:
            c[("denied request", f"{d.get('agent')} / {d.get('rule')}")] += 1
        for lc in t.get("learnings_cited") or []:
            c[("learning cited", str(lc.get("learn_id")))] += 1
        if t.get("reopen_of"):
            c[("reopened decision", str(t.get("pr_id")))] += 1
        if (t.get("verifier") or {}).get("agrees_with_approver") is False:
            c[("approver/verifier disagreement", str(t.get("pr_id")))] += 1
    return c


def main(argv):
    if len(argv) != 3:
        print("usage: recount_traces.py TRACES_DIR REPORT.md")
        return 2
    traces, rep = argv[1], Path(argv[2])
    m = re.search(r"audit-(\d{4}-\d{2})", rep.name)
    if not m:
        print("cannot read period from report file name (audit-YYYY-MM.md)")
        return 2
    period = m.group(1)
    want = recount(traces, period)
    got, bad = Counter(), []
    for line in rep.read_text(encoding="utf-8").splitlines():
        r = ROW.match(line)
        if r:
            got[(r.group(1), r.group(2))] += int(r.group(3))
        elif line.startswith("|"):
            if not re.match(r"^\|\s*(section|-+)", line):
                bad.append(f"unparseable row: {line}")
        elif ID.sub("", line).strip() and re.search(r"\d", ID.sub("", line)):
            bad.append(f"underived number in text: {line.strip()}")
    for k in sorted(set(want) | set(got)):
        if want.get(k, 0) != got.get(k, 0):
            bad.append(f"MISMATCH {k[0]}/{k[1]}: traces={want.get(k, 0)} report={got.get(k, 0)}")
    if not want.get(("decisions", "total")):
        bad.append(f"no traces fall in period {period}: nothing to recount")
    for b in bad:
        print(b)
    if bad:
        print("RECOUNT FAIL")
        return 1
    print(f"RECOUNT OK rows={len(got)} decisions={want.get(('decisions', 'total'), 0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
