"""wp8e fixes: cut LLM replies are logged, the audit clock is fixed in fake/replay, demo re-runs keep foreign files."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from countersign import audit, demo, llm

ROOT = Path(__file__).resolve().parents[1]


def _resp(stop_reason):
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", input={"proposal": "approve", "rationale": ""})],
                           usage=SimpleNamespace(input_tokens=900, output_tokens=llm.MAX_TOKENS),
                           model="m", stop_reason=stop_reason)


def test_max_tokens_raised():
    assert llm.MAX_TOKENS >= 2048


def test_cut_reply_is_logged_not_silent(caplog):
    with caplog.at_level(logging.WARNING, logger="countersign.llm"):
        out = llm._parse_response("policy", "m", _resp("max_tokens"))
    assert out["truncated"] is True
    assert any("max_tokens" in r.getMessage() for r in caplog.records)


def test_full_reply_not_flagged(caplog):
    with caplog.at_level(logging.WARNING, logger="countersign.llm"):
        out = llm._parse_response("policy", "m", _resp("tool_use"))
    assert "truncated" not in out and not caplog.records


def test_audit_clock_fixed_in_fake_and_replay(monkeypatch):
    for mode in ("fake", "replay"):
        monkeypatch.setenv("MEKO_MODE", mode)
        assert audit._now(7) == "2026-09-01T00:00:07.000000Z"
    monkeypatch.setenv("MEKO_MODE", "live")
    assert not audit._now(7).startswith("2026-09-01T00:00:07")


def _demo_head(tmp: Path, name: str) -> str:
    out = tmp / name
    env = {**os.environ, "MEKO_MODE": "fake", "GB_LLM": "off", "GB_OUT": str(out),
           "GB_DB_URL": f"sqlite:///{tmp / (name + '.db')}"}
    r = subprocess.run([sys.executable, "-m", "countersign", "demo"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-500:]
    return audit.head(out)


def test_two_demo_runs_same_head(tmp_path):
    a, b = _demo_head(tmp_path, "a"), _demo_head(tmp_path, "b")
    assert a and a == b


def test_demo_rerun_keeps_foreign_files(tmp_path):
    out = tmp_path / "out"
    for p in ("cards/PR-0001.json", "audit/chain.jsonl", "audit-2026-09.md", "bench/result.json", "tampered-chain.jsonl"):
        (out / p).parent.mkdir(parents=True, exist_ok=True)
        (out / p).write_text("x")
    demo.clear_demo_outputs(out)
    assert not (out / "cards").exists() and not (out / "audit").exists() and not (out / "audit-2026-09.md").exists()
    assert (out / "bench" / "result.json").exists() and (out / "tampered-chain.jsonl").exists()
