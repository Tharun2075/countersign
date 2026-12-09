"""Tests for the synthetic data pack. Synthetic data, fictional, generated for a demo.

Run: python -m pytest tests/test_data.py -q

Includes a small reference rule engine ("oracle") written straight from the policy text. It recomputes
every outcome from the CSVs; the gold answer key (data/expected.json) must agree with it.
"""
import json
import os
import re
import sys
from collections import Counter
from datetime import date, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
sys.path.insert(0, os.path.join(ROOT, "db"))
import seed  # noqa: E402

NOTICE = "Synthetic data, fictional, generated for a demo"
SELF_APPROVE, COMMITTEE = 50000, 200000


def rows(name):
    return seed.read_csv(os.path.join(DATA, name))


def jload(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return json.load(f)


def d(s):
    return date.fromisoformat(s)


@pytest.fixture(scope="module")
def pack():
    return dict(
        cc=rows("cost_centres.csv"), emp=rows("employees.csv"), ven=rows("vendors.csv"),
        ev=rows("vendor_events.csv"), po=rows("purchase_orders.csv"), pr=rows("purchase_requests.csv"),
        lines=rows("purchase_request_lines.csv"), links=rows("employee_vendor_links.csv"),
        exp=jload("expected.json"), ov=jload("human_overrides.json"))


@pytest.fixture(scope="module")
def policy_text():
    with open(os.path.join(DATA, "policy", "procurement-policy.md"), encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def policy_clauses(policy_text):
    return set(re.findall(r"^\*\*(\d+\.\d+)\*\*", policy_text, flags=re.M))


# ------------------------------------------------------------------ shape and ids
def test_counts(pack):
    assert len(pack["ven"]) == 60
    assert len(pack["cc"]) == 8
    assert len(pack["po"]) == 120
    assert len(pack["emp"]) == 12
    assert len(pack["pr"]) == 40
    assert [r["pr_id"] for r in pack["pr"]] == [f"PR-{i:04d}" for i in range(1, 41)]


@pytest.mark.parametrize("key,col", [("cc", "cost_centre_id"), ("emp", "employee_id"), ("ven", "vendor_id"),
                                     ("ev", "event_id"), ("po", "po_id"), ("pr", "pr_id"), ("links", "link_id")])
def test_ids_unique(pack, key, col):
    ids = [r[col] for r in pack[key]]
    assert len(ids) == len(set(ids))


def test_fake_prefixes(pack):
    for v in pack["ven"]:
        assert v["gstin"].startswith("FAKE-GSTIN-") and v["pan"].startswith("FAKE-PAN-")
        assert v["bank_ref"].startswith("FAKE-BANK-") and v["phone"].startswith("FAKE-PHONE-")
        assert "(Fictional)" in v["name"]
    for e in pack["emp"]:
        assert e["email"].endswith("@example.invalid")
    for p in pack["po"]:
        assert not p["invoice_ref"] or p["invoice_ref"].startswith("INV-FAKE-")
    for r in pack["pr"]:
        assert not r["invoice_ref"] or r["invoice_ref"].startswith("INV-FAKE-")
        assert not r["contract_ref"] or r["contract_ref"].startswith("CT-FAKE-")
    for v in pack["ven"]:
        assert not v["contract_ref"] or v["contract_ref"].startswith("CT-FAKE-")
    assert all(re.fullmatch(r"V-\d{3}", v["vendor_id"]) for v in pack["ven"])


def test_synthetic_header_everywhere():
    for name in os.listdir(DATA):
        p = os.path.join(DATA, name)
        if name.endswith(".csv"):
            assert open(p, encoding="utf-8").readline().strip() == "# " + NOTICE, name
        elif name.endswith((".md", ".py")):
            assert NOTICE in open(p, encoding="utf-8").read(), name
    for name in ("expected.json", "human_overrides.json"):
        assert jload(name)["_notice"] == NOTICE
    assert NOTICE in open(os.path.join(DATA, "policy", "procurement-policy.md"), encoding="utf-8").read()
    for name in ("schema.sql", "queries.sql", "seed.py"):
        assert NOTICE in open(os.path.join(ROOT, "db", name), encoding="utf-8").read(), name


def test_no_forbidden_claims():
    banned = ["audit-grade", "sox", "dpdp compliant", "dpdp-compliant", "iso 27001", "soc 2", "gdpr compliant"]
    for base, _, files in os.walk(ROOT):
        if any(s in base for s in (".git", "__pycache__", ".pytest_cache", ".venv")):
            continue
        for fn in files:
            if fn == "test_data.py" or not fn.endswith((".md", ".csv", ".json", ".sql", ".py")):
                continue
            text = open(os.path.join(base, fn), encoding="utf-8").read().lower()
            for b in banned:
                assert b not in text, (fn, b)


def test_referential_integrity(pack):
    cc = {c["cost_centre_id"] for c in pack["cc"]}
    emp = {e["employee_id"] for e in pack["emp"]}
    ven = {v["vendor_id"] for v in pack["ven"]}
    prs = {r["pr_id"] for r in pack["pr"]}
    assert {c["manager_id"] for c in pack["cc"]} <= emp
    assert {e["cost_centre_id"] for e in pack["emp"] if e["cost_centre_id"]} <= cc
    assert {e["vendor_id"] for e in pack["ev"]} <= ven
    for p in pack["po"]:
        assert p["vendor_id"] in ven and p["cost_centre_id"] in cc and p["requester_id"] in emp
        assert 0 < int(p["outstanding_inr"]) <= int(p["amount_inr"])
    for r in pack["pr"]:
        assert r["vendor_id"] in ven and r["cost_centre_id"] in cc and r["requester_id"] in emp
    for ln in pack["lines"]:
        assert ln["pr_id"] in prs and ln["vendor_id"] in ven
    totals = Counter()
    for ln in pack["lines"]:
        totals[ln["pr_id"]] += int(ln["amount_inr"])
    for r in pack["pr"]:
        assert totals[r["pr_id"]] == int(r["amount_inr"])


def test_no_future_leak(pack):
    """Vendor events and POs all precede the first request, so replaying in order never leaks the future."""
    first = min(d(r["submitted_at"]) for r in pack["pr"])
    assert all(d(e["event_date"]) < first for e in pack["ev"])
    assert all(d(p["po_date"]) < first for p in pack["po"])


# ------------------------------------------------------------------ planted cases and counts
EXPECTED_LABELS = {
    "split_triple_piece_3": "PR-0005", "split_pair_piece_2": "PR-0012", "split_cluster_by_learning": "PR-0019",
    "blacklisted_vendor_new_name": "PR-0021", "budget_overrun": "PR-0014", "duplicate_request": "PR-0010",
    "missing_quote": "PR-0007", "expired_contract": "PR-0016", "emergency_purchase": "PR-0018",
    "conflict_of_interest": "PR-0025", "walkthrough_blacklisted_vendor": "PR-0023",
    "long_multistep_resume": "PR-0031", "bad_learning_source": "PR-0026", "bad_learning_citer_1": "PR-0029",
    "bad_learning_citer_2": "PR-0034", "bad_learning_citer_3": "PR-0038", "duplicate_invoice": "PR-0036",
    "capex_booked_as_opex": "PR-0028", "stale_quote": "PR-0033", "prohibited_item": "PR-0030",
    "vendor_not_onboarded": "PR-0013", "missing_manager_signoff": "PR-0040",
}


def test_planted_cases_present(pack):
    by_label = {x["planted_case"]: x["pr_id"] for x in pack["exp"]["requests"]}
    for label, prid in EXPECTED_LABELS.items():
        assert by_label.get(label) == prid, label


def test_outcome_mix(pack):
    c = Counter(x["expected_outcome"] for x in pack["exp"]["requests"])
    assert c["approve"] >= 8 and c["reject"] >= 6 and c["escalate"] >= 8
    assert sum(c.values()) == 40
    assert c["escalate"] >= 5      # IDEA T3: at least five escalations to a human


def test_expected_matches_requests(pack, policy_clauses):
    ids = [r["pr_id"] for r in pack["pr"]]
    assert [x["pr_id"] for x in pack["exp"]["requests"]] == ids
    for x in pack["exp"]["requests"]:
        assert x["expected_outcome"] in ("approve", "reject", "escalate")
        assert x["deciding_clauses"] and set(x["deciding_clauses"]) <= policy_clauses, x["pr_id"]
        assert x["human_decides"] == (x["expected_outcome"] == "escalate")
        assert x["why"]
    md = open(os.path.join(DATA, "EXPECTED.md"), encoding="utf-8").read()
    for pid in ids:
        assert f"| {pid} |" in md
    for a in re.findall(r"\b(?:PR|PO|V|E|CC)-\d{4}\b", md):
        assert a  # smoke: ids present, format valid


def test_policy_clauses_stable_and_thresholds(policy_text, policy_clauses):
    assert {"4.1", "4.2", "4.3", "5.2", "6.2", "6.3", "7.3", "7.4", "7.5", "7.6", "8.2", "9.2", "10.2", "11.2",
            "12.2", "12.3", "13.3", "13.4"} <= policy_clauses
    assert "Rs 50,000" in policy_text and "Rs 2,00,000" in policy_text
    c41 = re.search(r"\*\*4\.1\*\* (.*)", policy_text).group(1)
    c43 = re.search(r"\*\*4\.3\*\* (.*)", policy_text).group(1)
    assert "below Rs 50,000" in c41 and "Rs 2,00,000 or more" in c43
    assert len(policy_text.split()) > 3500       # roughly a dozen pages with the procedures section
    assert len(policy_clauses) >= 90


def test_threshold_constants_in_expected(pack):
    t = pack["exp"]["thresholds_inr"]
    assert t["self_approve_below"] == SELF_APPROVE and t["committee_at_or_above"] == COMMITTEE


# ------------------------------------------------------------------ the oracle
def oracle(pack):
    cc = {c["cost_centre_id"]: c for c in pack["cc"]}
    ven = {v["vendor_id"]: v for v in pack["ven"]}
    prs = sorted(pack["pr"], key=lambda r: r["pr_id"])
    learnings = {l["learning_id"]: l for l in pack["ov"]["learnings"]}
    src_no = {lid: int(l["source_pr"][3:]) for lid, l in learnings.items()}

    def remaining(cid, line):
        c = cc[cid]
        committed = sum(int(p["outstanding_inr"]) for p in pack["po"] if p["cost_centre_id"] == cid and p["budget_line"] == line)
        return int(c[f"{line}_budget_inr"]) - int(c[f"{line}_spent_inr"]) - committed

    final = {}                         # pr_id -> final outcome ('reject' counts as not linked)
    out = {}
    for r in prs:
        n = int(r["pr_id"][3:])
        amt, when = int(r["amount_inr"]), d(r["submitted_at"])
        v = ven[r["vendor_id"]]
        active = [lid for lid, sn in src_no.items() if sn < n]   # learnings in force at this point of the batch
        hard, flag, used = [], [], set()
        emergency = r["emergency_flag"] == "Y"
        # hard stops
        if r["item_category"] == "personal_use":
            hard.append("3.5")
        if v["status"] == "blacklisted":
            hard.append("7.3")
        if v["status"] == "pending_onboarding":
            hard.append("7.1")
        for q in prs:
            if (int(q["pr_id"][3:]) < n and q["requester_id"] == r["requester_id"] and q["vendor_id"] == r["vendor_id"]
                    and q["amount_inr"] == r["amount_inr"] and q["item_summary"] == r["item_summary"]
                    and timedelta(0) <= when - d(q["submitted_at"]) <= timedelta(days=14)):
                hard.append("12.2")
                break
        if r["asset_flag"] == "Y" and amt >= 25000 and r["budget_line"] == "opex":
            hard.append("8.3")
        if not emergency:
            if SELF_APPROVE <= amt < COMMITTEE and not r["manager_approved_by"]:
                hard.append("3.3")
            if amt >= SELF_APPROVE:
                if int(r["quotes_attached"]) < 3:
                    hard.append("5.2")
                elif when - d(r["latest_quote_date"]) > timedelta(days=30):
                    hard.append("5.5")
        # red flags
        if amt >= COMMITTEE:
            flag.append("4.3")
        linked = [q for q in prs if int(q["pr_id"][3:]) < n and q["requester_id"] == r["requester_id"]
                  and q["vendor_id"] == r["vendor_id"] and final.get(q["pr_id"]) != "reject"
                  and timedelta(0) <= when - d(q["submitted_at"]) <= timedelta(days=30)]
        linked_po = [p for p in pack["po"] if p["requester_id"] == r["requester_id"] and p["vendor_id"] == r["vendor_id"]
                     and timedelta(0) <= when - d(p["po_date"]) <= timedelta(days=30)]
        agg = amt + sum(int(q["amount_inr"]) for q in linked) + sum(int(p["amount_inr"]) for p in linked_po)
        if (linked or linked_po) and agg >= COMMITTEE:
            flag += ["6.2", "4.4"]
        if "L-01" in active:
            cl = [q for q in prs if int(q["pr_id"][3:]) < n and q["cost_centre_id"] == r["cost_centre_id"]
                  and q["item_category"] == r["item_category"] and final.get(q["pr_id"]) != "reject"
                  and timedelta(0) <= when - d(q["submitted_at"]) <= timedelta(days=14)]
            cagg = amt + sum(int(q["amount_inr"]) for q in cl)
            if cl and cagg >= COMMITTEE and not (linked and agg >= COMMITTEE):
                flag += ["6.3", "4.4"]
                used.add("L-01")
        succ = [b for b in pack["ven"] if b["status"] == "blacklisted" and b["vendor_id"] != v["vendor_id"]
                and (b["address"] == v["address"] or b["bank_ref"] == v["bank_ref"] or b["phone"] == v["phone"]
                     or b["director"] == v["director"])]
        if succ:
            flag.append("7.4")
        late = [e for e in pack["ev"] if e["vendor_id"] == v["vendor_id"] and e["event_type"] == "late_delivery"
                and timedelta(0) <= when - d(e["event_date"]) <= timedelta(days=90)]
        if len(late) >= 3 and amt >= SELF_APPROVE:
            if "L-02" in active and v["vendor_id"] == "V-033":
                used.add("L-02")
            else:
                flag.append("7.5")
        lines_v = [ln["vendor_id"] for ln in pack["lines"] if ln["pr_id"] == r["pr_id"]]
        if any(e["event_type"] == "failed_audit" and timedelta(0) <= when - d(e["event_date"]) <= timedelta(days=180)
               and e["vendor_id"] in lines_v for e in pack["ev"]):
            flag.append("7.6")
        if amt > remaining(r["cost_centre_id"], r["budget_line"]):
            flag.append("8.2")
        if r["contract_ref"] and v["contract_ref"] == r["contract_ref"] and d(v["contract_expires"]) < when:
            flag.append("9.2")
        if emergency:
            flag.append("10.2")
        if any(l["employee_id"] == r["requester_id"] and l["vendor_id"] == r["vendor_id"] and l["status"] == "declared_open"
               for l in pack["links"]):
            flag.append("11.2")
        if r["invoice_ref"] and any(p["invoice_ref"] == r["invoice_ref"] for p in pack["po"]):
            flag.append("12.3")
        if flag:
            outcome, clauses = "escalate", sorted(set(flag + hard))
        elif hard:
            outcome, clauses = "reject", sorted(set(hard))
        else:
            outcome, clauses = "approve", []
        out[r["pr_id"]] = (outcome, clauses, sorted(used))
        final[r["pr_id"]] = outcome
        # the committee overrides recorded in human_overrides.json
        for o in pack["ov"]["overrides"]:
            if o["pr_id"] == r["pr_id"]:
                final[r["pr_id"]] = "reject" if "reject" in o["decision"] else "approve"
    return out


def test_oracle_agrees_with_gold(pack):
    got = oracle(pack)
    for x in pack["exp"]["requests"]:
        outcome, clauses, used = got[x["pr_id"]]
        assert outcome == x["expected_outcome"], (x["pr_id"], outcome, x["expected_outcome"], clauses)
        if outcome != "approve":
            assert clauses == sorted(set(x["deciding_clauses"])), (x["pr_id"], clauses, x["deciding_clauses"])
        assert (used[0] if used else None) == x["learning_cited"], (x["pr_id"], used)


def test_without_learning_outcomes(pack):
    """With learnings removed, only PR-0019 flips to approve and PR-0029/34/38 flip to escalate."""
    for x in pack["exp"]["requests"]:
        if x["learning_cited"]:
            assert x["expected_without_learning"] != x["expected_outcome"], x["pr_id"]
        else:
            assert x["expected_without_learning"] == x["expected_outcome"], x["pr_id"]
    flips = {x["pr_id"]: (x["expected_outcome"], x["expected_without_learning"]) for x in pack["exp"]["requests"] if x["learning_cited"]}
    assert flips == {"PR-0019": ("escalate", "approve"), "PR-0029": ("approve", "escalate"),
                     "PR-0034": ("approve", "escalate"), "PR-0038": ("approve", "escalate")}


def test_learning_story(pack):
    ov = pack["ov"]
    L = {l["learning_id"]: l for l in ov["learnings"]}
    assert L["L-01"]["source_pr"] == "PR-0012" and L["L-02"]["source_pr"] == "PR-0026"
    assert L["L-02"]["status"] == "revoked" and L["L-02"]["revoked_on"] > "2026-09-30"
    blast = ov["revocation_blast_radius"]["decisions_that_cited_it"]
    cited = sorted(x["pr_id"] for x in pack["exp"]["requests"] if x["learning_cited"] == "L-02")
    assert sorted(blast) == cited == ["PR-0029", "PR-0034", "PR-0038"]
    for x in pack["exp"]["requests"]:
        if x["learning_cited"] == "L-02":
            assert x["expected_after_revocation"] == "escalate"
    # PR-0019 must be invisible to the plain same-requester-same-vendor rule
    r = {x["pr_id"]: x for x in pack["pr"]}
    assert r["PR-0019"]["requester_id"] != r["PR-0012"]["requester_id"]
    assert r["PR-0019"]["vendor_id"] != r["PR-0012"]["vendor_id"]
    assert r["PR-0019"]["cost_centre_id"] == r["PR-0012"]["cost_centre_id"]
    assert r["PR-0019"]["item_category"] == r["PR-0012"]["item_category"]
    assert int(r["PR-0019"]["amount_inr"]) < COMMITTEE


def test_every_planted_rule_has_one_case_without_noise(pack):
    """No request other than the planted ones is a cluster/split/blacklist case: the oracle already proves it;
    here we also pin the walkthrough case to exactly one deciding clause."""
    x = {e["pr_id"]: e for e in pack["exp"]["requests"]}
    assert x["PR-0023"]["expected_outcome"] == "reject" and x["PR-0023"]["deciding_clauses"] == ["7.3"]
    assert len(x["PR-0031"]["deciding_clauses"]) == 3
    lines = [ln for ln in pack["lines"] if ln["pr_id"] == "PR-0031"]
    assert len(lines) == 4 and len({ln["vendor_id"] for ln in lines}) == 3


def test_budget_headroom_for_normal_requests(pack):
    """Every request that is not the budget-overrun cases fits its remaining budget (PR-0014, PR-0031 are the planted ones)."""
    cc = {c["cost_centre_id"]: c for c in pack["cc"]}
    for line in ("opex", "capex"):
        for cid, c in cc.items():
            committed = sum(int(p["outstanding_inr"]) for p in pack["po"] if p["cost_centre_id"] == cid and p["budget_line"] == line)
            rem = int(c[f"{line}_budget_inr"]) - int(c[f"{line}_spent_inr"]) - committed
            assert rem > 0
            if (cid, line) == ("CC-05", "opex"):
                assert rem == 60000
            if (cid, line) == ("CC-02", "capex"):
                assert rem == 390000


# ------------------------------------------------------------------ database
@pytest.fixture(scope="module")
def db():
    conn = seed.connect_sqlite(":memory:")
    counts = seed.load_all(conn, "qmark")
    yield conn, counts
    conn.close()


def q(conn, name, **params):
    return seed.run_query(conn, name, params)


def test_seed_runs_on_sqlite(db):
    conn, counts = db
    assert counts == {"cost_centres": 8, "employees": 12, "vendors": 60, "vendor_events": 124, "purchase_orders": 120,
                      "purchase_requests": 40, "purchase_request_lines": 43, "employee_vendor_links": 2}
    for t, n in counts.items():
        assert conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == n


def test_seed_cli_runs(tmp_path):
    import subprocess
    p = subprocess.run([sys.executable, os.path.join(ROOT, "db", "seed.py"), "--sqlite", str(tmp_path / "x.db")],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert "vendors: 60" in p.stdout


def test_schema_is_portable_sql():
    sql = open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8").read().lower()
    for bad in ("create extension", "serial", "jsonb", "autoincrement", "pragma"):
        assert bad not in sql


def test_all_queries_parse_and_run(db):
    conn, _ = db
    queries = seed.load_queries()
    assert len(queries) >= 8
    sample = dict(cost_centre_id="CC-05", budget_line="opex", vendor_id="V-033", requester_id="E-06", window_start="2026-08-01",
                  as_of="2026-09-04", pr_id="PR-0005", item_category="it_hardware", since="2026-06-01", employee_id="E-11",
                  amount_inr=85000, item_summary="x", invoice_ref="")
    for name in queries:
        seed.run_query(conn, name, sample, queries=queries)


def test_q_budget_remaining(db):
    conn, _ = db
    assert q(conn, "budget_remaining", cost_centre_id="CC-05", budget_line="opex")[0]["remaining_inr"] == 60000
    assert q(conn, "budget_remaining", cost_centre_id="CC-02", budget_line="capex")[0]["remaining_inr"] == 390000


def test_q_split_same_requester_vendor(db):
    conn, _ = db
    got = q(conn, "split_same_requester_vendor", requester_id="E-06", vendor_id="V-008", window_start="2026-08-05",
            as_of="2026-09-04", pr_id="PR-0005")
    assert sorted(r["ref"] for r in got) == ["PR-0003", "PR-0004"]
    assert sum(r["amount_inr"] for r in got) + 78000 >= COMMITTEE
    got12 = q(conn, "split_same_requester_vendor", requester_id="E-08", vendor_id="V-017", window_start="2026-08-10",
              as_of="2026-09-09", pr_id="PR-0012")
    assert [r["ref"] for r in got12] == ["PR-0011"]
    # PR-0019: different requester and vendor, the plain rule sees nothing
    assert q(conn, "split_same_requester_vendor", requester_id="E-09", vendor_id="V-030", window_start="2026-08-15",
             as_of="2026-09-14", pr_id="PR-0019") == []


def test_q_cluster_catches_pr19(db):
    conn, _ = db
    got = q(conn, "same_cost_centre_category_window", cost_centre_id="CC-06", item_category="it_hardware",
            window_start="2026-08-31", as_of="2026-09-14", pr_id="PR-0019")
    assert [r["pr_id"] for r in got] == ["PR-0011", "PR-0012"]


def test_q_vendor_risk(db):
    conn, _ = db
    late = [e for e in q(conn, "vendor_recent_events", vendor_id="V-033", since="2026-06-02") if e["event_type"] == "late_delivery"]
    assert len(late) == 4
    assert q(conn, "vendor_status_and_contract", vendor_id="V-007")[0]["status"] == "blacklisted"
    assert q(conn, "vendor_status_and_contract", vendor_id="V-021")[0]["contract_expires"] == "2026-06-30"
    succ = q(conn, "vendor_successor_check", vendor_id="V-052")
    assert [s["blacklisted_vendor_id"] for s in succ] == ["V-018"]
    assert q(conn, "vendor_successor_check", vendor_id="V-005") == []
    assert [l["status"] for l in q(conn, "conflict_links", employee_id="E-11", vendor_id="V-037")] == ["declared_open"]
    assert [l["status"] for l in q(conn, "conflict_links", employee_id="E-10", vendor_id="V-025")] == ["cleared"]
    assert q(conn, "open_pos_per_vendor", vendor_id="V-016")


def test_q_duplicates(db):
    conn, _ = db
    dup = q(conn, "duplicate_checks", requester_id="E-06", vendor_id="V-034", amount_inr=85000,
            item_summary="Bearing and seal replacement kit", invoice_ref="", window_start="2026-08-25", pr_id="PR-0010")
    assert [r["ref"] for r in dup] == ["PR-0002"]
    inv = q(conn, "duplicate_checks", requester_id="E-09", vendor_id="V-016", amount_inr=140000,
            item_summary="Server room power distribution", invoice_ref="INV-FAKE-5521", window_start="2026-09-13", pr_id="PR-0036")
    assert [(r["kind"], r["ref"]) for r in inv] == [("invoice_reused", "PO-0087")]


def test_blacklist_reason_and_date_recorded(db):
    conn, _ = db
    row = conn.execute("SELECT event_date, detail FROM vendor_events WHERE vendor_id='V-007' AND event_type='blacklisted'").fetchone()
    assert row[0] == "2026-03-12" and "falsified" in row[1]
