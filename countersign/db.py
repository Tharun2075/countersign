"""Database access for Countersign.

Synthetic data, fictional, generated for a demo.

One entry point per job:
  connect(db_url)   sqlite3 (offline) or pg8000.dbapi (PostgreSQL / YugabyteDB YSQL)
  q(conn, name, **params) -> list[dict]   named query from db/queries.sql
  seed(conn)        load the synthetic data pack (wraps db/seed.py::load_all)

Dates come back as ISO strings on both drivers, so rule code compares like with like.
"""
import datetime as _dt
import os
import re
import sqlite3
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "db"))
import seed as _seed  # noqa: E402

_PARAM = re.compile(r"(?<![:\w]):(\w+)")

_QUERIES = None


def queries():
    global _QUERIES
    if _QUERIES is None:
        _QUERIES = _seed.load_queries()
    return _QUERIES


def is_sqlite(conn):
    return isinstance(conn, sqlite3.Connection)


def connect(db_url):
    """sqlite:///path, sqlite:///:memory: or postgresql://user:pw@host:port/db[?sslmode=require]."""
    if db_url.startswith("sqlite:"):
        path = re.sub(r"^sqlite:(///)?", "", db_url) or ":memory:"
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn
    if db_url.startswith(("postgresql://", "postgres://")):
        return _seed.pg8000_connect(db_url)
    raise ValueError(f"unsupported db_url scheme: {db_url.split(':', 1)[0]}")


def _iso(v):
    if isinstance(v, _dt.datetime):
        return v.date().isoformat()
    if isinstance(v, _dt.date):
        return v.isoformat()
    return v


def _rows(cur):
    cols = [d[0] for d in cur.description]
    return [{c: _iso(v) for c, v in zip(cols, row)} for row in cur.fetchall()]


def q(conn, name, **params):
    """Run a named query; returns a list of plain dicts with ISO date strings."""
    if is_sqlite(conn):
        rows = _seed.run_query(conn, name, params, style="qmark", queries=queries())
        return [{k: _iso(v) for k, v in r.items()} for r in rows]
    sql, names = queries()[name]
    missing = [n for n in names if n not in params]
    if missing:
        raise KeyError(f"query {name} needs params {missing}")
    # pg8000 dbapi default paramstyle is 'format': turn each :name into %s with values in order.
    order = []

    def _sub(m):
        order.append(m.group(1))
        return "%s"

    sql_pg = _PARAM.sub(_sub, sql)
    cur = conn.cursor()
    cur.execute(sql_pg, tuple(params[n] for n in order))
    return _rows(cur)


def seed(conn):
    """Create the schema and load the synthetic data pack."""
    _seed.apply_schema(conn)
    _seed.load_all(conn, "qmark" if is_sqlite(conn) else "format")


def set_decided(conn, pr_id, outcome):
    """Record the final outcome of a request (later 6.2/6.3/12.2 windows skip rejected requests)."""
    ph = "?" if is_sqlite(conn) else "%s"
    cur = conn.cursor()
    cur.execute(f"UPDATE purchase_requests SET decided_outcome = {ph} WHERE pr_id = {ph}", (outcome, pr_id))
    conn.commit()


def clear_decided(conn):
    """Forget recorded outcomes so a full batch replays history the same way every time."""
    cur = conn.cursor()
    cur.execute("UPDATE purchase_requests SET decided_outcome = NULL")
    conn.commit()
