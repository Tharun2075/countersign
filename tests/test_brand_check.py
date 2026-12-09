"""brand_check must see the bench chart: its code (chart_svg.py) and every committed chart.svg."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _copy(tmp: Path) -> Path:
    for rel in ("tools/brand_check.py", "BRAND.lock", "brand-tokens/tokens.css", "countersign/chart_svg.py",
                "countersign/site.py", "results/bench-live/seed1/chart.svg"):
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp / rel)
    return tmp


def _run(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / "tools/brand_check.py")], capture_output=True, text=True)


def test_chart_code_and_svg_have_no_literals():
    src = (ROOT / "countersign/chart_svg.py").read_text()
    assert not re.search(r"#[0-9A-Fa-f]{3,6}\b|sans-serif", src)
    out = _run(ROOT)
    assert out.returncode == 0, out.stdout[-800:]


def test_planted_hex_in_chart_code_fails_with_fix(tmp_path):
    root = _copy(tmp_path)
    p = root / "countersign/chart_svg.py"
    p.write_text(p.read_text() + '\n_GRID = "#D9D4CC"\n')
    out = _run(root)
    assert out.returncode == 1
    line = next(ln for ln in out.stdout.splitlines() if "chart_svg.py" in ln)
    assert "#D9D4CC" in line and "Fix:" in line


def test_generic_font_in_committed_chart_fails_with_fix(tmp_path):
    root = _copy(tmp_path)
    p = root / "results/bench-live/seed1/chart.svg"
    p.write_text(re.sub(r'font-family="[^"]*"', 'font-family="sans-serif"', p.read_text(), count=1))
    out = _run(root)
    assert out.returncode == 1
    line = next(ln for ln in out.stdout.splitlines() if "chart.svg" in ln)
    assert "sans-serif" in line and "Fix:" in line
