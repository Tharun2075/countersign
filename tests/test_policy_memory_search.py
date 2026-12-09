"""polsearch: policy runs its own Meko memory_search as gb-policy before it proposes.

The search is recorded once by tools/record_policy_search.py into fixtures/meko/policy-search.jsonl (keyed by
tool+args); a no-key replay must put the returned memory id on the policy step record and on the card citation.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "fixtures" / "meko"
SIDE = FX / "policy-search.jsonl"
L01 = "b9df59e0-408f-4b46-ba28-4b27986b6c13"


def test_side_file_holds_pr0019_search_as_gb_policy():
    rows = [json.loads(ln) for ln in SIDE.read_text().splitlines() if ln.strip()]
    hit = [r for r in rows if r["args"]["query"].startswith("PR-0019 ")]
    assert hit, "Fix: run `quota/polsearch-record.sh canary` (tool-made, never by hand)"
    r = hit[0]
    assert r["tool"] == "memory_search" and r["args"]["agent_id"] == "gb-policy" and r["args"].get("conversation_id")
    assert not r["result"].get("_isError")
    assert L01 in {h.get("id") for h in r["result"]["results"]}


@pytest.fixture(scope="module")
def pr0019(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("polsearch")
    out = tmp / "out"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MEKO_", "GB_", "ANTHROPIC_", "AMP_"))}
    env.update(MEKO_MODE="replay", GB_LLM="replay", GB_FIXTURES=str(FX), GB_OUT=str(out),
               GB_DB_URL=f"sqlite:///{out}/ledger.db", GB_QUOTA_FILE=str(tmp / "quota.jsonl"))
    r = subprocess.run([sys.executable, "-m", "countersign", "demo"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    return json.loads((out / "cards" / "PR-0019.json").read_text()), (out / "cards" / "PR-0019.md").read_text()


def test_policy_step_record_carries_memory_id(pr0019):
    card, _ = pr0019
    pol = next(s for s in card["steps"] if s.get("policy_memory_search") is not None)
    hits = pol["policy_memory_search"]
    assert any(h["memory_id"] == L01 and h["learn_id"] == "L-01" and h["agent_id"] == "gb-policy"
               and h["tool"] == "memory_search" for h in hits), hits


def test_pr0019_card_cites_l01_found_by_policy_search(pr0019):
    card, md = pr0019
    c = next(c for c in card["learnings_cited"] if c.get("policy_memory_id"))
    assert c["policy_memory_id"] == L01 and c["found_by_agent_id"] == "gb-policy"
    assert "found by policy's own Meko memory_search" in md and L01 in md
