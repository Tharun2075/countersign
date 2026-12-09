"""The one live PR-0019 SQL-in-context trace (results/live-pr-0019) and the GB_SQL_TEXT flag that made it."""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path

from countersign.agents.base import sql_read

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "results" / "live-pr-0019"
CHECK = ROOT / "tools" / "live_pr0019_check.py"


def _run(d: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CHECK), str(d)], capture_output=True, text=True)


def test_sql_text_off_by_default(monkeypatch):
    monkeypatch.delenv("GB_SQL_TEXT", raising=False)
    assert "query_text_b64" not in sql_read("policy", "pr_lines", "SELECT 1", [{"a": 1}])


def test_sql_text_b64_when_asked(monkeypatch):
    monkeypatch.setenv("GB_SQL_TEXT", "b64")
    out = sql_read("policy", "pr_lines", "SELECT 1", [{"a": 1}])
    assert base64.b64decode(out["query_text_b64"]).decode() == "SELECT 1"


def test_live_trace_check_passes():
    r = _run(LIVE)
    assert r.returncode == 0, r.stdout


def test_live_trace_check_catches_tampered_sql(tmp_path):
    d = tmp_path / "live"
    shutil.copytree(LIVE, d, ignore=shutil.ignore_patterns("ledger.db"))
    rb = json.loads((d / "readback.json").read_text())
    md = rb["messages"][0]["metadata"]
    as_str = isinstance(md, str)
    md = json.loads(md) if as_str else md
    md["sql_reads"][0]["query_text_b64"] = base64.b64encode(b"SELECT 2").decode()
    rb["messages"][0]["metadata"] = json.dumps(md) if as_str else md
    (d / "readback.json").write_text(json.dumps(rb))
    r = _run(d)
    assert r.returncode == 1 and "FAIL" in r.stdout
