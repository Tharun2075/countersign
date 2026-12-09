"""WP7 viewer tests. Cards are synthesized fixtures (WP3 not required)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from countersign.site import build_site

LOCK = Path(__file__).resolve().parent.parent / "BRAND.lock"  # the repo copy


def _card(pr, outcome, clauses, **kw):
    c = {"schema": "gbp.card/1", "pr_id": pr, "amount_inr": 290000, "cost_centre": "CC-OPS", "requester": "E-01",
         "vendor_id": "V-001", "outcome": outcome, "escalate_to": None, "deciding_clauses": clauses,
         "why_plain": f"Because of {clauses[0]}.", "learnings_cited": [], "steps": [], "retrievals": [],
         "denials": [], "meko": {"mode": "fake", "conversation_id": "conv-1", "message_ids": ["msg-1"]},
         "status": "final", "audit": {"chain_seq": 3, "card_sha256": "ab" * 32}}
    c.update(kw)
    return c


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    (out / "cards").mkdir()
    cards = []
    for i in range(1, 41):
        cards.append(_card(f"PR-{i:04d}", "approve", ["4.1"]))
    cards[22] = _card("PR-0023", "reject", ["7.3"])
    cards[18] = _card("PR-0019", "escalate", ["6.3", "4.4"], escalate_to="procurement_committee",
                      learnings_cited=[{"learn_id": "L-01", "source_override": "OV-01", "source_pr": "PR-0012",
                                        "decided_by": "Rohan Testwell", "decided_on": "2026-09-09",
                                        "memory_id": "m-1", "retrieval_source": "meko_memory"}],
                      agent_proposals=[{"agent": "approver", "proposal": "approve", "rationale": "looks fine"}],
                      verifier={"outcome": "escalate", "deciding_clauses": ["6.3"], "agrees_with_approver": False})
    for n in (29, 34, 38):
        cards[n - 1] = _card(f"PR-{n:04d}", "approve", ["7.5"],
                             learnings_cited=[{"learn_id": "L-02", "source_override": "OV-02", "source_pr": "PR-0026",
                                               "decided_by": "Kavya Samplekar", "decided_on": "2026-09-20",
                                               "retrieval_source": "meko_memory"}])
    for c in cards:
        (out / "cards" / f"{c['pr_id']}.json").write_text(json.dumps(c))
    for n in (29, 34, 38):
        (out / "cards" / f"PR-{n:04d}.r1.json").write_text(json.dumps(
            _card(f"PR-{n:04d}", "escalate", ["7.5"], supersedes="x")))
    (out / "audit-2026-09.md").write_text("# Audit\nsynthetic")
    (out / "bench").mkdir()
    (out / "bench" / "chart.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect fill="#A64476"/></svg>')
    return build_site(out)


def test_pages_exist(site):
    for p in ["index.html", "audit.html", "metrics.html", "learnings/L-01.html", "learnings/L-02.html",
              "cards/PR-0019.html", "assets/site.css", "assets/fonts/Geist-Variable.woff2"]:
        assert (site / p).exists(), p


def test_index_lists_all_43_cards_and_start_here(site):
    h = (site / "index.html").read_text()
    assert len(re.findall(r'<li class="card" data-card="', h)) == 43  # 40 PRs plus 3 reopened *.r1 cards
    assert "Start here: PR-0019" in h and "6.3" in h and "OV-01" in h and "Rohan Testwell" in h


def test_card_disagreement_and_override(site):
    h = (site / "cards/PR-0019.html").read_text()
    assert "Approver agent proposed" in h and "verifier decided" in h and "approve" in h
    assert "OV-01" in h and "PR-0012" in h and 'data-copy="conv-1"' in h and "Meko" in h


def test_learning_blast_radius(site):
    h = (site / "learnings/L-02.html").read_text()
    for pr in ("PR-0029", "PR-0034", "PR-0038"):
        assert pr in h
    assert "Blast radius" in h and "OV-02" in h


def test_audit_verify_command(site):
    assert "python tools/verify_chain.py" in (site / "audit.html").read_text()


def test_no_external_requests_or_claims(site):
    for p in site.rglob("*.html"):
        t = p.read_text()
        assert not re.search(r'(?:src|href)="https?://', t), p
    for p in site.rglob("*"):
        if p.suffix in {".html", ".css", ".js"}:
            low = p.read_text().lower()
            for bad in ("audit" + "-grade", "dpdp" + " compliant", "93" + "%", "45" + "%"):
                assert bad not in low, (p, bad)


# brand-check pins the lock sha in the brand register and in tokens.css; the repo copy carries plain labels
# (approved_by/method_run) instead of local paths, so the pin is checked against the registered master and
# the repo copy must equal it in every other field.
MASTER = Path.home() / ".workflow" / "scratch" / "marketing" / "brand" / "contextcon-remember-everything-hackerearth" / "BRAND.lock"
LABELS = {"approved_by", "method_run"}


@pytest.mark.skipif(not MASTER.exists() or not LOCK.exists(), reason="master or repo lock absent")
def test_repo_lock_matches_master_except_labels():
    repo, master = json.loads(LOCK.read_text()), json.loads(MASTER.read_text())
    assert {k: v for k, v in repo.items() if k not in LABELS} == {k: v for k, v in master.items() if k not in LABELS}
    for k in LABELS & repo.keys():
        assert "/" + "Users/" not in str(repo[k]) and "/" + "home/" not in str(repo[k]), k


@pytest.mark.skipif(not shutil.which("brand-check") or not MASTER.exists(), reason="brand-check or master lock absent")
def test_brand_check(site):
    r = subprocess.run(["brand-check", str(site), "--lock", str(MASTER)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-500:] + r.stderr[-500:]


def test_policy_text_strips_markdown_emphasis():
    from countersign.site import _policy_text
    lines = ["# Policy", "**3.3** A request with __two__ quotes stays plain."]
    assert _policy_text("policy.md#L2", lines) == "3.3 A request with two quotes stays plain."
    assert _policy_text("policy.md#L9", lines) == ""
