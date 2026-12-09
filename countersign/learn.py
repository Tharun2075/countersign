"""Learnings lifecycle: override -> learning -> cite -> revoke -> blast radius -> reopen -> sweep.

A human override (data/human_overrides.json) becomes a Learning held in Meko
memory, with a KB copy as fallback for promoted memories missing from search
(Meko #548). Meko has no TTL, so expiry is app-side (expires_at). Meko
memory_update has no metadata field, so status changes go into the memory text
and into the local cache out/learnings.json.

Cross-package calls (kb, audit, orchestrator) are imported lazily
through the HOOKS table so tests can replace them.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from countersign import recorded

APP = recorded.RECORDED_APP
LEARN_RE = re.compile(r"\bL-\d{2}\b")
REVOKED_TAG = "[REVOKED]"
# Learnings come from human overrides that the approver agent records: memory writes carry its id.
# The learnings conversation and the retrieval search stay under "orchestrator" (its owner in Meko).
AUTHOR_AGENT_ID = "gb-approver"
NOTICE_RE = re.compile(r"^(?:Revocation notice for|\[REVOKED\]) (L-\d{2})\b")
REQUIRED_META = {"learn_id", "kind", "clause", "params", "source_override", "source_pr", "decided_by",
                 "created_at", "expires_at"}
KIND_MAP = {"cluster": "cluster_rule", "vendor_exempt": "vendor_exempt"}


@dataclass
class Learning:
    learn_id: str
    kind: str
    clause: str
    params: dict
    source_override: str
    source_pr: str
    decided_by: str
    created_at: str
    expires_at: str
    status: str = "active"
    revoked_at: str | None = None
    revoked_reason: str | None = None
    memory_id: str | None = None
    kb_doc_id: str | None = None
    text: str = ""
    retrieval_source: str | None = field(default=None, compare=False)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("retrieval_source")
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Learning":
        keys = cls.__dataclass_fields__
        return cls(**{k: v for k, v in d.items() if k in keys})

    def citation(self, decided_on: str | None = None) -> dict:
        """Entry for card.learnings_cited (SHARED-NAMES card schema)."""
        return {
            "learn_id": self.learn_id,
            "source_override": self.source_override,
            "source_pr": self.source_pr,
            "decided_by": self.decided_by,
            "decided_on": decided_on or self.created_at,
            "memory_id": self.memory_id,
            "retrieval_source": self.retrieval_source or "memory",
        }


# ---- hooks (lazy imports; tests replace these) ----

def _kb_put(m, lr):
    from countersign.meko import kb
    return kb.put_learning_doc(m, lr.to_dict() if hasattr(lr, "to_dict") else lr)


def _kb_search(m, query, limit=5):
    from countersign.meko import kb
    return kb.search_learnings(m, query, limit=limit)


def _audit_append(out, kind, actor, pr_id, payload):
    from countersign import audit
    return audit.append(out, kind, actor, pr_id, payload)


def _decide_pr(cfg, conn, m, pr_id, *, learnings, reopen_of=None):
    from countersign import orchestrator
    return orchestrator.decide_pr(cfg, conn, m, pr_id, learnings=learnings, reopen_of=reopen_of)


HOOKS = {
    "kb_put": _kb_put,
    "kb_search": _kb_search,
    "audit_append": _audit_append,
    "decide_pr": _decide_pr,
}


# ---- local helpers ----

def _short_name(human: str) -> str:
    """'Rohan Testwell (committee member, fictional)' -> 'Rohan Testwell'."""
    return human.split("(")[0].strip()


def _data_file(cfg) -> Path:
    base = Path(getattr(cfg, "data_dir", None) or Path(__file__).resolve().parent.parent / "data")
    return base / "human_overrides.json"


def _out(cfg_or_m) -> Path | None:
    cfg = getattr(cfg_or_m, "cfg", cfg_or_m)
    out = getattr(cfg, "out", None)
    return Path(out) if out else None


def _cache_path(out: Path) -> Path:
    return out / "learnings.json"


def _load_cache(out: Path | None) -> dict:
    if out is None or not _cache_path(out).exists():
        return {"conversation_id": None, "learnings": {}}
    return json.loads(_cache_path(out).read_text(encoding="utf-8"))


def _save_cache(out: Path, cache: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    _cache_path(out).write_text(json.dumps(cache, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def _revocations_path(out: Path) -> Path:
    return out / "revocations.json"


def _load_revocations(out: Path | None) -> dict:
    """Durable revocation record, kept apart from the cache so a lost cache or a missed search never revives a learning."""
    if out is None or not _revocations_path(out).exists():
        return {}
    return json.loads(_revocations_path(out).read_text(encoding="utf-8"))


def _iso(d) -> str:
    return d.isoformat() if isinstance(d, date) else str(d)


def _check(res: dict, tool: str) -> dict:
    if isinstance(res, dict) and "error" in res:
        raise RuntimeError(f"meko {tool}: {res.get('error')} {res.get('detail', '')}".strip())
    return res


async def _call(m, tool: str, args: dict) -> dict:
    return _check(await m.call(tool, args), tool)


async def _maybe_await(v):
    if hasattr(v, "__await__"):
        return await v
    return v


async def _conversation(m, cache: dict, out: Path | None) -> str:
    """One Meko conversation holds all learning memory calls (every call needs conversation_id)."""
    if cache.get("conversation_id"):
        return cache["conversation_id"]
    cfg = getattr(m, "cfg", None)
    res = await _call(m, "conversation_create", {
        "agent_id": "orchestrator",
        "metadata": json.dumps({"pr_id": None, "app": APP, "scenario": getattr(cfg, "scenario", None),
                                "reopen_of": None, "purpose": "learnings"}),
    })
    cid = res.get("conversation_id") or res.get("id") or (res.get("conversation") or {}).get("id")
    cache["conversation_id"] = cid
    if out is not None:
        _save_cache(out, cache)
    return cid


def learning_from_data(cfg, ov_id: str) -> Learning:
    data = json.loads(_data_file(cfg).read_text(encoding="utf-8"))
    ov = next((o for o in data["overrides"] if o["override_id"] == ov_id), None)
    if ov is None:
        raise KeyError(f"override {ov_id} not in human_overrides.json")
    src = next(l for l in data["learnings"] if l["learning_id"] == ov["creates_learning"])
    rule = dict(src.get("rule") or {})
    kind = KIND_MAP.get(rule.pop("type", ""), rule.get("type", "cluster_rule"))
    text = (f"Learning {src['learning_id']} from override {ov_id} on {src['source_pr']} "
            f"(clause {src['clause']}, by {_short_name(src['author'])} on {src['created_on']}, "
            f"expires {src['expires_on']}): {src['scope']}")
    return Learning(
        learn_id=src["learning_id"], kind=kind, clause=src["clause"], params=rule,
        source_override=ov_id, source_pr=src["source_pr"], decided_by=_short_name(src["author"]),
        created_at=src["created_on"], expires_at=src["expires_on"], status="active", text=text,
    )


def _all_from_data(cfg) -> dict[str, Learning]:
    try:
        data = json.loads(_data_file(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {ov["creates_learning"]: learning_from_data(cfg, ov["override_id"]) for ov in data["overrides"]}


def _meta(lr: Learning) -> str:
    return json.dumps({
        "learn_id": lr.learn_id, "clause": lr.clause, "params": lr.params,
        "source_override": lr.source_override, "source_pr": lr.source_pr,
        "decided_by": lr.decided_by, "status": lr.status, "expires_at": lr.expires_at, "app": APP,
    }, sort_keys=True)


# ---- public API (SHARED-NAMES) ----

async def apply_override(cfg, m, ov_id: str) -> Learning:
    out = _out(cfg)
    cache = _load_cache(out)
    lr = learning_from_data(cfg, ov_id)
    cid = await _conversation(m, cache, out)
    res = await _call(m, "memory_add", {
        "text": lr.text, "conversation_id": cid, "agent_id": AUTHOR_AGENT_ID,
        "run_id": lr.source_pr, "metadata": _meta(lr), "datapack_id": _policy_dp(m),
    })
    rows = res.get("results") or []
    lr.memory_id = rows[0].get("id") if rows else res.get("id")
    if lr.memory_id:
        await _call(m, "memory_promote", {"conversation_id": cid, "memory_ids": [lr.memory_id]})
    lr.kb_doc_id = await _maybe_await(HOOKS["kb_put"](m, lr))
    cache["learnings"][lr.learn_id] = lr.to_dict()
    if out is not None:
        _save_cache(out, cache)
        HOOKS["audit_append"](out, "learning", lr.decided_by, lr.source_pr, lr.to_dict())
    return lr


def _retr_get(r, k):
    return r.get(k) if isinstance(r, dict) else getattr(r, k, None)


CONTEXT_QUERY = recorded.CONTEXT_QUERY


def _policy_dp(m):
    from countersign.orchestrator import datapack_id   # lazy: orchestrator imports learn
    cfg = getattr(m, "cfg", None)
    return datapack_id(cfg, "gb-policy") if cfg is not None else None


def _context_hits(buckets: dict) -> list[dict]:
    """card.retrievals rows for one context_search: id plus score (rerank for KB, similarity for memory)."""
    rows = []
    for bucket in ("knowledge_base", "memory"):
        for h in buckets.get(bucket) or []:
            kb = bucket == "knowledge_base"
            score = h.get("rerank_score") if kb else h.get("score")
            text = h.get("chunk_text") or h.get("text") or h.get("memory") or ""
            rows.append({"source": "context_search", "ref": f"{bucket}:{h.get('id')}", "score": score,
                         "score_kind": ("rerank" if kb else "similarity") if score is not None else "none",
                         "snippet": str(text)[:200]})
    return rows



async def active_learnings(m, as_of: date) -> list[Learning]:
    out = _out(m)
    cache = _load_cache(out)
    known = {k: Learning.from_dict(v) for k, v in cache["learnings"].items()}
    found: dict[str, Learning] = {}
    fallback = None
    revoked: set[str] = set(_load_revocations(out))

    # 1) context_search: memory bucket (learnings; may miss promoted memories, Meko #548) and
    #    knowledge_base bucket (policy clauses). Hits go on m.context_hits for the decision cards.
    cid = await _conversation(m, cache, out)
    res = await _call(m, "context_search", {"query": CONTEXT_QUERY, "conversation_id": cid,
                                            "agent_id": "orchestrator", "datapack_id": _policy_dp(m), "limit": 5})
    buckets = res.get("results")
    buckets = buckets if isinstance(buckets, dict) else {}   # arm B (blocked) returns a list
    m.context_hits = _context_hits(buckets)
    for row in buckets.get("memory") or []:
        meta = row.get("metadata") or {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                meta = {}
        text = row.get("memory") or row.get("text") or ""
        lid = meta.get("learn_id") or next(iter(LEARN_RE.findall(text)), None)
        if not lid or (meta and meta.get("app") not in (None, APP)):
            continue
        if REVOKED_TAG in text or meta.get("status") == "revoked":
            revoked.add(lid)
        # _meta() leaves out kind/created_at, so a memory written by another run (live Meko keeps
        # them all) is completed from the data file; business dates still gate it below.
        lr = known.get(lid)
        if lr is None and REQUIRED_META <= meta.keys():
            lr = Learning.from_dict({**meta, "text": text})
        if lr is None and "clause" in meta and "expires_at" in meta:
            fallback = fallback if fallback is not None else _all_from_data(getattr(m, "cfg", None))
            lr = fallback.get(lid)
        if lr is None:
            continue
        lr.memory_id = lr.memory_id or row.get("id")
        lr.retrieval_source = "memory"
        found[lid] = lr

    # 2) KB copy (fallback for #548); revocation notices mark a learning revoked
    hits = await _maybe_await(HOOKS["kb_search"](m, recorded.KB_QUERY, limit=10))
    for r in hits or []:
        if _retr_get(r, "source") != "learning-kb":   # unlabelled hits are untrusted
            continue
        snippet = (_retr_get(r, "snippet") or "").strip()
        notice = NOTICE_RE.match(snippet)   # only our own notice format, never free text
        if notice:
            revoked.add(notice.group(1))
            continue
        blob = f"{_retr_get(r, 'ref') or ''} {snippet}"
        for lid in set(LEARN_RE.findall(blob)):
            if lid in found:
                continue
            lr = known.get(lid)
            if lr is None:
                fallback = fallback if fallback is not None else _all_from_data(getattr(m, "cfg", None))
                lr = fallback.get(lid)
            if lr is None:
                continue
            lr.retrieval_source = "learning-kb"
            found[lid] = lr

    day = _iso(as_of)
    keep = []
    for lid, lr in sorted(found.items()):
        if lid in revoked or lr.status != "active":
            continue
        if lr.expires_at < day or lr.created_at > day:
            continue
        keep.append(lr)
    return keep


async def revoke(cfg, m, learn_id: str, reason: str, on: date) -> list[str]:
    out = _out(cfg)
    cache = _load_cache(out)
    raw = cache["learnings"].get(learn_id)
    lr = Learning.from_dict(raw) if raw else _all_from_data(cfg).get(learn_id)
    if lr is None:
        raise KeyError(f"unknown learning {learn_id}")
    lr.status, lr.revoked_at, lr.revoked_reason = "revoked", _iso(on), reason
    cid = await _conversation(m, cache, out)
    if lr.memory_id:
        await _call(m, "memory_update", {
            "memory_id": lr.memory_id, "conversation_id": cid, "agent_id": AUTHOR_AGENT_ID,
            "text": f"{REVOKED_TAG} {lr.text} Revoked on {lr.revoked_at}: {reason}",
        })
    notice = Learning.from_dict({**lr.to_dict(), "text":
        f"Revocation notice for {learn_id} (clause {lr.clause}) on {lr.revoked_at}: {reason} "
        f"The original learning document stays on record."})
    notice_id = await _maybe_await(HOOKS["kb_put"](m, notice))
    cache["learnings"][learn_id] = lr.to_dict()
    if out is None:
        return []
    _save_cache(out, cache)
    revs = _load_revocations(out)
    revs[learn_id] = {"on": lr.revoked_at, "reason": reason, "kb_notice_id": notice_id}
    _revocations_path(out).write_text(json.dumps(revs, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    HOOKS["audit_append"](out, "revoke", "procurement_committee", lr.source_pr,
                          {"learn_id": learn_id, "reason": reason, "on": lr.revoked_at, "kb_notice_id": notice_id})
    return blast_radius(out / "cards", learn_id)


def blast_radius(cards_dir: Path, learn_id: str) -> list[str]:
    hits = set()
    for p in sorted(Path(cards_dir).glob("PR-*.json")):
        try:
            card = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if card.get("status") != "final":
            continue
        if any(c.get("learn_id") == learn_id for c in card.get("learnings_cited") or []):
            hits.add(card["pr_id"])
    return sorted(hits)


def _card_dict(card) -> dict:
    return card if isinstance(card, dict) else (card.to_dict() if hasattr(card, "to_dict") else asdict(card))


def _canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _written_path(cards_dir: Path, card: dict):
    """The r<n> file the card writer already put in the chain for this card, if any."""
    sha = (card.get("audit") or {}).get("card_sha256")
    if not sha or (card.get("audit") or {}).get("chain_seq") is None:
        return None
    for f in sorted(cards_dir.glob(f"{card['pr_id']}.r*.json")):
        if (json.loads(f.read_text(encoding="utf-8")).get("audit") or {}).get("card_sha256") == sha:
            return f
    return None


def _write_reopened(cards_dir: Path, card: dict, rev: int) -> Path:
    """Write out/cards/PR-xxxx.r<n>.json; card_sha256 over the card minus "audit" (as write_card does)."""
    import hashlib
    from countersign.card import hashed_view
    body = hashed_view(card)
    card.setdefault("audit", {})
    card["audit"] = {**(card.get("audit") or {}), "card_sha256": hashlib.sha256(_canon(body)).hexdigest()}
    path = cards_dir / f"{card['pr_id']}.r{rev}.json"
    path.write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


async def reopen(cfg, conn, m, pr_ids: list[str]) -> list:
    """Re-decide each PR in a new conversation. Old card files stay byte-identical."""
    out = _out(cfg)
    cards_dir = out / "cards"
    as_of = getattr(cfg, "as_of", None) or date.today()
    learnings = await active_learnings(m, as_of)
    active_ids = {lr.learn_id for lr in learnings}
    new_cards = []
    for pr_id in pr_ids:
        old_path = cards_dir / f"{pr_id}.json"
        old_bytes = old_path.read_bytes()
        old = json.loads(old_bytes)
        old_sha = (old.get("audit") or {}).get("card_sha256")
        card = _card_dict(await _maybe_await(HOOKS["decide_pr"](cfg, conn, m, pr_id, learnings=learnings, reopen_of=old_sha)))
        if old_path.read_bytes() != old_bytes:   # a writer touched the old card: put it back
            old_path.write_bytes(old_bytes)
        gone = sorted(c["learn_id"] for c in old.get("learnings_cited") or [] if c.get("learn_id") not in active_ids)
        written = _written_path(cards_dir, card)
        if written:   # card.write_card already chained and wrote it (orchestrator set status/reopened_by)
            path = written
        else:
            rev = 1
            while (cards_dir / f"{pr_id}.r{rev}.json").exists():
                rev += 1
            card["status"] = "final"
            card["supersedes"] = old_sha
            card["reopened_by"] = ",".join(f"revoke:{lid}" for lid in gone) or "reopen"
            path = _write_reopened(cards_dir, card, rev)
        HOOKS["audit_append"](out, "supersede", "orchestrator", pr_id,
                              {"supersedes": old_sha, "new_card": path.name,
                               "new_card_sha256": card["audit"]["card_sha256"]})
        new_cards.append(card)
    return new_cards


async def sweep(m, as_of: date) -> list[str]:
    """Delete only our own expired learnings (the only delete in the product)."""
    out = _out(m)
    cache = _load_cache(out)
    day = _iso(as_of)
    expired = {lid: v for lid, v in cache["learnings"].items()
               if v.get("expires_at", "9999") < day and v.get("memory_id")}
    if not expired:
        return []
    ids = {v["memory_id"] for v in expired.values()}
    prev = getattr(m, "sweep_ids", None)
    m.sweep_ids = set(prev or ()) | ids   # guard.check(sweep_ids=...) reads this
    cid = cache.get("conversation_id")
    deleted = []
    try:
        for lid, v in sorted(expired.items()):
            await _call(m, "memory_delete_by_id", {"memory_id": v["memory_id"], "conversation_id": cid})
            v["status"] = "expired"
            v["memory_id"] = None
            deleted.append(lid)
    finally:
        m.sweep_ids = prev
    if out is not None:
        _save_cache(out, cache)
    return deleted


async def selflearning_trace(m, out: Path, todo_id: str = recorded.SELFLEARNING_TODO_ID) -> Path:
    """Read selflearning_shortfalls and selflearning_query_log once per run."""
    path = Path(out) / "traces" / "selflearning.json"
    if path.exists():
        return path
    trace = {}
    for tool, args in (("selflearning_shortfalls", {"todo_id": todo_id}), ("selflearning_query_log", {})):
        try:
            trace[tool] = await m.call(tool, args)
        except Exception as e:  # trace is informative only; never stop a run
            trace[tool] = {"error": type(e).__name__, "detail": str(e)[:200]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(trace, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
