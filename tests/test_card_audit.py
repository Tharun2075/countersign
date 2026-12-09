"""WP5 tests: T4, T5, T6, N6. WP1/WP3/WP4 pieces are stubbed here; no network, no LLM."""
import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from countersign import audit, card as cardmod, explain, traces

ROOT = Path(__file__).resolve().parent.parent
BANNED = re.compile("|".join(["attem" + "pted", "audit" + "-grade", "s" + "ox", "compl" + "iant"]), re.I)
LC = {"learn_id": "L-01", "memory_id": "M-1", "source_override": "OV-01", "source_pr": "PR-0012",
      "decided_by": "Rohan Testwell", "decided_on": "2026-09-09", "retrieval_source": "memory"}


def make_card(i, *, agree=True, cited=False, supersedes=None):
    pr = {"pr_id": f"PR-{i:04d}", "amount_inr": 100000 + i, "cost_centre_id": "CC-1", "requester_id": "E-1",
          "vendor_id": "V-1"}
    esc = i % 3 == 0
    outcome = "escalate" if esc else "approve"
    finding = {"clause": "6.3", "result": "flag" if esc else "pass",
               "evidence": ["Same vendor appears in 3 split requests within 7 days"], "agent": "splitter", "text_ref": "policy#6.3"}
    step = {"step": "split_check", "agent": "splitter", "started_at": "t0", "ended_at": "t1", "inputs_ref": ["pr"],
            "findings": [finding], "denied": [{"agent": "splitter", "asked_for": "hr_records", "rule": "5.2", "at": "t0"}] if i == 1 else [],
            "message_id": f"msg-{i}", "checkpoint": None}
    ctx = {"pr": pr, "conversation_id": f"conv-{i}", "message_ids": [f"msg-{i}"], "mode": "fake",
           "datapacks": ["dp1"], "artifact_key": f"gb-{i}", "recorded_on": "2026-09-30",
           "learnings_cited": [LC] if cited else [], "supersedes": supersedes,
           "agent_proposals": [{"agent": "approver", "proposal": "approve" if not agree else outcome, "model": "fake", "rationale": "r"}]}
    return cardmod.build_card(ctx, [step], outcome, "procurement_committee" if esc else None,
                              ["6.3"] if esc else [], "approve" if cited else outcome)


def chain_lines(out):
    return (out / "audit" / "chain.jsonl").read_text().splitlines()


@pytest.fixture
def run(tmp_path):
    for i in range(1, 13):
        cardmod.write_card(tmp_path, make_card(i, cited=(i == 3)))
    return tmp_path


def verify(out, *extra):
    return subprocess.run([sys.executable, str(ROOT / "tools/verify_chain.py"), str(out / "audit/chain.jsonl"),
                           "--cards", str(out / "cards"), *extra], capture_output=True, text=True)


def test_t4_cards_have_conversation(run):
    cards = [json.loads(p.read_text()) for p in (run / "cards").glob("*.json")]
    assert len(cards) >= 10 and all(c["meko"]["conversation_id"] for c in cards)
    schema = json.loads((ROOT / "docs/card-schema.json").read_text())
    for c in cards:
        assert not [k for k in schema["required"] if k not in c]
        assert c["audit"]["card_sha256"] == cardmod.card_sha256(c)


def test_t5_card_answers_four_questions(run):
    md = (run / "cards/PR-0003.md").read_text().splitlines()
    assert md[0].startswith("Verdict: ESCALATE") and md[1].startswith("Clause: 6.3")
    assert "procurement_committee" in md[2]
    body = "\n".join(md)
    assert "L-01 <- OV-01 (Rohan Testwell, 2026-09-09, PR-0012)" in body
    assert "Without these learnings the outcome would be approve" in body
    assert not BANNED.search(body)


def test_why_plain_short_and_clean(run):
    for p in (run / "cards").glob("*.json"):
        c = json.loads(p.read_text())
        text, llm = explain.why_plain(c)
        assert len(text.split()) <= 60 and llm == {"used": False, "model": None} and not BANNED.search(text)


def test_disagreement_line():
    c = make_card(3, agree=False)
    assert c["verifier"]["agrees_with_approver"] is False
    assert "Approver agent proposed approve; verifier decided escalate under clause 6.3" in cardmod.render_md(c)
    assert explain.disagreement_line(make_card(3)) is None


