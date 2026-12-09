"""Fake-mode crash then resume across two processes (the fake Meko store persists to out/fake-meko.json)."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(args, out, **extra):
    env = {**os.environ, "MEKO_MODE": "fake", "GB_LLM": "off", "GB_OUT": str(out),
           "GB_DB_URL": f"sqlite:///{out}/ledger.db", **extra}
    return subprocess.run([sys.executable, "-m", "countersign", *args], cwd=ROOT, env=env, capture_output=True, text=True)


def test_crash_then_resume_in_new_process(tmp_path):
    out = tmp_path / "out"
    r = _run(["run", "--pr", "PR-0031"], out, GB_CRASH_AFTER="budget")
    assert r.returncode != 0
    assert (out / "fake-meko.json").exists()
    r = _run(["resume", "--pr", "PR-0031"], out)
    assert r.returncode == 0, r.stderr[-500:]
    assert "PR-0031" in r.stdout


def test_verify_subcommand(tmp_path):
    out = tmp_path / "out"
    assert _run(["run", "--pr", "PR-0031"], out).returncode == 0
    r = _run(["verify"], out)
    assert r.returncode == 0, r.stdout[-300:] + r.stderr[-300:]
