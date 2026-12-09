import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_cross_agent_l01_proof():
    p = subprocess.run([sys.executable, "tools/cross_agent_check.py"], cwd=ROOT, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-2000:]
    assert "OK cross-agent L-01" in p.stdout
