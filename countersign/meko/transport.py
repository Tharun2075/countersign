"""Meko transports. Every transport exposes `async send(tool, args) -> dict`.

fake    in-memory stand-in (countersign.meko.fake), no network
replay  serves fixtures/meko/<scenario>.jsonl in order, matched by (tool, args_key)
record  wraps live and appends one fixture line per call (never the key)
live    MCP over streamable HTTP (mcp SDK imported lazily)
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from countersign.meko.fake import FakeTransport  # noqa: F401  (re-export, SHARED-NAMES lists it here)

MCP_URL = "https://mcp.mekodata.ai/mcp"
USER_AGENT = "meko-mcp-installer/1.0"
VOLATILE = {"timestamp", "created_at", "ts", "request_id", "idempotency_key"}
SECRET_KEYS = {"authorization", "api_key", "apikey", "meko_api_key", "bearer", "token"}


class ReplayMiss(Exception):
    pass


# One cursor / one truncation per fixture file per process: a bench run builds a fresh Meko per arm and
# seed, and all of them must share one recorded stream in call order.
_CURSOR: dict[str, int] = {}
_TRUNCATED: set[str] = set()
# GB_RECORD_RESUME=1: a record run that died part-way is continued, not redone. The lines already recorded
# are served again in order (no quota, no network) while the calls match; from the first new or different
# call on, the stale tail is dropped and recording goes live. Replay later sees one unbroken stream.
_PREFIX: dict[str, dict] = {}


def reset_streams() -> None:
    _CURSOR.clear()
    _TRUNCATED.clear()
    _PREFIX.clear()


def _mask(obj):
    if isinstance(obj, dict):
        return {k: ("<volatile>" if k in VOLATILE else _mask(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_mask(v) for v in obj]
    return obj


def _canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def args_key(tool: str, args: dict) -> str:
    return hashlib.sha256(_canon({"tool": tool, "args": _mask(args or {})})).hexdigest()


# presigned S3 forms and URLs carry a live AWS access key id and signature: masked at write time (WP9),
# replay matches on args_key only and never POSTs, so the masked values are never needed again
PRESIGNED_FIELDS = {"policy", "x-amz-credential", "x-amz-signature", "x-amz-security-token", "x-amz-date"}
_AMZ_QS = re.compile(r"([?&](?:X-Amz-[A-Za-z-]+|AWSAccessKeyId|Signature|Policy)=)[^&#\s\"]*", re.I)


# Meko responses carry the account owner's address (user_email_id) and local file paths: masked at write time too.
# Fictional data domains (example.*, *.invalid) and noreply@thatched.ai stay: they are the demo data itself.
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_EMAIL_OK = re.compile(r"(?:@|\.)example(?:\.[A-Za-z]+)*$|\.invalid$|^noreply@thatched\.ai$", re.I)
_HOME = re.compile(r"/(?:Users|home)/[^\s\"'<>]+")


def _scrub(obj):
    if isinstance(obj, dict):
        return {k: ("<redacted>" if k.lower() in SECRET_KEYS else
                    "<masked>" if k.lower() in PRESIGNED_FIELDS and isinstance(v, str) else
                    "<masked-email>" if k.lower() == "user_email_id" and isinstance(v, str) else _scrub(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v) for v in obj]
    if isinstance(obj, str):
        if "?" in obj:
            obj = _AMZ_QS.sub(r"\1<masked>", obj)
        if "@" in obj:
            obj = _EMAIL.sub(lambda m: m.group(0) if _EMAIL_OK.search(m.group(0)) else "<masked-email>", obj)
        if _HOME.search(obj):
            obj = _HOME.sub("<path>", obj)
    return obj


class ReplayTransport:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        if not self.path.exists():
            raise ReplayMiss(f"no fixture file {self.path}. Fix: run `make record SCENARIO={self.path.stem}` "
                             f"(spends quota) or use MEKO_MODE=fake")
        self.lines = [json.loads(l) for l in self.path.read_text().splitlines() if l.strip()]
        self._k = str(self.path.resolve())

    @property
    def pos(self) -> int:
        return _CURSOR.get(self._k, 0)

    @pos.setter
    def pos(self, v: int) -> None:
        _CURSOR[self._k] = v

    async def send(self, tool: str, args: dict) -> dict:
        key = args_key(tool, args)
        if self.pos >= len(self.lines):
            self._miss(tool, key, "fixture exhausted")
        line = self.lines[self.pos]
        if line.get("tool") != tool or line.get("args_key") != key:
            self._miss(tool, key, f"expected seq {line.get('seq')} {line.get('tool')} {str(line.get('args_key'))[:12]}")
        self.pos += 1
        return copy.deepcopy(line["result"])

    def _miss(self, tool: str, key: str, why: str):
        raise ReplayMiss(f"{tool} {key[:12]} at position {self.pos}: {why}. "
                         f"Fix: run `make record SCENARIO={self.path.stem}` (spends quota) or use MEKO_MODE=fake")


def _append_line(path: Path, tool: str, args: dict, result: dict) -> int:
    """Append one scrubbed fixture line (the record path's only writer); returns its seq."""
    seq = sum(1 for l in path.read_text().splitlines() if l.strip()) if path.exists() else 0
    line = {"seq": seq, "tool": tool, "args": _scrub(args), "args_key": args_key(tool, args),
            "result": _scrub(result), "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with path.open("a") as f:
        f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
    return seq


def _keyed(path: Path) -> dict[tuple[str, str], dict]:
    lines = [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []
    return {(l.get("tool"), l.get("args_key")): l for l in lines}


class SideReplay:
    """Replay with a keyed side file: calls of `tools` whose (tool, args_key) is in `side` are served from it by
    key, in any order; every other call goes to the ordered main stream. Keeps demo.jsonl untouched when a new
    call (policy's own memory_search, fixtures/meko/policy-search.jsonl) is recorded on its own."""

    def __init__(self, main, side: Path, tools=("memory_search",)) -> None:
        self.main, self.side, self.tools = main, Path(side), set(tools)
        self.index = _keyed(self.side)

    async def send(self, tool: str, args: dict) -> dict:
        line = self.index.get((tool, args_key(tool, args))) if tool in self.tools else None
        if line is not None:
            return copy.deepcopy(line["result"])
        return await self.main.send(tool, args)


class KeyedRecord:
    """Record path for a keyed side file: a (tool, args_key) already in the file is served from it (no quota,
    no network); a new one goes live through `charge` and `live`, and one scrubbed line is appended."""

    def __init__(self, live, path: Path, charge=None) -> None:
        self.live, self.path, self.charge = live, Path(path), charge
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.index = _keyed(self.path)
        self.live_calls = 0

    async def send(self, tool: str, args: dict) -> dict:
        key = (tool, args_key(tool, args))
        if key in self.index:
            return copy.deepcopy(self.index[key]["result"])
        if self.charge is not None:
            self.charge(tool)
        result = await self.live.send(tool, args)
        self.live_calls += 1
        if isinstance(result, dict) and result.get("_isError"):  # never record an error as a fixture
            raise RuntimeError(f"{tool}: live call failed: {str(result.get('text'))[:200]}")
        _append_line(self.path, tool, args, result)
        self.index = _keyed(self.path)
        return result

    async def close(self) -> None:
        if hasattr(self.live, "close"):
            await self.live.close()


class RecordTransport:
    def __init__(self, live, path: Path) -> None:
        self.live = live
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        k = self._k = str(self.path.resolve())
        if k not in _TRUNCATED:
            if os.environ.get("GB_RECORD_RESUME") == "1" and self.path.exists():
                raw = [l for l in self.path.read_text().splitlines() if l.strip()]
                _PREFIX[k] = {"raw": raw, "lines": [json.loads(l) for l in raw], "pos": 0}
            else:
                self.path.write_text("")
            _TRUNCATED.add(k)

    def prefix_hit(self, tool: str, args: dict) -> bool:
        """True when the next call is served from the recorded prefix (the caller then skips quota and rate)."""
        p = _PREFIX.get(self._k)
        if not p:
            return False
        if p["pos"] < len(p["lines"]):
            ln = p["lines"][p["pos"]]
            if ln.get("tool") == tool and ln.get("args_key") == args_key(tool, args):
                return True
        self.path.write_text("".join(l + "\n" for l in p["raw"][:p["pos"]]))  # diverged or used up: drop the tail
        del _PREFIX[self._k]
        return False

    async def send(self, tool: str, args: dict) -> dict:
        p = _PREFIX.get(self._k)
        if p and self.prefix_hit(tool, args):
            p["pos"] += 1
            return copy.deepcopy(p["lines"][p["pos"] - 1]["result"])
        result = await self.live.send(tool, args)
        self.seq = _append_line(self.path, tool, args, result) + 1
        return result

    async def close(self) -> None:
        if hasattr(self.live, "close"):
            await self.live.close()


def _redact_text(text: str, key: str) -> str:
    return text.replace(key, "<redacted>") if key else text


class LiveSendError(Exception):
    """A live MCP call failed at the protocol/HTTP level; the message holds code, message, data and HTTP status/body."""

    def __init__(self, tool: str, detail: str) -> None:
        super().__init__(f"{tool}: {detail}")
        self.tool, self.detail = tool, detail


class LiveTransport:
    """One MCP session per process (rate limit 60/min per key)."""

    def __init__(self, key: str, url: str = MCP_URL) -> None:
        if not key:
            raise ValueError("MEKO_API_KEY is empty. Fix: export MEKO_API_KEY for live/record only")
        self._key, self.url = key, url
        self._stack = None
        self._session = None
        self.last_http_error: dict | None = None

    async def _on_response(self, response) -> None:
        # The mcp SDK turns a non-JSON-RPC HTTP error (a firewall page, a 5xx) into a bare "Server returned an
        # error response" and drops the status and body; keep them so the error says what the server said.
        if response.status_code >= 400:
            body = (await response.aread())[:400].decode("utf-8", "replace")
            self.last_http_error = {"status": response.status_code, "server": response.headers.get("server", ""),
                                    "content_type": response.headers.get("content-type", ""),
                                    "body": _redact_text(body, self._key)}

    async def _open(self):
        from contextlib import AsyncExitStack

        from mcp import ClientSession
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        self._stack = AsyncExitStack()
        http = await self._stack.enter_async_context(create_mcp_http_client(
            headers={"Authorization": f"Bearer {self._key}", "User-Agent": USER_AGENT}))
        http.event_hooks.setdefault("response", []).append(self._on_response)
        streams = await self._stack.enter_async_context(streamable_http_client(self.url, http_client=http))
        self._session = await self._stack.enter_async_context(ClientSession(streams[0], streams[1]))
        await self._session.initialize()

    async def send(self, tool: str, args: dict) -> dict:
        if self._session is None:
            await self._open()
        self.last_http_error = None
        try:
            res = await self._session.call_tool(tool, args)
        except Exception as e:
            err = getattr(e, "error", None)
            detail = {"code": getattr(err, "code", None), "message": getattr(err, "message", None) or str(e),
                      "data": getattr(err, "data", None), "http": self.last_http_error,
                      "request_bytes": len(json.dumps(args))}
            raise LiveSendError(tool, _redact_text(json.dumps(detail, default=str), self._key)) from e
        text = "".join(getattr(c, "text", "") for c in (res.content or []))
        try:
            out = json.loads(text) if text else {}
        except json.JSONDecodeError:
            out = {"text": text}
        if not isinstance(out, dict):
            out = {"items": out}
        if getattr(res, "is_error", None) or getattr(res, "isError", None):
            out = {**out, "_isError": True}
            out.setdefault("error", text[:300] or "isError")
        return out

    async def close(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
            self._stack = self._session = None
