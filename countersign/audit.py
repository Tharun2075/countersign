"""Tamper-evident log: append-only hash chain at out/audit/chain.jsonl (WP5).

Record: {seq, ts, pr_id, kind, actor, payload_sha256, prev_hash, hash}.
hash = sha256(canonical JSON of the record without "hash"); genesis prev_hash is 64 zeros.
Only hashes of payloads are stored; the payloads live in cards and traces.
tools/verify_chain.py re-implements the checks with the standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from countersign import recorded

GENESIS_PREV = "0" * 64
KINDS = ("genesis", "step", "card", "learning", "revoke", "supersede", "resume", "denial", "head-anchor", "artifact_error", "trace_error")


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_of(obj) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def record_hash(rec: dict) -> str:
    return sha256_of({k: v for k, v in rec.items() if k != "hash"})


def chain_path(out: Path) -> Path:
    return Path(out) / "audit" / "chain.jsonl"


def head_path(out: Path) -> Path:
    return Path(out) / "audit" / "HEAD"


FIXED_EPOCH = datetime(2026, 9, 1, tzinfo=timezone.utc)   # data as_of: the business date the demo starts on


def _now(seq: int = 0) -> str:
    """Wall clock in live/record; in fake/replay the business date plus the record number in seconds,
    so two replay runs write byte-identical chains and print the same head."""
    mode = os.environ.get("MEKO_MODE", "replay")
    t = FIXED_EPOCH + timedelta(seconds=seq) if mode in ("fake", "replay") else datetime.now(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _last(path: Path) -> dict | None:
    if not path.exists():
        return None
    last = None
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                last = line
    return json.loads(last) if last else None


def _write(out: Path, rec: dict) -> dict:
    rec["hash"] = record_hash(rec)
    p = chain_path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")
    head_path(out).write_text(rec["hash"] + "\n", encoding="utf-8")
    return rec


def append(out: Path, kind: str, actor: str, pr_id: str | None, payload: dict) -> dict:
    """Append one record; creates the genesis record first when the chain is new."""
    if kind not in KINDS:
        raise ValueError(f"unknown audit kind: {kind}")
    out = Path(out)
    last = _last(chain_path(out))
    if last is None:
        last = _write(out, {"seq": 0, "ts": _now(0), "pr_id": None, "kind": "genesis", "actor": recorded.AUDIT_ACTOR,
                            "payload_sha256": sha256_of({"genesis": recorded.AUDIT_GENESIS}),
                            "prev_hash": GENESIS_PREV})
        if kind == "genesis":
            return last
    return _write(out, {"seq": last["seq"] + 1, "ts": _now(last["seq"] + 1), "pr_id": pr_id, "kind": kind, "actor": actor,
                        "payload_sha256": sha256_of(payload), "prev_hash": last["hash"]})


def head(out: Path) -> str:
    """Hash of the newest record ('' when the chain does not exist yet)."""
    last = _last(chain_path(Path(out)))
    return last["hash"] if last else ""


async def anchor_head(m, out: Path) -> dict:
    """Append a head-anchor record, then store that record's hash in Meko (artifact gb-audit-head).

    Pass the stored value back to tools/verify_chain.py --head to detect removed or rewritten tail records.
    """
    rec = append(out, "head-anchor", "audit", None, {"artifact_key": "gb-audit-head"})
    return await m.call("artifact_put", {"key": "gb-audit-head", "content": rec["hash"]})


# ---- audit report: built ONLY from out/traces/*.json ------------------------------------------------------
def load_traces(out, period: str) -> list[dict]:
    """Traces whose business_date (PR submitted_at / as_of, never wall-clock) starts with period."""
    ts = []
    for f in sorted((Path(out) / "traces").glob("*.json")):
        t = json.loads(f.read_text(encoding="utf-8"))
        if str(t.get("business_date") or "").startswith(period):
            ts.append(t)
    return ts


def tally(traces: list[dict]) -> dict[str, dict[str, int]]:
    from collections import Counter
    c = {k: Counter() for k in ("outcome", "clause", "agent", "denial", "learning", "reopened", "disagreement")}
    c["decisions"] = Counter()
    for t in traces:
        c["decisions"]["total"] += 1
        c["outcome"][str(t.get("outcome"))] += 1
        for cl in t.get("deciding_clauses") or []:
            c["clause"][cl] += 1
        for s in t.get("steps") or []:
            c["agent"][str(s.get("agent"))] += 1
        for d in t.get("denials") or []:
            c["denial"][f"{d.get('agent')} / {d.get('rule')}"] += 1
        for lc in t.get("learnings_cited") or []:
            c["learning"][str(lc.get("learn_id"))] += 1
        if t.get("reopen_of"):
            c["reopened"][str(t.get("pr_id"))] += 1
        v = t.get("verifier") or {}
        if v and v.get("agrees_with_approver") is False:
            c["disagreement"][str(t.get("pr_id"))] += 1
    return {k: dict(v) for k, v in c.items()}


def report(out, period: str) -> Path:
    """Write out/audit-<period>.md. Counts sit only in table rows `| section | key | n |`; prose has no digits."""
    tl = tally(load_traces(out, period))
    L = [f"# Audit report {period}", "",
         "Built only from the stored Meko conversation traces. A tamper-evident log backs each decision card.",
         "Wording follows policy 6.5: the report states what was linked and where the pattern matches; "
         "the committee decides what it means.", "",
         "| section | key | count |", "|---|---|---|"]
    titles = {"decisions": "decisions", "outcome": "outcome", "clause": "deciding clause", "agent": "agent steps",
              "denial": "denied request", "learning": "learning cited", "reopened": "reopened decision",
              "disagreement": "approver/verifier disagreement"}
    for sec, title in titles.items():
        for k, n in sorted(tl[sec].items()):
            L.append(f"| {title} | {k} | {n} |")
    L.append("")
    p = Path(out) / f"audit-{period}.md"
    p.write_text("\n".join(L), encoding="utf-8")
    return p


def cmd_audit(cfg, period: str) -> int:
    print(report(cfg.out, period))
    return 0
