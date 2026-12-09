"""Read-after-write lag on conversation_get (PITFALLS-meko.md: 4 of 6, then 6 of 6 a minute later)."""
from __future__ import annotations

import asyncio


class LagTimeout(Exception):
    pass


async def wait_messages(m, conversation_id: str, n: int, tries: int = 8, sleep_s: float = 10) -> list[dict]:
    got: list[dict] = []
    for i in range(tries):
        res = await m.call("conversation_get", {"conversation_id": conversation_id, "include_messages": True})
        got = res.get("messages") or []
        if len(got) >= n:
            return got
        if i < tries - 1:
            await asyncio.sleep(sleep_s)
    raise LagTimeout(f"conversation {conversation_id}: {len(got)}/{n} messages after {tries} polls. "
                     f"Fix: raise tries/sleep_s (Meko lag can pass 60 s) or check the add_message calls succeeded")
