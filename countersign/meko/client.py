"""The one door to Meko: guard -> quota -> rate -> transport, then error check."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

from countersign.config import Config
from countersign.meko import guard, quota
from countersign import recorded


class MekoError(Exception):
    def __init__(self, tool: str, msg: str) -> None:
        self.tool = tool
        self.msg = msg
        super().__init__(f"{tool}: {msg}")


class _Bucket:
    """Token bucket: `rate` calls per minute, at most `burst` at once."""

    def __init__(self, rate_per_min: int = 50, burst: int = 8) -> None:
        self.rate = rate_per_min / 60.0
        self.burst = burst
        self.tokens = float(burst)
        self.t = time.monotonic()

    async def take(self) -> None:
        while True:
            now = time.monotonic()
            self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate)
            self.t = now
            if self.tokens >= 1:
                self.tokens -= 1
                return
            await asyncio.sleep((1 - self.tokens) / self.rate)


def _manifest(tool: str, args: dict) -> None:
    """GB_CALL_MANIFEST=<file>: append every guarded call (tool, args_key, args, body size) so the record
    preflight (tools/preflight_record.py, tools/check_live_payloads.py) can count and check payloads at zero quota."""
    path = os.environ.get("GB_CALL_MANIFEST")
    if not path:
        return
    from countersign.meko.transport import args_key

    body = json.dumps(args, sort_keys=True, default=str)
    with open(path, "a") as f:
        f.write(json.dumps({"tool": tool, "args_key": args_key(tool, args), "bytes": len(body.encode()),
                            "args": args}, sort_keys=True, default=str) + "\n")


# policy's own memory_search, recorded on its own by tools/record_policy_search.py and served by key in replay
POLICY_SEARCH_FIXTURE = "policy-search.jsonl"


def _transport(cfg: Config):
    from countersign.meko import transport as tr
    fixture = cfg.fixtures / f"{cfg.scenario}.jsonl"
    if cfg.mode == "fake":
        return tr.FakeTransport(path=Path(cfg.out) / "fake-meko.json")
    if cfg.mode == "replay":
        side = cfg.fixtures / POLICY_SEARCH_FIXTURE
        main = tr.ReplayTransport(fixture)
        return tr.SideReplay(main, side) if cfg.scenario == "demo" and side.exists() else main
    if cfg.mode in ("live", "record"):
        key = os.environ.get("MEKO_API_KEY", "")  # read only on the live paths
        live = tr.LiveTransport(key)
        return tr.RecordTransport(live, fixture) if cfg.mode == "record" else live
    raise ValueError(f"MEKO_MODE={cfg.mode!r}. Fix: use fake|replay|record|live")


def _is_learning_upload(tool: str, args: dict) -> bool:
    # Approved learnings are copied into the KB as small docs (#548 workaround,
    # PITFALLS-meko.md). That is the one knowledgebase_upload_document call the
    # product makes outside setup, so it does not need GB_ALLOW_ADMIN.
    return tool == "knowledgebase_upload_document" and str(args.get("filename", "")).startswith("learning-")


def _load_ids(path: Path | None) -> set[str]:
    if path is None or not path.exists():
        return set()
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, TypeError):
        return set()


CONV_DP_TOOLS = {"conversation_get", "conversation_add_message", "conversation_update", "conversation_delete"}


class Meko:
    def __init__(self, cfg: Config, *, transport=None) -> None:
        self.cfg = cfg
        self.admin = os.environ.get("GB_ALLOW_ADMIN") == "1"
        self.sweep_ids: set[str] = set()  # filled by the learnings sweep (WP4)
        self._ids_file = Path(cfg.out) / "meko-memory-ids.json" if getattr(cfg, "out", None) else None
        self.recorded_ids: set[str] = _load_ids(self._ids_file)  # memory_add results; update/promote only these
        if transport is None:
            quota.require_ledger(cfg)  # live/record never start on a missing or empty shared ledger
        self.transport = transport if transport is not None else _transport(cfg)
        self.bucket = _Bucket() if cfg.mode in ("live", "record") else None
        self._conv: str | None = None
        self.last_from_prefix = False  # the last call came from a resumed record prefix
        self._conv_bind: dict[str, dict] = {}  # conversation id -> {datapack_id, agent_id} it was created with

    async def call(self, tool: str, args: dict | None = None) -> dict:
        args = dict(args or {})
        if "metadata" in args and not isinstance(args["metadata"], str):
            args["metadata"] = json.dumps(args["metadata"], sort_keys=True)
        if tool in CONV_DP_TOOLS and args.get("conversation_id") in self._conv_bind:
            # live Meko finds a conversation only under the datapack it was created in (omitted = default datapack ->
            # not_found) and only for the agent that created it (omitted = meko_agent -> agent_id_mismatch)
            for k, v in self._conv_bind[args["conversation_id"]].items():
                args.setdefault(k, v)
        guard.check(tool, args, admin=self.admin or _is_learning_upload(tool, args), sweep_ids=self.sweep_ids,
                    recorded_ids=self.recorded_ids)
        guard.check_firewall_shape(tool, args)
        _manifest(tool, args)
        hit = getattr(self.transport, "prefix_hit", None)
        self.last_from_prefix = bool(hit and hit(tool, args))
        if not self.last_from_prefix:  # a resumed record run re-serves its own recorded prefix for free
            quota.charge(self.cfg, tool)
            if self.bucket is not None:
                await self.bucket.take()
        res = await self.transport.send(tool, args)
        if not isinstance(res, dict):
            res = {"items": res}
        if "error" in res or res.get("_isError") or res.get("isError") or res.get("is_error"):
            msg = str(res.get("error") or "isError")
            if res.get("detail"):
                msg += f": {res['detail']}"
            raise MekoError(tool, msg)
        if tool == "memory_add":
            self._record(res)
        if tool == "conversation_create":
            cid = res.get("id") or res.get("conversation_id")
            if cid:
                self.bind_conversation(cid, args.get("datapack_id"), args.get("agent_id"))
        return res

    def bind_conversation(self, conversation_id: str, datapack_id: str | None, agent_id: str | None = None) -> None:
        """Later calls on this conversation carry the datapack and agent it was created with (also after resume)."""
        self._conv_bind[conversation_id] = {k: v for k, v in
                                            (("datapack_id", datapack_id), ("agent_id", agent_id)) if v}

    def _record(self, res: dict) -> None:
        new = {r.get("id") for r in (res.get("results") or []) if isinstance(r, dict)} | {res.get("id")}
        new.discard(None)
        if not new - self.recorded_ids:
            return
        self.recorded_ids |= new
        if self._ids_file is not None:
            self._ids_file.parent.mkdir(parents=True, exist_ok=True)
            self._ids_file.write_text(json.dumps(sorted(self.recorded_ids)) + "\n", encoding="utf-8")

    async def session_conversation(self, title: str = recorded.SESSION_TITLE) -> str:
        """One bootstrap conversation per process for tools that need a conversation_id."""
        if self._conv is None:
            self._conv = (await self.call("conversation_create", {"title": title}))["id"]
        return self._conv

    async def close(self) -> None:
        close = getattr(self.transport, "close", None)
        if close is not None:
            r = close()
            if asyncio.iscoroutine(r):
                await r


_ONE: Meko | None = None


def meko(cfg: Config) -> Meko:
    """One Meko per process (one MCP session per run, PITFALLS-meko.md)."""
    global _ONE
    if _ONE is None or _ONE.cfg != cfg:
        _ONE = Meko(cfg)
    return _ONE
