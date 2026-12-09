#!/usr/bin/env python3
"""Load the synthetic Northwind (fictional) data into a database.

Synthetic data, fictional, generated for a demo.

Usage:
  python db/seed.py --sqlite out/ledger.db          # offline mode, stdlib only
  python db/seed.py --dsn postgresql://user:pw@host:5432/dbname   # PostgreSQL 15+ or YugabyteDB YSQL (pg8000, BSD licence)
  python db/seed.py --sqlite :memory:               # load into memory and print row counts

Library use:
  from seed import connect_sqlite, load_all, run_query
"""
import argparse
import csv
import hashlib
import hmac
import os
import re
import sqlite3
import ssl
import sys
from urllib.parse import parse_qs, unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.path.dirname(HERE), "data")
SCHEMA = os.path.join(HERE, "schema.sql")
QUERIES = os.path.join(HERE, "queries.sql")

# table -> (csv file, integer columns); column order comes from the csv header
TABLES = [
    ("cost_centres", "cost_centres.csv", {"opex_budget_inr", "opex_spent_inr", "capex_budget_inr", "capex_spent_inr"}),
    ("employees", "employees.csv", set()),
    ("vendors", "vendors.csv", set()),
    ("vendor_events", "vendor_events.csv", set()),
    ("purchase_orders", "purchase_orders.csv", {"amount_inr", "outstanding_inr"}),
    ("purchase_requests", "purchase_requests.csv", {"amount_inr", "quotes_attached"}),
    ("purchase_request_lines", "purchase_request_lines.csv", {"line_no", "amount_inr"}),
    ("employee_vendor_links", "employee_vendor_links.csv", set()),
]


def read_csv(path):
    """Read a data CSV; lines starting with '#' (the synthetic-data notice) are skipped."""
    with open(path, newline="", encoding="utf-8") as f:
        lines = [ln for ln in f if not ln.startswith("#")]
    return list(csv.DictReader(lines))


def split_sql(text):
    out, buf = [], []
    for ln in text.splitlines():
        if ln.strip().startswith("--"):
            continue
        buf.append(ln)
        if ln.rstrip().endswith(";"):
            out.append("\n".join(buf))
            buf = []
    return out


def _convert(row, int_cols):
    r = {}
    for k, v in row.items():
        if v == "":
            r[k] = None
        elif k in int_cols:
            r[k] = int(v)
        else:
            r[k] = v
    return r


def apply_schema(conn):
    cur = conn.cursor()
    with open(SCHEMA, encoding="utf-8") as f:
        for stmt in split_sql(f.read()):
            cur.execute(stmt)
    conn.commit()


def load_all(conn, style, data_dir=DATA_DIR):
    """style: 'qmark' (sqlite) or 'format' (pg8000 %s). Returns {table: row_count}."""
    ph = "?" if style == "qmark" else "%s"
    cur = conn.cursor()
    counts = {}
    for table, fname, int_cols in TABLES:
        rows = [_convert(r, int_cols) for r in read_csv(os.path.join(data_dir, fname))]
        cols = list(rows[0].keys())
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join([ph] * len(cols))})"
        cur.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
        counts[table] = len(rows)
    conn.commit()
    return counts


def connect_sqlite(path=":memory:"):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    apply_schema(conn)
    return conn


def pg8000_connect(dsn):
    """Open a pg8000.dbapi connection from postgresql://user:pw@host:port/db[?sslmode=require].

    TLS is settled (and, for sslmode=require, the server certificate pin checked) inside
    ctx.wrap_socket, which pg8000 calls before it sends the startup message, so no password
    byte leaves this process unless the server proved who it is.
    The pin check runs before the driver import, so a missing pin is reported (with its Fix)
    even on a machine without pg8000.
    """
    u = urlparse(dsn)
    qs = parse_qs(u.query)
    kw = {
        "user": unquote(u.username or ""),
        "password": unquote(u.password) if u.password else None,
        "host": u.hostname or "localhost",
        "port": u.port or 5432,
        "database": unquote(u.path.lstrip("/")) or None,
    }
    kw["ssl_context"] = _ssl_context(kw["host"], qs.get("sslmode", [""])[0], qs.get("sslrootcert", [None])[0],
                                     port=kw["port"])
    if kw["ssl_context"] is None:
        del kw["ssl_context"]  # pg8000 default for local hosts: try TLS, fall back to plain
    import pg8000.dbapi  # BSD-3-Clause, pure Python

    return pg8000.dbapi.connect(**kw)


