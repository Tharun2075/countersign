"""pg8000 is the only PostgreSQL driver: anything else raises before a connection is opened."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "db"))
import seed  # noqa: E402


@pytest.mark.parametrize("driver", ["psycopg", "psycopg2", "", "PG8000"])
def test_other_driver_refused(driver, monkeypatch):
    monkeypatch.setattr(seed, "pg8000_connect", lambda dsn: pytest.fail("pg8000_connect reached"))
    with pytest.raises(ValueError) as e:
        seed.connect_pg("postgresql://admin:pw@amp.example.com:20017/postgres?sslmode=require", driver=driver)
    assert "Fix: use pg8000 (pinned)" in str(e.value)


def test_cli_has_no_driver_choice():
    with pytest.raises(SystemExit):
        seed.main(["--dsn", "postgresql://a:pw@amp.example.com/p", "--driver", "psycopg"])


def test_seed_has_no_psycopg():
    with open(seed.__file__, encoding="utf-8") as f:
        assert "psycopg" not in f.read().lower()


def test_pg8000_is_the_path(monkeypatch):
    seen = []
    monkeypatch.setattr(seed, "pg8000_connect", lambda dsn: seen.append(dsn) or (_ for _ in ()).throw(RuntimeError("stop")))
    with pytest.raises(RuntimeError):
        seed.connect_pg("postgresql://a:pw@amp.example.com/p")
    assert seen == ["postgresql://a:pw@amp.example.com/p"]


def test_amp_health_without_pin_refuses_before_connect(monkeypatch, tmp_path, capsys):
    """amp-health goes through pg8000 + pin: no pin -> exit 1 with the pin Fix line, no socket opened."""
    from countersign import __main__ as cli

    monkeypatch.setenv("AMP_PW", "pw")
    monkeypatch.delenv("GB_PG_PIN", raising=False)
    monkeypatch.delenv("GB_PG_INSECURE", raising=False)
    monkeypatch.setattr(seed, "pin_file", lambda: str(tmp_path / "none"))
    from countersign.db import _seed
    monkeypatch.setattr(_seed, "pin_file", lambda: str(tmp_path / "none"))
    assert cli.main(["amp-health", "--address", "amp.invalid:20017"]) == 1
    assert "pin-amp-cert" in capsys.readouterr().err
