"""N4: the committed live recording replays with sockets blocked and gives byte-equal cards.

fixtures/meko/demo-cards.sha256 holds the hash of every card a no-key replay of the live recording
(`make record SCENARIO=demo`, 2026-12-07) writes; this replays fixtures/meko/demo.jsonl + llm-demo.jsonl with no key
and every socket refused, then compares hashes file by file.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "fixtures" / "meko"
GOLDEN = FX / "demo-cards.sha256"

NO_NET = '''
import socket
def _refuse(*a, **k):
    raise OSError("network blocked by test_replay_golden")
socket.socket.connect = _refuse
socket.socket.connect_ex = _refuse
socket.create_connection = _refuse
socket.getaddrinfo = _refuse
'''


def _golden() -> dict[str, str]:
    rows = [ln.split() for ln in GOLDEN.read_text().splitlines() if ln.strip()]
    return {name: sha for sha, name in rows}


def test_replay_demo_is_byte_equal_to_recording(tmp_path):
    assert (FX / "demo.jsonl").exists() and GOLDEN.exists(), "Fix: run `make record SCENARIO=demo` and commit fixtures/meko"
    (tmp_path / "sitecustomize.py").write_text(NO_NET)
    out = tmp_path / "out"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MEKO_", "GB_", "ANTHROPIC_", "AMP_"))}
    env.update(PYTHONPATH=f"{tmp_path}{os.pathsep}{ROOT}", MEKO_MODE="replay", GB_LLM="replay",
               GB_FIXTURES=str(FX), GB_OUT=str(out), GB_DB_URL=f"sqlite:///{out}/ledger.db",
               GB_QUOTA_FILE=str(tmp_path / "quota.jsonl"))
    r = subprocess.run([sys.executable, "-m", "countersign", "demo"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    want = _golden()
    got = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((out / "cards").iterdir()) if p.is_file()}
    assert sorted(got) == sorted(want), "card set differs from the recording"
    diff = [n for n in want if got[n] != want[n]]
    assert not diff, f"{len(diff)} cards differ from the recording, first: {diff[:3]}"
