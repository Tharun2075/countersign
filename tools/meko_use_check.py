#!/usr/bin/env python3
"""Check MEKO-USE.md (test T1). Stdlib only.

Every row of the Meko parts table must point at a file:line that exists. Once
fixtures/meko/ids.json exists (WP8 live record), each row's trace ID must appear in it.
Until then a PENDING trace ID passes only with --allow-pending.

--strict also checks what each backticked `file:line` in the whole doc points at. Every ref names its call: the
first word in the parentheses right after it (`orchestrator.py:358` (conversation_create)), else the backticked
name right before it (`agent_id()`, `orchestrator.py:34`). That name must be on the cited line or within 2 lines.
--fix rewrites each ref to the nearest line that holds its name, so the refs are regenerated, never typed.

usage: python tools/meko_use_check.py [--doc MEKO-USE.md] [--ids fixtures/meko/ids.json] [--allow-pending]
                                      [--strict] [--fix]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF = re.compile(r"`?([\w./-]+\.\w+):(\d+)`?")
PENDING = "PENDING"
PARTS = 7
SLACK = 2
# `file:line` followed by " (name ...)", or preceded by "`name`, " / "`name()`, "
STRICT_REF = re.compile(r"(?:`(?P<pre>[\w.]+)(?:\(\))?`,\s*)?`(?P<f>[\w./-]+\.\w+):(?P<n>\d+)`(?:\s*\((?P<post>[^)]*)\))?")
NAME = re.compile(r"[A-Za-z_][\w-]*")


def rows(doc: Path) -> list[list[str]]:
    """Cells of the first table whose header has 'file:line' and 'Trace ID'."""
    out, in_table = [], False
    for line in doc.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            if in_table:
                break
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not in_table:
            in_table = any("file:line" in c for c in cells) and any("Trace ID" in c for c in cells)
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        out.append(cells)
    return out


def ids_text(path: Path) -> str | None:
    if not path.exists():
        return None
    return json.dumps(json.loads(path.read_text(encoding="utf-8")))


def call_name(m: re.Match) -> str | None:
    """The call a ref names: first word in the parentheses after it, else the last part of the backticked name before."""
    if m.group("post"):
        w = NAME.match(m.group("post").strip().strip("`"))
        if w:
            return w.group(0)
    if m.group("pre"):
        return m.group("pre").split(".")[-1]
    return None


def locate(lines: list[str], name: str, near: int) -> int | None:
    """1-based line holding `name` nearest to `near`; a quoted tool name, def or assignment beats a plain mention."""
    word = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
    strong = re.compile(rf"[\"']{re.escape(name)}[\"']|def {re.escape(name)}\b|class {re.escape(name)}\b|^\s*{re.escape(name)}\s*=")
    hits = [i + 1 for i, ln in enumerate(lines) if word.search(ln)]
    best = [i for i in hits if strong.search(lines[i - 1])] or hits
    return min(best, key=lambda i: (abs(i - near), i)) if best else None


def strict(doc: Path, fix: bool) -> int:
    """Check (or with fix, rewrite) every backticked file:line in the doc against the call it names."""
    text = doc.read_text(encoding="utf-8")
    bad, cache = 0, {}

    def one(m: re.Match) -> str:
        nonlocal bad
        f, n, name = m.group("f"), int(m.group("n")), call_name(m)
        p = ROOT / f
        if not p.is_file():
            print(f"FAIL strict {f}:{n}: file missing. Fix: correct the path in {doc.name}")
            bad += 1
            return m.group(0)
        lines = cache.setdefault(f, p.read_text(encoding="utf-8").splitlines())
        if not name:
            print(f"FAIL strict {f}:{n}: no call named. Fix: write `{f}:{n}` (<call name>) in {doc.name}")
            bad += 1
            return m.group(0)
        # --fix regenerates to the exact line; --strict alone accepts the call within SLACK lines
        window = lines[n - 1:n] if fix else lines[max(0, n - 1 - SLACK):n + SLACK]
        if any(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", ln) for ln in window):
            print(f"ok   strict {f}:{n} holds {name}")
            return m.group(0)
        at = locate(lines, name, n)
        if fix and at:
            print(f"fixed strict {f}:{n} -> {f}:{at} ({name})")
            return m.group(0).replace(f"`{f}:{n}`", f"`{f}:{at}`")
        hint = f"change it to `{f}:{at}`" if at else f"{name} is not in {f}; name the right call or file"
        print(f"FAIL strict {f}:{n} does not hold {name} (line {n}: {lines[n - 1].strip()[:60] if n <= len(lines) else 'past end'!r}). "
              f"Fix: {hint} in {doc.name}, or run tools/meko_use_check.py --fix")
        bad += 1
        return m.group(0)

    new = STRICT_REF.sub(one, text)
    if fix and new != text:
        doc.write_text(new, encoding="utf-8")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doc", default=str(ROOT / "MEKO-USE.md"))
    ap.add_argument("--ids", default=str(ROOT / "fixtures" / "meko" / "ids.json"))
    ap.add_argument("--allow-pending", action="store_true")
    ap.add_argument("--strict", action="store_true", help="each file:line must hold the call it names (within 2 lines)")
    ap.add_argument("--fix", action="store_true", help="rewrite each file:line to the line that holds its call, then check")
    a = ap.parse_args(argv)
    sbad = strict(Path(a.doc), a.fix) if (a.strict or a.fix) else 0
    table = rows(Path(a.doc))
    ids = ids_text(Path(a.ids))
    bad = pending = 0
    if len(table) != PARTS:
        print(f"FAIL table has {len(table)} rows, expected {PARTS}")
        bad += 1
    for cells in table:
        part, refs, trace = cells[0], REF.findall(" ".join(cells[1:-1])), cells[-1].strip("` ")
        if not refs:
            print(f"FAIL {part}: no file:line")
            bad += 1
        for f, n in refs:
            p = ROOT / f
            if not p.is_file():
                print(f"FAIL {part}: {f} missing")
                bad += 1
            elif int(n) < 1 or int(n) > len(p.read_text(encoding="utf-8").splitlines()):
                print(f"FAIL {part}: {f}:{n} past end of file")
                bad += 1
            else:
                print(f"ok   {part}: {f}:{n}")
        if ids is None or trace == PENDING:
            if ids is not None:
                print(f"FAIL {part}: ids.json exists but trace ID is still {PENDING}")
                bad += 1
            else:
                print(f"PENDING {part}: trace ID {trace} (no fixtures/meko/ids.json yet)")
                pending += 1
        elif trace not in ids:
            print(f"FAIL {part}: trace ID {trace} not in {a.ids}")
            bad += 1
        else:
            print(f"ok   {part}: trace ID {trace} found")
    if a.strict or a.fix:
        print(f"strict fail={sbad}")
    bad += sbad
    print(f"rows={len(table)} fail={bad} pending={pending}")
    if bad or (pending and not a.allow_pending):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
