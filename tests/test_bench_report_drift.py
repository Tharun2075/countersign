"""METRICS.md bench section must equal what tools/bench_report.py renders from the committed summaries."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _tool():
    spec = importlib.util.spec_from_file_location("bench_report", ROOT / "tools" / "bench_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_metrics_bench_section_has_no_drift(capsys):
    rc = _tool().main(["--check"])
    out = capsys.readouterr().out
    assert rc == 0, out + "\nFix: run python3 tools/bench_report.py"


def test_bench_section_states_its_limits():
    tool = _tool()
    block = tool.render(tool.load())
    assert "2 seeds only, not a significance test" in block
    assert "Spurious citation" in block and "blocked 0 calls" in block
    assert "93%" not in block and "45%" not in block


def test_drift_check_prints_fix(tmp_path, monkeypatch, capsys):
    tool = _tool()
    fake = tmp_path / "METRICS.md"
    fake.write_text((ROOT / "METRICS.md").read_text(encoding="utf-8").replace("0.625", "0.7", 1), encoding="utf-8")
    monkeypatch.setattr(tool, "METRICS", fake)
    assert tool.main(["--check"]) == 1
    assert "Fix: run python3 tools/bench_report.py" in capsys.readouterr().out
