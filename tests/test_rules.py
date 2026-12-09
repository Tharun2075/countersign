"""Tests for the rule engine (WP2). Synthetic data, fictional, generated for a demo.

Run: MEKO_MODE=fake python -m pytest tests/test_rules.py -q
No network: every test runs on an in-memory SQLite copy of the data pack; pg8000 is mocked.
"""
import json
import os
import re
import socket
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from countersign import db  # noqa: E402
from countersign.rules import facts as facts_mod  # noqa: E402
from countersign.rules.clauses import AGENT_OF, CHECKS, POLICY_LINE, Finding  # noqa: E402
from countersign.rules.precedence import decide  # noqa: E402


def jload(name):
    with open(os.path.join(ROOT, "data", name), encoding="utf-8") as f:
        return json.load(f)


EXP = {r["pr_id"]: r for r in jload("expected.json")["requests"]}
OV = jload("human_overrides.json")
LEARNINGS = OV["learnings"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def _blocked(*a, **k):
        raise AssertionError("network call made in a rule test")
    monkeypatch.setattr(socket.socket, "connect", _blocked)


def run_batch(learnings):
    """Decide every request in order; the committee overrides set each final outcome, as in the demo."""
    conn = db.connect("sqlite:///:memory:")
    db.seed(conn)
    final = {o["pr_id"]: ("reject" if "reject" in o["decision"] else "approve") for o in OV["overrides"]}
    out = {}
    for pr_id in sorted(EXP):
        f = facts_mod.build(conn, pr_id, learnings)
        findings = [check(f) for check in CHECKS.values()]
        out[pr_id] = (decide(findings), findings)
        db.set_decided(conn, pr_id, final.get(pr_id, out[pr_id][0][0]))
    conn.close()
    return out


@pytest.fixture(scope="module")
def batch():
    return run_batch(LEARNINGS)


def test_t3_outcomes_and_clauses_match_gold(batch):
    bad = []
    for pr_id, e in EXP.items():
        (outcome, to, clauses), _ = batch[pr_id]
        want_to = "procurement_committee" if e["expected_outcome"] == "escalate" else None
        if outcome != e["expected_outcome"] or set(clauses) != set(e["deciding_clauses"]) or to != want_to:
            bad.append((pr_id, outcome, clauses, e["expected_outcome"], e["deciding_clauses"]))
    assert not bad, bad
    assert len(batch) == 40


def test_t7_without_learning():
    out = run_batch([])
    for pr_id, e in EXP.items():
        want = e.get("expected_without_learning") or e["expected_outcome"]
        assert out[pr_id][0][0] == want, pr_id
    assert out["PR-0019"][0][0] == "approve"
    for p in ("PR-0029", "PR-0034", "PR-0038"):
        assert out[p][0][0] == "escalate"


def test_revocation_of_l02():
    out = run_batch([lr for lr in LEARNINGS if lr["learning_id"] != "L-02"])
    changed = [p for p, e in EXP.items() if e.get("expected_after_revocation") in ("approve", "reject", "escalate")]
    assert set(changed) >= {"PR-0029", "PR-0034", "PR-0038"}
    for p in changed:
        (outcome, _, clauses), _ = out[p]
        assert outcome == EXP[p]["expected_after_revocation"], p
        if p in ("PR-0029", "PR-0034", "PR-0038"):
            assert "7.5" in clauses


def test_learning_cited_on_finding(batch):
    for p in ("PR-0029", "PR-0034", "PR-0038"):
        f75 = next(f for f in batch[p][1] if f.clause == "7.5")
        assert f75.result == "pass" and f75.learning == "L-02"
    f63 = next(f for f in batch["PR-0019"][1] if f.clause == "6.3")
    assert f63.result == "flag" and f63.learning == "L-01"


def test_findings_shape(batch):
    for (_, _, _), findings in batch.values():
        for f in findings:
            assert isinstance(f, Finding)
            assert f.result in ("pass", "fail", "flag", "n/a")
            assert f.agent == AGENT_OF[f.clause]
            assert f.text_ref == f"policy.md#L{POLICY_LINE[f.clause]}"
            assert f.evidence and all(isinstance(x, str) for x in f.evidence)
            assert "attempt" + "ed" not in " ".join(f.evidence).lower()
    assert set(CHECKS) == set(AGENT_OF)
    assert all(fn.__name__ == "check_" + c.replace(".", "_") for c, fn in CHECKS.items())


def test_text_ref_lines_point_at_clauses():
    with open(os.path.join(ROOT, "data", "policy", "procurement-policy.md"), encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    for c, n in POLICY_LINE.items():
        assert c in lines[n - 1], (c, n, lines[n - 1][:60])


def test_decide_precedence():
    mk = lambda c, r: Finding(c, r, ["x"], AGENT_OF[c], "policy.md#L1")  # noqa: E731
    assert decide([mk("3.5", "fail"), mk("4.3", "flag")]) == ("escalate", "procurement_committee", ["3.5", "4.3"])
    assert decide([mk("5.2", "fail"), mk("4.2", "pass")]) == ("reject", None, ["5.2"])
    assert decide([mk("4.1", "pass"), mk("3.5", "pass")]) == ("approve", None, ["4.1"])


def test_in_force_dates():
    l02 = facts_mod.as_rule(LEARNINGS[1])
    from datetime import date
    assert facts_mod.in_force(l02, "PR-0029", date(2026, 9, 25))
    assert not facts_mod.in_force(l02, "PR-0029", date(2026, 10, 6))
    assert not facts_mod.in_force(l02, "PR-0020", date(2026, 9, 25))  # older than its source request


# ---- pg8000 path (mocked, no server) --------------------------------------

class _Cur:
    def __init__(self, log):
        self.log, self.description = log, [("pr_id",), ("submitted_at",)]

    def execute(self, sql, params=()):
        self.log.append((sql, params))

    def fetchall(self):
        from datetime import date
        return [("PR-0001", date(2026, 9, 1))]


class _Conn:
    def __init__(self, **kw):
        self.kw, self.log = kw, []

    def cursor(self):
        return _Cur(self.log)

    def commit(self):
        pass


@pytest.fixture
def fake_pg8000(monkeypatch):
    mod = types.ModuleType("pg8000")
    dbapi = types.ModuleType("pg8000.dbapi")
    dbapi.connect = lambda **kw: _Conn(**kw)
    mod.dbapi = dbapi
    monkeypatch.setitem(sys.modules, "pg8000", mod)
    monkeypatch.setitem(sys.modules, "pg8000.dbapi", dbapi)
    return dbapi


def test_pg8000_connect_kwargs(fake_pg8000, monkeypatch):
    monkeypatch.setenv("GB_PG_PIN", "ab" * 32)
    conn = db.connect("postgresql://u:p%40ss@db.example:5433/gb?sslmode=require")
    assert conn.kw["user"] == "u" and conn.kw["password"] == "p@ss"
    assert conn.kw["host"] == "db.example" and conn.kw["port"] == 5433 and conn.kw["database"] == "gb"
    assert conn.kw.get("ssl_context").pin == "ab" * 32


def test_pg8000_q_uses_format_params(fake_pg8000):
    conn = db.connect("postgresql://u:p@localhost/gb")
    rows = db.q(conn, "purchase_request", pr_id="PR-0001")
    sql, params = conn.log[-1]
    assert "%s" in sql and ":pr_id" not in sql and params == ("PR-0001",)
    assert rows == [{"pr_id": "PR-0001", "submitted_at": "2026-09-01"}]
    db.q(conn, "split_same_requester_vendor", requester_id="E-1", vendor_id="V-1",
         window_start="2026-08-01", as_of="2026-09-01", pr_id="PR-0001")
    sql, params = conn.log[-1]
    assert sql.count("%s") == len(params) >= 5 and not re.search(r"(?<![:\w]):[a-z_]+", sql)


def test_seed_dsn_uses_pg8000(fake_pg8000, monkeypatch):
    sys.path.insert(0, os.path.join(ROOT, "db"))
    import seed
    seen = {}
    monkeypatch.setattr(seed, "connect_pg", lambda dsn, driver="pg8000": seen.update(dsn=dsn, driver=driver) or _Stop())
    with pytest.raises(_StopSeed):
        seed.main(["--dsn", "postgresql://u:p@localhost/gb"])
    assert seen == {"dsn": "postgresql://u:p@localhost/gb", "driver": "pg8000"}


class _StopSeed(Exception):
    pass


class _Stop:
    def cursor(self):
        raise _StopSeed()

    def __getattr__(self, name):
        raise _StopSeed()


def test_pg8000_sslmode_defaults(monkeypatch, tmp_path):
    import ssl
    import seed
    for k in ("GB_PG_PIN", "GB_PG_INSECURE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GB_PG_PIN_FILE", str(tmp_path / "none"))
    assert seed._ssl_context("localhost", "") is None
    assert seed._ssl_context("localhost", "disable") is False
    # plain text to a remote host would send the password unprotected: refused unless GB_PG_INSECURE=1
    with pytest.raises(seed.PinError, match="plain text"):
        seed._ssl_context("db.example.com", "disable")
    monkeypatch.setenv("GB_PG_INSECURE", "1")
    assert seed._ssl_context("db.example.com", "disable") is False
    monkeypatch.delenv("GB_PG_INSECURE")
    for mode in ("", "prefer", "verify-full"):
        ctx = seed._ssl_context("db.example.com", mode)
        assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    # 'require' without a CA file needs a pinned cert (Meko AMP uses an unpublished private CA); never CERT_NONE
    with pytest.raises(seed.PinError, match="pin-amp-cert"):
        seed._ssl_context("db.example.com", "require")
    assert not seed._ssl_context("db.example.com", "verify-ca").check_hostname
    with pytest.raises(ValueError):
        seed._ssl_context("db.example.com", "bogus")
