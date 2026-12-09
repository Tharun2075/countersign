"""In-memory Meko stand-in. Mirrors the result shapes and quirks seen live in
the spike (meko-spike/spike/out/calls.jsonl, PITFALLS-meko.md):
- most tools need conversation_id; a conversation belongs to its agent_id
- conversation metadata comes back as a Python repr string
- read-after-write lag on conversation_get (first `lag_polls` polls miss the last 2 messages)
- conversation_add_message auto-extracts a memory
- issue #548: promoted memories are missing from context_search (bug_548=True)
- KB hits carry rerank_score (higher better) and distance (lower better)
Ids are deterministic: fake-<tool>-<n>.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

NO_CONV_OK = {"conversation_create", "conversation_list", "amp_core_budget", "amp_cluster_get",
              "amp_cluster_list", "amp_branch_list", "amp_compute_list", "track_token_usage"}


def _words(s: str) -> set[str]:
    return {w for w in "".join(ch.lower() if ch.isalnum() or ch == "-" else " " for ch in s).split() if len(w) > 2}


def _score(query: str, text: str) -> float:
    q = _words(query)
    if not q:
        return 0.0
    return round(len(q & _words(text)) / len(q), 4)


def _meta(m) -> dict:
    if isinstance(m, dict):
        return m
    if isinstance(m, str) and m:
        try:
            v = json.loads(m)
            return v if isinstance(v, dict) else {"value": v}
        except json.JSONDecodeError:
            return {"text": m}
    return {}


class FakeTransport:
    _STATE = ("n", "convs", "polls", "memories", "docs", "datapacks", "artifacts")

    def __init__(self, *, lag_polls: int = 1, bug_548: bool = True, path=None) -> None:
        self.lag_polls = lag_polls
        self.bug_548 = bug_548
        self.n = 0
        self.calls: list[tuple[str, dict]] = []
        self.convs: dict[str, dict] = {}
        self.polls: dict[str, int] = {}
        self.memories: dict[str, dict] = {}
        self.docs: dict[str, dict] = {}
        self.datapacks: dict[str, dict] = {}
        self.artifacts: dict[str, dict] = {}
        self.path = Path(path) if path else None
        if self.path and self.path.exists():     # cross-process resume: reload what the last process stored
            for k, v in json.loads(self.path.read_text(encoding="utf-8")).items():
                setattr(self, k, v)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: getattr(self, k) for k in self._STATE}), encoding="utf-8")
        tmp.replace(self.path)

    def _id(self, tool: str) -> str:
        self.n += 1
        return f"fake-{tool}-{self.n}"

    async def send(self, tool: str, args: dict) -> dict:
        args = dict(args or {})
        self.calls.append((tool, args))
        if tool not in NO_CONV_OK and not args.get("conversation_id"):
            return {"error": "conversation_id_required", "detail": f"{tool} needs conversation_id"}
        h = getattr(self, "_t_" + tool, None)
        if h is None:
            return {"error": "unknown_tool", "detail": f"fake has no tool {tool}"}
        res = h(args)
        if self.path:
            self._save()
        return res

    # conversations
    def _t_conversation_create(self, a):
        cid = self._id("conversation_create")
        self.convs[cid] = {"id": cid, "agent_id": a.get("agent_id", "meko_agent"), "run_id": cid,
                           "title": a.get("title", ""), "metadata": _meta(a.get("metadata")), "messages": [],
                           "datapack_id": a.get("datapack_id")}
        c = self.convs[cid]
        return {"id": cid, "agent_id": c["agent_id"], "run_id": cid, "title": c["title"], "metadata": {}}

    def _conv(self, a):
        c = self.convs.get(a["conversation_id"])
        dp = a.get("datapack_id")
        if c is not None and (dp or None) != (c["datapack_id"] or None):
            c = None  # live Meko: found only under the datapack it was created in; omitted = default datapack
        if c is None:
            return None, {"error": "conversation_not_found", "detail": a["conversation_id"]}
        agent = a.get("agent_id") or "meko_agent"  # live Meko: omitted agent_id = meko_agent
        if agent != c["agent_id"]:
            return None, {"error": "agent_id_mismatch",
                          "detail": f"Conversation {c['id']} belongs to agent '{c['agent_id']}', not '{agent}'."}
        return c, None

    def _t_conversation_add_message(self, a):
        c, err = self._conv(a)
        if err:
            return err
        mid = self._id("conversation_add_message")
        c["messages"].append({"message_id": mid, "conversation_id": c["id"], "input": a.get("input", ""),
                              "output": a.get("output", ""), "reasoning": a.get("reasoning", ""),
                              "plan": a.get("plan", ""), "metadata": _meta(a.get("metadata")),
                              "created_at": f"2027-01-01T00:00:{len(c['messages']):02d}Z"})
        text = (a.get("input") or a.get("output") or "")[:200]
        if text:  # auto-extracted memory, as Meko does
            xid = self._id("memory_extract")
            self.memories[xid] = {"id": xid, "memory": f"User said: {text}", "metadata": {"kind": "auto"},
                                  "agent_id": c["agent_id"], "promoted": False}
        return {"status": "accepted", "message_id": mid, "conversation_id": c["id"]}

    def _t_conversation_get(self, a):
        c, err = self._conv(a)
        if err:
            return err
        cid = c["id"]
        self.polls[cid] = self.polls.get(cid, 0) + 1
        msgs = list(c["messages"])
        if self.polls[cid] <= self.lag_polls and len(msgs) > 2:
            msgs = msgs[:-2]
        out = {"id": cid, "agent_id": c["agent_id"], "run_id": cid, "title": c["title"],
               "metadata": repr(c["metadata"]), "message_count": len(msgs)}
        if a.get("include_messages"):
            out["messages"] = [dict(m) for m in msgs]
        return out

    def _t_conversation_list(self, a):
        # like live Meko: newest first, 20 per page, metadata not returned
        rows = [{"id": c["id"], "agent_id": c["agent_id"], "title": c["title"], "metadata": None}
                for c in reversed(list(self.convs.values()))
                if (not a.get("agent_id") or c["agent_id"] == a["agent_id"])
                and (a.get("datapack_id") or None) == (c["datapack_id"] or None)]
        off = int(a.get("offset") or 0)
        return {"conversations": rows[off:off + 20], "has_more": off + 20 < len(rows), "limit": 20, "offset": off}

    # memory
    def _t_memory_add(self, a):
        mid = self._id("memory_add")
        text = a.get("memory") or a.get("text") or a.get("content") or ""
        if not text and isinstance(a.get("messages"), list):
            text = " ".join(str(m.get("content", "")) for m in a["messages"] if isinstance(m, dict))
        self.memories[mid] = {"id": mid, "memory": text, "metadata": _meta(a.get("metadata")),
                              "agent_id": a.get("agent_id", "meko_agent"), "promoted": False}
        return {"results": [{"id": mid, "memory": text, "event": "ADD"}]}

    def _mem_hits(self, query, limit, *, skip_promoted):
        hits = []
        for m in self.memories.values():
            if skip_promoted and m["promoted"]:
                continue
            s = _score(query, m["memory"] + " " + json.dumps(m["metadata"]))
            if s > 0:
                hits.append({"id": m["id"], "memory": m["memory"], "metadata": dict(m["metadata"]),
                             "score": s, "agent_id": m["agent_id"]})
        hits.sort(key=lambda h: (-h["score"], h["id"]))
        return hits[:limit]

    def _t_memory_search(self, a):
        return {"results": self._mem_hits(a.get("query", ""), int(a.get("limit", 10)), skip_promoted=False)}

    def _t_memory_get_by_id(self, a):
        m = self.memories.get(a.get("memory_id"))
        return dict(m, metadata=dict(m["metadata"])) if m else {"error": "memory_not_found", "detail": a.get("memory_id")}

    def _t_memory_update(self, a):
        m = self.memories.get(a.get("memory_id"))
        if not m:
            return {"error": "memory_not_found", "detail": a.get("memory_id")}
        if a.get("memory") or a.get("text"):
            m["memory"] = a.get("memory") or a.get("text")
        if "metadata" in a:
            m["metadata"] = _meta(a["metadata"])
        return {"message": "Memory updated successfully!"}

    def _t_memory_promote(self, a):
        ids = a.get("memory_ids") or ([a["memory_id"]] if a.get("memory_id") else [])
        ok = [i for i in ids if i in self.memories]
        for i in ok:
            self.memories[i]["promoted"] = True
        return {"inserted_ids": ok, "updated_ids": [], "not_found_ids": [i for i in ids if i not in self.memories]}

    def _t_memory_delete_by_id(self, a):
        if self.memories.pop(a.get("memory_id"), None) is None:
            return {"error": "memory_not_found", "detail": a.get("memory_id")}
        return {"message": "Memory deleted successfully!"}

    # knowledge base
    def _kb_hits(self, query, limit, datapack_id=None):
        hits = []
        for d in self.docs.values():
            if d["state"] != "completed" or (datapack_id and d["datapack_id"] != datapack_id):
                continue
            s = _score(query, d["filename"] + " " + d["text"])
            if s > 0:
                rr = round(0.5 + s / 2, 4)
                hits.append({"id": d["key"], "document_id": d["key"], "filename": d["filename"],
                             "chunk_text": d["text"][:1000], "rerank_score": rr, "distance": round(1 - rr, 4),
                             "agent_id": d["agent_id"], "datapack_id": d["datapack_id"]})
        hits.sort(key=lambda h: (-h["rerank_score"], h["id"]))
        return hits[:limit]

    def _t_knowledgebase_upload_document(self, a):
        key = self._id("knowledgebase_upload_document")
        head = base64.b64decode(a.get("content_head_base64") or b"").decode("utf-8", "replace")
        self.docs[key] = {"key": key, "filename": a.get("filename", ""), "text": a.get("_fake_text") or head,
                          "datapack_id": a.get("datapack_id"), "agent_id": a.get("agent_id", "meko_agent"),
                          "content_hash": a.get("content_hash"), "state": "completed"}
        return {"datapack_id": a.get("datapack_id"), "url": None, "fields": {}, "key": key, "already_uploaded": False}

    def _t_knowledgebase_document_status(self, a):
        d = self.docs.get(a.get("document_key"))
        if not d:
            return {"error": "document_not_found", "detail": a.get("document_key")}
        return {"document_key": d["key"], "filename": d["filename"], "state": d["state"]}

    def _t_knowledgebase_search(self, a):
        return {"results": self._kb_hits(a.get("query", ""), int(a.get("limit", 5)), a.get("datapack_id"))}

    def _t_context_search(self, a):
        q, lim = a.get("query", ""), int(a.get("limit", 5))
        return {"results": {"knowledge_base": self._kb_hits(q, lim, a.get("datapack_id")),
                            "memory": self._mem_hits(q, lim, skip_promoted=self.bug_548)}}

    # datapacks
    def _t_datapack_list(self, a):
        return {"items": [dict(d) for d in self.datapacks.values()]}

    def _t_datapack_create(self, a):
        did = self._id("datapack_create")
        self.datapacks[did] = {"datapack_id": did, "agent_id": "meko_agent", "datapack_name": a.get("name", "")}
        return dict(self.datapacks[did])

    def _t_datapack_search(self, a):
        return {"results": self._kb_hits(a.get("query", ""), int(a.get("limit", 5)), a.get("datapack_id"))}

    # artifacts
    def _t_artifact_put(self, a):
        """Content-addressed like Meko: content_base64 in, content_hash (sha256 of the bytes) out."""
        if "content_base64" in a:
            raw = base64.b64decode(a["content_base64"])
        else:
            content = a.get("content", "")
            raw = (content if isinstance(content, str) else json.dumps(content, sort_keys=True)).encode()
        h = hashlib.sha256(raw).hexdigest()
        self.artifacts[h] = {"content_hash": h, "filename": a.get("filename", ""),
                             "content_base64": base64.b64encode(raw).decode(),
                             "content_type": a.get("content_type", "application/json")}
        return {"content_hash": h, "filename": a.get("filename", ""), "content_type": self.artifacts[h]["content_type"],
                "size_bytes": len(raw), "stored_in": "db"}

    def _t_artifact_get(self, a):
        art = self.artifacts.get(a.get("content_hash"))
        return dict(art) if art else {"error": "artifact_not_found", "detail": a.get("content_hash")}

    # self-learning, usage, AMP (read-only stubs)
    def _t_selflearning_shortfalls(self, a):
        return {"datapack_id": a.get("datapack_id"), "shortfalls": []}

    def _t_selflearning_query_log(self, a):
        return {"datapack_id": a.get("datapack_id"), "queries": []}

    def _t_selflearning_status(self, a):
        return {"datapack_id": a.get("datapack_id"), "quality": {"pct": 0, "potential_pct": 100, "searches": 0, "high": 0},
                "todos": []}

    def _t_track_token_usage(self, a):
        return {"status": "recorded"}

    def _t_amp_cluster_get(self, a):
        return {"cluster_id": a.get("cluster_id", "fake-cluster"), "name": "gb-ledger", "state": "ready"}

    def _t_amp_cluster_list(self, a):
        return [{"id": "fake-cluster", "name": "gb-ledger", "state": "ready"}]  # live returns a bare list

    def _t_amp_branch_list(self, a):
        return [{"id": "fake-branch", "name": "main", "cluster_id": a.get("cluster_id")}]

    def _t_amp_compute_list(self, a):
        # live: no status field, address is "host:port", login_user is admin (spike PITFALLS row 21)
        return [{"id": "fake-compute", "cluster_id": a.get("cluster_id"), "branch_id": a.get("branch_id"),
                 "address": "localhost:5432", "login_user": "admin"}]

    def _t_amp_core_budget(self, a):
        return {"tier": "free", "next_tier": "standard", "used_cores": 0, "max_cores": 0.5, "at_limit": False}

    def _t_amp_branch_create(self, a):
        return {"branch_id": self._id("amp_branch_create"), "name": a.get("name", "")}
