#!/usr/bin/env python3
"""Novelty snapshot: which public `contextcon meko` repos implement revoke-with-blast-radius?

Read-only GitHub API (gh). For every repo the search returns: pin HEAD SHA, download that exact tarball
into a temp folder (never executed, only text-searched), and count files matching each signal.
  revoke : revoke/revocation/revoked/retract/unlearn
  reopen : reopen/re-open/blast radius/re-verdict/re-decide/affected decisions/invalidate decisions
  both   : one file with both kinds of words (candidate for the same mechanism; read by hand)
Writes results/novelty/{repos.json,repos.csv,SUMMARY.md}. Usage: python3 tools/novelty_scan.py <tmpdir>
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path

QUERY = "contextcon meko"
OUT = Path(__file__).resolve().parent.parent / "results" / "novelty"
REVOKE = re.compile(r"\b(revok\w*|revocation\w*|retract\w*|unlearn\w*)", re.I)
REOPEN = re.compile(r"(\bre-?open\w*|blast[ _-]?radius|re-?verdict|re-?decid\w*|affected[ _-]decisions?|invalidat\w* (past |prior |old )?decision)", re.I)
TEXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".md", ".json", ".go", ".rs", ".java", ".kt", ".sql", ".yaml", ".yml",
        ".toml", ".txt", ".html", ".mjs", ".cjs", ".rb", ".sh", ".vue", ".svelte", ".swift", ".cs", ".php"}
SKIP = re.compile(r"(node_modules/|package-lock\.json|yarn\.lock|pnpm-lock|\.min\.js|dist/|vendor/)")


def gh(*args: str, raw: bool = False):
    p = subprocess.run(["gh", "api", *args], capture_output=True)
    if p.returncode:
        raise RuntimeError(p.stderr.decode()[:200])
    return p.stdout if raw else json.loads(p.stdout)


def scan(blob: bytes) -> dict:
    r = {"files": 0, "revoke": [], "reopen": [], "both": []}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for m in tf:
            if not m.isfile() or m.size > 2_000_000 or SKIP.search(m.name) or Path(m.name).suffix.lower() not in TEXT:
                continue
            r["files"] += 1
            t = tf.extractfile(m).read().decode("utf-8", "ignore")
            name = m.name.split("/", 1)[-1]
            a, b = bool(REVOKE.search(t)), bool(REOPEN.search(t))
            if a: r["revoke"].append(name)
            if b: r["reopen"].append(name)
            if a and b: r["both"].append(name)
    return r


def main(tmp: str) -> int:
    when = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    found = gh("-X", "GET", "search/repositories", "-f", f"q={QUERY}", "-f", "per_page=100")
    rows = []
    for it in sorted(found["items"], key=lambda x: x["full_name"].lower()):
        fn = it["full_name"]
        row = {"repo": fn, "url": it["html_url"], "branch": it["default_branch"], "sha": "", "files": 0,
               "revoke_files": 0, "reopen_files": 0, "both_files": [], "error": ""}
        try:
            row["sha"] = gh(f"repos/{fn}/commits/{it['default_branch']}")["sha"]
            blob = gh(f"repos/{fn}/tarball/{row['sha']}", raw=True)
            Path(tmp, fn.replace("/", "__") + ".tgz").write_bytes(blob)
            s = scan(blob)
            row.update(files=s["files"], revoke_files=len(s["revoke"]), reopen_files=len(s["reopen"]),
                       both_files=s["both"][:20])
        except Exception as e:  # keep the row; an unreadable repo is reported, never dropped
            row["error"] = str(e)
        rows.append(row)
        print(f"{fn} {row['sha'][:8]} files={row['files']} revoke={row['revoke_files']} both={len(row['both_files'])} {row['error']}")
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"query": QUERY, "api": "GET /search/repositories?q=" + QUERY.replace(" ", "+"),
            "web": "https://github.com/search?q=contextcon+meko&type=repositories", "taken_utc": when,
            "total_count": found["total_count"], "revoke_regex": REVOKE.pattern, "reopen_regex": REOPEN.pattern}
    (OUT / "repos.json").write_text(json.dumps({"meta": meta, "repos": rows}, indent=1) + "\n", encoding="utf-8")
    with open(OUT / "repos.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["repo", "url", "sha", "files_scanned", "revoke_files", "reopen_files", "both_files", "error"])
        for r in rows:
            w.writerow([r["repo"], r["url"], r["sha"], r["files"], r["revoke_files"], r["reopen_files"],
                        ";".join(r["both_files"]), r["error"]])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