_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
SSLMODES = ("", "disable", "allow", "prefer", "require", "verify-ca", "verify-full")
PIN_FILE = os.path.expanduser("~/.config/countersign/amp-cert.sha256")
PIN_FIX = "Fix: run `python3 -m countersign pin-amp-cert` and check the fingerprint"


class PinError(ssl.SSLCertVerificationError):
    """The server certificate is not the pinned one (or no pin exists). Raised before any auth byte."""


def _norm_pin(v):
    v = re.sub(r"[^0-9a-fA-F]", "", v or "").lower()
    if len(v) != 64:
        raise PinError(f"pin is not a SHA-256 hex digest. {PIN_FIX}")
    return v


def pin_file():
    return os.environ.get("GB_PG_PIN_FILE") or PIN_FILE


def load_pin(host, port):
    """SHA-256 pin for host:port: GB_PG_PIN (env) first, then the pin file ("host:port sha256" lines)."""
    if os.environ.get("GB_PG_PIN"):
        return _norm_pin(os.environ["GB_PG_PIN"])
    try:
        with open(pin_file(), encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2 and parts[0] == f"{host}:{port}":
                    return _norm_pin(parts[1])
    except FileNotFoundError:
        pass
    return None


class PinnedContext(ssl.SSLContext):
    """TLS context that accepts exactly one server certificate, named by the SHA-256 of its DER bytes.

    The handshake runs with chain verification off (the Meko AMP CA is private and unpublished),
    then wrap_socket compares the certificate hash to the pin and closes the socket on mismatch.
    pg8000 calls wrap_socket right after the SSLRequest and before the startup message, so the
    check happens before any user name or password is sent.
    """

    pin = ""

    def wrap_socket(self, sock, *args, **kwargs):
        kwargs["do_handshake_on_connect"] = True
        tls = super().wrap_socket(sock, *args, **kwargs)
        got = hashlib.sha256(tls.getpeercert(binary_form=True) or b"").hexdigest()
        if not hmac.compare_digest(got, self.pin):
            tls.close()
            raise PinError(f"server certificate sha256 {got} does not match the pin. {PIN_FIX}")
        return tls


def pinned_context(pin):
    ctx = PinnedContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # chain check replaced by the SHA-256 pin in wrap_socket
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.pin = _norm_pin(pin)
    return ctx


def fetch_server_cert(host, port, timeout=10):
    """DER certificate a Postgres server shows after SSLRequest. Sends no user name and no password."""
    import socket
    import struct

    with socket.create_connection((host, port), timeout) as raw:
        raw.sendall(struct.pack("!ii", 8, 80877103))
        if raw.recv(1) != b"S":
            raise ConnectionError(f"{host}:{port} refuses TLS")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # fingerprint fetch only: sends no user or password
        with ctx.wrap_socket(raw, server_hostname=host) as tls:
            return tls.getpeercert(binary_form=True)


def write_pin(host, port, sha):
    """Store host:port -> sha256 in the pin file (0600, outside the repo); other hosts are kept."""
    path = pin_file()
    os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
    keep = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            keep = [ln for ln in f if ln.split()[:1] != [f"{host}:{port}"]]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.writelines(keep + [f"{host}:{port} {sha}\n"])
    return path


def _ssl_context(host, sslmode, sslrootcert=None, port=5432):
    """TLS settings for pg8000, following libpq sslmode names.

    No sslmode (or allow/prefer) on a remote host means verified TLS against the system CAs, so a
    password never crosses the network in plain text by default. 'disable' turns TLS off (False) only for
    localhost; on a remote host it refuses unless GB_PG_INSECURE=1.
    sslrootcert -> chain verified against that CA file (plus host name for verify-full).
    'require' without sslrootcert never means "trust anything": it needs a pinned server
    certificate SHA-256 (GB_PG_PIN or the pin file, written by `python3 -m countersign pin-amp-cert`)
    and refuses without one. Unverified TLS only with GB_PG_INSECURE=1, with a loud warning.
    """
    if sslmode not in SSLMODES:
        raise ValueError(f"unknown sslmode {sslmode!r}; use one of {', '.join(m for m in SSLMODES if m)}")
    if sslmode == "disable":
        if host in _LOCAL_HOSTS:
            return False
        if os.environ.get("GB_PG_INSECURE") != "1":
            raise PinError(f"sslmode=disable would send the password to {host}:{port} in plain text. "
                           "Fix: use sslmode=require and run `python3 -m countersign pin-amp-cert` (check the fingerprint)")
        print(f"WARNING: GB_PG_INSECURE=1: plain-text connection to {host}:{port}; anyone on the path can read "
              "the password. Unset it and pin the certificate.", file=sys.stderr)
        return False  # explicit opt-in only (GB_PG_INSECURE=1)
    if sslmode in ("", "allow", "prefer") and host in _LOCAL_HOSTS:
        return None
    if sslmode == "require" and not sslrootcert:
        if os.environ.get("GB_PG_INSECURE") == "1":
            print(f"WARNING: GB_PG_INSECURE=1: TLS to {host}:{port} is NOT verified; a man-in-the-middle can read "
                  "the password. Unset it and pin the certificate.", file=sys.stderr)
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE  # explicit opt-in only (GB_PG_INSECURE=1)
            return ctx
        pin = load_pin(host, port)
        if not pin:
            raise PinError(f"no certificate pin for {host}:{port} (GB_PG_PIN or {pin_file()}). {PIN_FIX}")
        return pinned_context(pin)
    ctx = ssl.create_default_context(cafile=sslrootcert)
    if sslmode in ("require", "verify-ca"):
        ctx.check_hostname = False
    return ctx


DRIVER_FIX = "Fix: use pg8000 (pinned); it is the only PostgreSQL driver, because only it checks the certificate pin before the password is sent"


def connect_pg(dsn, driver="pg8000"):
    """pg8000 (BSD) is the only driver: it checks the certificate pin before startup. Any other driver raises."""
    if driver != "pg8000":
        raise ValueError(f"unknown driver {driver!r}. {DRIVER_FIX}")
    conn = pg8000_connect(dsn)
    apply_schema(conn)
    return conn


def load_queries(path=QUERIES):
    """Return {name: (sql, [param names])} parsed from queries.sql."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    blocks = re.split(r"^-- name:\s*(\w+)\s*$", text, flags=re.M)
    out = {}
    for i in range(1, len(blocks), 2):
        sql = "\n".join(ln for ln in blocks[i + 1].splitlines() if not ln.strip().startswith("--")).strip()
        params = sorted(set(re.findall(r"(?<![:\w]):(\w+)", sql)))
        out[blocks[i]] = (sql, params)
    return out


def run_query(conn, name, params, style="qmark", queries=None):
    """Run a named query. style 'qmark' = sqlite3 (:name), 'format' = pg8000 (%(name)s)."""
    queries = queries or load_queries()
    sql, names = queries[name]
    missing = [n for n in names if n not in params]
    if missing:
        raise KeyError(f"query {name} needs params {missing}")
    if style == "format":
        sql = re.sub(r"(?<![:\w]):(\w+)", r"%(\1)s", sql)
    cur = conn.cursor()
    cur.execute(sql, {n: params[n] for n in names})
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sqlite", help="SQLite file path (or :memory:) for offline mode")
    g.add_argument("--dsn", help="PostgreSQL / YugabyteDB YSQL connection string")
    ap.add_argument("--data-dir", default=DATA_DIR)
    a = ap.parse_args(argv)
    if a.sqlite:
        if a.sqlite != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(a.sqlite)), exist_ok=True)
        conn, style = connect_sqlite(a.sqlite), "qmark"
    else:
        conn, style = connect_pg(a.dsn), "format"
    counts = load_all(conn, style, a.data_dir)
    for t, n in counts.items():
        print(f"{t}: {n}")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