def test_chain_ok_and_n6_byte_flip(run):
    r = verify(run)
    assert r.returncode == 0 and "OK records=13 cards=12" in r.stdout, r.stdout
    lines = chain_lines(run)
    assert json.loads(lines[7])["seq"] == 7
    i = lines[7].index('"hash":"') + 8
    lines[7] = lines[7][:i] + ("0" if lines[7][i] != "0" else "1") + lines[7][i + 1:]  # one raw character
    (run / "audit/chain.jsonl").write_text("\n".join(lines) + "\n")
    r = verify(run)
    assert r.returncode == 1 and "FIRST_BAD seq=7" in r.stdout, r.stdout


def test_n6_edited_card(run):
    p = run / "cards/PR-0002.json"
    c = json.loads(p.read_text())
    c["outcome"] = "reject"
    p.write_text(json.dumps(c))
    r = verify(run)
    assert r.returncode == 1 and "card hash not in chain" in r.stdout


def test_head_mismatch_detected(run):
    r = verify(run, "--head", "f" * 64)
    assert r.returncode == 1 and "HEAD_MISMATCH" in r.stdout


def test_reopened_card_gets_r_suffix(run):
    p = cardmod.write_card(run, make_card(2, supersedes="PR-0002"))
    assert p.name == "PR-0002.r1.json" and verify(run).returncode == 0


def test_anchor_head(run):
    class M:
        calls = []
        async def call(self, tool, args):
            self.calls.append((tool, args))
    m = M()
    asyncio.run(audit.anchor_head(m, run))
    assert m.calls[0][0] == "artifact_put" and m.calls[0][1]["content"] == audit.head(run)
    assert verify(run).returncode == 0


class FakeMeko:
    def __init__(self, convs):
        self.convs = convs
    async def call(self, tool, args):
        assert tool == "conversation_get"
        return self.convs[args["conversation_id"]]


def _conv(i):
    esc = i % 2 == 0
    meta = {"pr_id": f"PR-{i:04d}", "business_date": "2026-09-1%d" % (i % 9) if i < 9 else "2026-10-01",
            "outcome": "escalate" if esc else "approve", "deciding_clauses": ["6.3"] if esc else [],
            "learnings_cited": [{"learn_id": "L-01"}] if i == 2 else [],
            "verifier": {"agrees_with_approver": i != 4}, "reopen_of": "PR-0001" if i == 6 else None}
    return {"metadata": repr(meta), "messages": [
        {"id": f"m{i}", "metadata": json.dumps({"step": "s", "agent": "splitter",
                                                 "denied": [{"agent": "splitter", "rule": "5.2"}] if i == 1 else []})}]}


def test_t6_report_and_recount(tmp_path):
    convs = {f"c{i}": _conv(i) for i in range(1, 11)}
    for cid in convs:
        asyncio.run(traces.export_trace(FakeMeko(convs), tmp_path, cid))
    rep = audit.report(tmp_path, "2026-09")
    assert rep.name == "audit-2026-09.md" and not BANNED.search(rep.read_text())
    tool = [sys.executable, str(ROOT / "tools/recount_traces.py"), str(tmp_path / "traces"), str(rep)]
    r = subprocess.run(tool, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    assert "| decisions | total | 8 |" in rep.read_text()  # PRs 9, 10 are October
    rep.write_text(rep.read_text().replace("| outcome | escalate | 4 |", "| outcome | escalate | 5 |"))
    assert subprocess.run(tool, capture_output=True, text=True).returncode == 1
    rep.write_text(rep.read_text().replace("| outcome | escalate | 5 |", "| outcome | escalate | 4 |") + "\nWe saw 17 cases.\n")
    assert "underived number" in subprocess.run(tool, capture_output=True, text=True).stdout


def test_recount_fails_on_empty_period(tmp_path):
    (tmp_path / "traces").mkdir()
    rep = tmp_path / "audit-2026-09.md"
    rep.write_text("# Audit report 2026-09\n\n| section | key | count |\n|---|---|---|\n")
    r = subprocess.run([sys.executable, str(ROOT / "tools/recount_traces.py"), str(tmp_path / "traces"), str(rep)],
                       capture_output=True, text=True)
    assert r.returncode == 1
