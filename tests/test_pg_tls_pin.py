"""TLS pinning for the AMP Postgres path (db/seed.py _ssl_context, PinnedContext).

A local fake Postgres speaks SSLRequest -> TLS (self-signed cert made by openssl at test time) ->
cleartext password auth -> ReadyForQuery, and records every byte it gets after the handshake.
That proves the pin is checked before the startup message and the password leave the client.
"""
import hashlib
import os
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "db"))
import seed  # noqa: E402

pytest.importorskip("pg8000")
pytestmark = pytest.mark.skipif(not shutil.which("openssl"), reason="openssl CLI needed to make a test cert")

PW = "s3cret-test-pw"


@pytest.fixture(scope="module")
def cert(tmp_path_factory):
    d = tmp_path_factory.mktemp("tls")
    crt, key = d / "srv.crt", d / "srv.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt),
                    "-days", "1", "-subj", "/CN=localhost"], check=True, capture_output=True)
    der = ssl.PEM_cert_to_DER_cert(crt.read_text())
    return str(crt), str(key), hashlib.sha256(der).hexdigest()


class FakePg:
    """One-connection fake Postgres. got = bytes received after the TLS handshake."""

    def __init__(self, crt, key):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(crt, key)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.got = b""
        self.t = threading.Thread(target=self._serve, daemon=True)
        self.t.start()

    def _recv(self, s):
        try:
            d = s.recv(65536)
        except (ssl.SSLError, OSError):
            d = b""
        self.got += d
        return d

    def _serve(self):
        self.sock.settimeout(10)
        try:
            c, _ = self.sock.accept()
        except OSError:
            return
        with c:
            c.settimeout(10)
            c.recv(8)  # SSLRequest
            c.sendall(b"S")
            try:
                s = self.ctx.wrap_socket(c, server_side=True)
            except (ssl.SSLError, OSError):
                return
            if not self._recv(s):  # startup message
                return
            s.sendall(b"R" + struct.pack("!ii", 8, 3))  # AuthenticationCleartextPassword
            if not self._recv(s):  # password message
                return
            s.sendall(b"R" + struct.pack("!ii", 8, 0) + b"Z" + struct.pack("!i", 5) + b"I")
            self._recv(s)  # Terminate on close

    def done(self):
        self.t.join(5)
        self.sock.close()


def _dsn(port, mode="require"):
    return f"postgresql://tester:{PW}@localhost:{port}/postgres?sslmode={mode}"


@pytest.fixture
def env(monkeypatch, tmp_path):
    for k in ("GB_PG_PIN", "GB_PG_INSECURE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GB_PG_PIN_FILE", str(tmp_path / "pins"))
    return monkeypatch


def test_matching_pin_connects_and_sends_password(cert, env):
    crt, key, sha = cert
    srv = FakePg(crt, key)
    env.setenv("GB_PG_PIN", sha)
    seed.pg8000_connect(_dsn(srv.port)).close()
    srv.done()
    assert PW.encode() in srv.got


def test_pin_file_entry_is_used(cert, env):
    crt, key, sha = cert
    srv = FakePg(crt, key)
    seed.write_pin("localhost", srv.port, sha)
    assert oct(os.stat(seed.pin_file()).st_mode & 0o777) == "0o600"
    seed.pg8000_connect(_dsn(srv.port)).close()
    srv.done()
    assert PW.encode() in srv.got


def test_wrong_pin_refuses_before_any_auth_byte(cert, env):
    crt, key, _ = cert
    srv = FakePg(crt, key)
    env.setenv("GB_PG_PIN", "ab" * 32)
    with pytest.raises(Exception) as ei:
        seed.pg8000_connect(_dsn(srv.port))
    srv.done()
    chain = [ei.value] + [e for e in (ei.value.__cause__, ei.value.__context__) if e]
    assert any(isinstance(e, seed.PinError) for e in chain) or "pin-amp-cert" in str(ei.value)
    assert srv.got == b"", "client sent bytes (startup/password) to a server whose cert did not match the pin"


def test_no_pin_refuses_without_connecting(cert, env):
    crt, key, _ = cert
    srv = FakePg(crt, key)
    with pytest.raises(seed.PinError, match="pin-amp-cert"):
        seed.pg8000_connect(_dsn(srv.port))
    srv.sock.close()
    srv.done()
    assert srv.got == b""


def test_insecure_flag_only_when_set(cert, env, capsys):
    crt, key, _ = cert
    env.setenv("GB_PG_INSECURE", "yes")  # anything but "1" is not an opt-in
    with pytest.raises(seed.PinError):
        seed._ssl_context("db.example.com", "require")
    env.setenv("GB_PG_INSECURE", "1")
    srv = FakePg(crt, key)
    seed.pg8000_connect(_dsn(srv.port)).close()
    srv.done()
    assert PW.encode() in srv.got
    assert "NOT verified" in capsys.readouterr().err


def test_fetch_server_cert_sends_no_credentials(cert, env):
    crt, key, sha = cert
    srv = FakePg(crt, key)
    der = seed.fetch_server_cert("localhost", srv.port)
    srv.done()
    assert hashlib.sha256(der).hexdigest() == sha
    assert srv.got == b""


def test_require_never_cert_none_without_opt_in(env):
    env.setenv("GB_PG_PIN", "cd" * 32)
    ctx = seed._ssl_context("db.example.com", "require")
    assert isinstance(ctx, seed.PinnedContext) and ctx.pin == "cd" * 32
