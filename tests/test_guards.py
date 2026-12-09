"""Guards: per-run quota cap, env check at start, payload check, bench needs runs/seed."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from countersign.config import Config
from countersign.meko import quota
from countersign.meko.client import Meko

ROOT = Path(__file__).resolve().parents[1]
TURN = ("conversation_add_message", {"conversation_id": "c", "role": "user", "content": "hi"})


def cfg(tmp: Path, ledger: Path) -> Config:
    return Config(mode="record", out=tmp / "out", db_url="sqlite:///:memory:", quota_file=ledger,
                  quota_phase="dev", llm="off", crash_after=None, fixtures=tmp, scenario="t")


class Spy:
    def __init__(self):
        self.calls = []

    async def send(self, tool, args):
        self.calls.append(tool)
        return {"ok": True}


def _ledger(tmp: Path, n: int = 3) -> Path:
    led = tmp / "ledger.jsonl"
    led.write_text("".join(json.dumps({"phase": "dev", "tool": "x", "cost": {"turns": 1}}) + "\n" for _ in range(n)))
    return led


# per-run quota cap ------------------------------------------------------------------------------------------------------------
def test_run_cap_refuses_call_over_n_before_transport(tmp_path, monkeypatch):
    led = _ledger(tmp_path)
    monkeypatch.setenv("GB_RUN_LEDGER_START", "3")
    monkeypatch.setenv("GB_RUN_MAX_TURNS", "2")
    spy, m = Spy(), None
    m = Meko(cfg(tmp_path, led), transport=spy)
    for _ in range(2):
        asyncio.run(m.call(*TURN))
    with pytest.raises(quota.QuotaRefused, match=r"run cap turns 2\+1 > 2.*Fix:"):
        asyncio.run(m.call(*TURN))
    assert len(spy.calls) == 2  # the 3rd never reached the transport
    assert len(led.read_text().splitlines()) == 5  # and was never charged


def test_run_cap_without_start_refuses(tmp_path, monkeypatch):
    monkeypatch.delenv("GB_RUN_LEDGER_START", raising=False)
    monkeypatch.setenv("GB_RUN_MAX_TURNS", "5")
    spy = Spy()
    with pytest.raises(quota.QuotaRefused, match="Fix: start the run through tools/quota-run"):
        asyncio.run(Meko(cfg(tmp_path, _ledger(tmp_path)), transport=spy).call(*TURN))
    assert spy.calls == []


def test_quota_run_needs_caps(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GB_RUN_")}
    env["GB_QUOTA_FILE"] = str(_ledger(tmp_path))
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "quota-run"), "--", "true"], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 2
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "quota-run"), "--max-turns", "1", "--max-searches", "0",
                        "--", sys.executable, "-c", "import os; print(os.environ['GB_RUN_LEDGER_START'])"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "3" in r.stdout


# env check at start ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("env,needle", [
    ({"GB_LLM": "claud"}, "Fix: export GB_LLM="),
    ({"MEKO_MODE": "recrod"}, "Fix: export MEKO_MODE="),
    ({"MEKO_MODE": "record", "GB_QUOTA_PHASE": "x", "GB_QUOTA_FILE": "/a/l.jsonl"}, "Fix: export GB_QUOTA_PHASE="),
    ({"MEKO_MODE": "live", "GB_QUOTA_PHASE": "record", "GB_QUOTA_FILE": "rel.jsonl"}, "Fix: export GB_QUOTA_FILE="),
])
def test_check_env_refuses_bad_env(env, needle):
    from countersign.__main__ import check_env
    assert needle in (check_env(env) or "")


def test_bad_gb_llm_refused_at_start(monkeypatch, capsys):
    from countersign import __main__ as cli
    monkeypatch.setenv("GB_LLM", "claud")
    assert cli.main(["demo"]) == 2
    assert "Fix: export GB_LLM=" in capsys.readouterr().err
    assert cli.check_env({"GB_LLM": "off", "MEKO_MODE": "fake"}) is None


# bench needs runs/seed ------------------------------------------------------------------------------------------------------------
def test_bare_make_bench_refused():
    r = subprocess.run(["make", "-s", "bench", f"PY={sys.executable}"], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "MEKO_MODE": "fake"})
    assert r.returncode != 0 and "Fix: make bench RUNS=" in r.stdout + r.stderr


def test_bench_cli_needs_runs_and_seed(capsys):
    from countersign import __main__ as cli
    assert cli.main(["bench"]) == 2
    assert "Fix: make bench RUNS=" in capsys.readouterr().err


# payload check ------------------------------------------------------------------------------------------------------------
def test_payload_check_flags_sql_and_size():
    sys.path.insert(0, str(ROOT / "tools"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("clp", ROOT / "tools" / "check_live_payloads.py")
    clp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(clp)
    ok = {"tool": "conversation_add_message", "args": {"conversation_id": "c", "role": "user", "content": "fine"}}
    sql = {"tool": "conversation_add_message",
           "args": {"conversation_id": "c", "role": "user", "content": "ran SELECT id FROM vendors"}}
    big = {"tool": "conversation_add_message", "args": {"conversation_id": "c", "role": "user", "content": "x"},
           "bytes": 31 * 1024}
    fails, _, _ = clp.check_rows(list(enumerate([ok, sql, big])))
    assert not any("row 0" in f for f in fails)
    assert any("row 1" in f and "SQL text" in f and "Fix:" in f for f in fails)
    assert any("row 2" in f and "hard guard" in f and "Fix:" in f for f in fails)
