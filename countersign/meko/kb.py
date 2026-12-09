"""Approved learnings as small KB documents (#548: promoted memories vanish from context_search)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json

DONE_STATES = {"completed", "failed", "abandoned", "oversized"}
HEAD_BYTES = 3072
LEARNINGS_DATAPACK = "7a22eabe-af40-47c5-8389-fd042bc0c4f2"  # gb-policy (SHARED-NAMES)


def learning_text(lr: dict) -> str:
    body = json.dumps(lr, sort_keys=True, ensure_ascii=False)
    return (f"# Learning {lr.get('learn_id')} (clause {lr.get('clause')}, {lr.get('kind')})\n\n"
            f"{lr.get('text', '')}\n\nsource_override={lr.get('source_override')} source_pr={lr.get('source_pr')} "
            f"decided_by={lr.get('decided_by')} created_at={lr.get('created_at')} expires_at={lr.get('expires_at')}\n\n"
            f"```json\n{body}\n```\n")


def _post(url: str, fields: dict, name: str, raw: bytes) -> None:
    import httpx  # live/record only; the fake returns url None
    r = httpx.post(url, data=fields, files={"file": (name, raw, "text/markdown")}, timeout=60)
    r.raise_for_status()


async def put_learning_doc(m, lr: dict, *, polls: int = 10, sleep_s: float = 3) -> str:
    """Upload an approved learning as a small KB doc in gb-policy."""
    return await put_doc(m, f"learning-{lr['learn_id']}.md", learning_text(lr).encode("utf-8"), LEARNINGS_DATAPACK,
                         polls=polls, sleep_s=sleep_s)


async def put_doc(m, name: str, raw: bytes, datapack_id: str, *, polls: int = 10, sleep_s: float = 3) -> str:
    """Upload, presigned POST, status poll. Hash, size and head come from the same bytes."""
    conv = await m.session_conversation()
    up = await m.call("knowledgebase_upload_document", {
        "filename": name, "size": len(raw), "content_hash": hashlib.sha256(raw).hexdigest(),
        "content_head_base64": base64.b64encode(raw[:HEAD_BYTES]).decode("ascii"),
        "conversation_id": conv, "datapack_id": datapack_id,
    })
    key = up["key"]
    url = up.get("url")
    # a resumed record run re-serves this call from its prefix: the POST already happened and the form has expired
    # and a replay never touches the network (N4), so neither POSTs.
    fresh = not getattr(m, "last_from_prefix", False) and getattr(getattr(m, "cfg", None), "mode", None) != "replay"
    if fresh and url and not str(url).startswith("fake://") and not up.get("already_uploaded"):
        await asyncio.to_thread(_post, url, up.get("fields") or {}, name, raw)
    state = None
    for i in range(polls):
        st = await m.call("knowledgebase_document_status", {"document_key": key, "conversation_id": conv,
                                                            "datapack_id": datapack_id})
        state = str(st.get("state", "")).lower()
        if state in DONE_STATES:
            break
        if i < polls - 1:
            await asyncio.sleep(sleep_s)
    if state != "completed":
        raise RuntimeError(f"KB doc {name} state {state!r}. Fix: check size/sha256/head match the POSTed bytes, then re-run")
    return key


def _hits(res: dict) -> list[dict]:
    r = res.get("results", res.get("items", []))
    if isinstance(r, dict):
        r = r.get("knowledge_base", [])
    return [h for h in r if isinstance(h, dict)]


async def search_learnings(m, query: str, limit: int = 5) -> list[dict]:
    """Retrieval dicts scored by rerank_score (higher is better); distance stays out."""
    conv = await m.session_conversation()
    res = await m.call("knowledgebase_search", {"query": query, "limit": limit, "conversation_id": conv,
                                                "datapack_id": LEARNINGS_DATAPACK})
    out = []
    for h in _hits(res):
        if not str(h.get("filename", "learning-")).startswith("learning-"):
            continue
        out.append({"source": "learning-kb", "ref": h.get("document_id") or h.get("id") or h.get("filename"),
                    "score": float(h.get("rerank_score") or 0.0), "score_kind": "rerank",
                    "snippet": str(h.get("chunk_text") or h.get("text") or "")[:200]})
    out.sort(key=lambda r: -r["score"])
    return out[:limit]
