"""tools/preflight_bench.py: the zero-quota gate before a live bench seed.."""
import importlib.util
import json
from pathlib import Path

import pytest

from countersign.config import LIFETIME, PHASE_CAPS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def pb():
    spec = importlib.util.spec_from_file_location("preflight_bench", ROOT / "tools" / "preflight_bench.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fixed(fails):
    assert fails and all("Fix:" in f for f in fails), fails


def test_bench_cap_raised_lifetime_unchanged():
    assert PHASE_CAPS["bench"]["turns"] == 272
    assert LIFETIME["turns"] == 1000
    assert sum(c["turns"] for c in PHASE_CAPS.values()) <= LIFETIME["turns"] - 50


def test_two_seeds_fit_the_bench_phase(pb, tmp_path):
    # real ledger state on 2026-12-07: bench already used 80 turns; each live seed may charge up to 96
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("".join(json.dumps({"phase": "bench", "tool": "conversation_add_message",
                                          "turns": 1, "searches": 0, "mem": 1, "datapacks": 0}) + "\n"
                              for _ in range(80)))
    room = pb._room(ledger)
    assert room["turns"] >= 2 * 96
    assert pb.check_counts({"turns": 96, "searches": 20, "mem": 96, "datapacks": 0}, 96, 20, room) == []
    _fixed(pb.check_counts({"turns": 96, "searches": 0, "mem": 0, "datapacks": 0}, 96, 20, {"turns": 0}))


def test_counts_refuse_over_run_cap(pb):
    _fixed(pb.check_counts({"turns": 97, "searches": 0, "mem": 0, "datapacks": 0}, 96, 20))
    _fixed(pb.check_counts({"turns": 10, "searches": 21, "mem": 0, "datapacks": 0}, 96, 20))
    _fixed(pb.check_counts({"turns": 10, "searches": 0, "mem": 0, "datapacks": 1}, 96, 20))


def test_tally_uses_quota_costs(pb):
    t = pb.tally([{"arm": "A", "tool": "conversation_add_message"}, {"arm": "A", "tool": "context_search"},
                  {"arm": "B", "tool": "conversation_add_message"}, {"arm": "B", "tool": "conversation_get"}])
    assert t["total"] == {"turns": 2, "searches": 1, "mem": 2, "datapacks": 0}
    assert t["B"]["searches"] == 0


def test_control_flags_memory_in_arm_b(pb):
    ok_prompt = {"arm": "B", "agent": "security", "full_policy": False, "learnings": False, "memory_refs": []}
    assert pb.check_control([{"arm": "A", "tool": "context_search"}], [ok_prompt]) == []
    _fixed(pb.check_control([{"arm": "B", "tool": "context_search"}], [ok_prompt]))
    _fixed(pb.check_control([{"arm": "B", "tool": "memory_search"}], [ok_prompt]))
    _fixed(pb.check_control([], [{**ok_prompt, "learnings": True}]))
    _fixed(pb.check_control([], [{**ok_prompt, "memory_refs": ["mem:abc"]}]))
    _fixed(pb.check_control([], [{**ok_prompt, "arm": "A", "full_policy": True}, ok_prompt]))
    _fixed(pb.check_control([], []))  # no arm B prompt built: the check proved nothing


def test_scan_prompt_reads_the_request_body(pb):
    body = {"facts": [{"ref": "mem:1"}, {"ref": "pr:2"}], "learnings": [{"id": 1}]}
    s = pb.scan_prompt(f"head\n\n## Request\n{json.dumps(body)}\n\n## Full policy\nwhole policy\n")
    assert s["full_policy"] and s["learnings"] and s["memory_refs"] == ["mem:1"]
    plain = 'h\n\n## Request\n{"facts": []}\n'
    assert pb.scan_prompt(plain) == {"full_policy": False, "learnings": False, "memory_refs": [], "chars": len(plain)}


def test_paths_never_fixtures_and_new(pb, tmp_path):
    _fixed(pb.check_paths(str(ROOT / "fixtures" / "meko"), None))
    _fixed(pb.check_paths(None, str(ROOT / "fixtures")))
    used = tmp_path / "used"
    used.mkdir()
    (used / "bench.jsonl").write_text("{}\n")
    _fixed(pb.check_paths(str(used), None))
    assert pb.check_paths(str(tmp_path / "new-fx"), str(tmp_path / "new-out")) == []


def test_end_to_end_fake_seed_passes_and_leaves_ledger(pb, tmp_path, capsys):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("")
    rc = pb.main(["--seed", "1", "--ledger", str(ledger), "--record-fixtures", str(tmp_path / "fx"),
                  "--out", str(tmp_path / "out")])
    out = capsys.readouterr().out
    assert rc == 0, out[-1500:]
    assert "control check: PASS" in out and "PREFLIGHT BENCH PASS" in out
    assert ledger.read_text() == ""
