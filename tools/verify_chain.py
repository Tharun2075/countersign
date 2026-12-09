#!/usr/bin/env python3
"""Independent check of the tamper-evident log (standard library only, no countersign imports).

usage: verify_chain.py CHAIN [--cards DIR] [--head HASH]
exit 0 = ok; exit 1 = a problem, first one printed ("FIRST_BAD seq=<n> ..." or "card hash not in chain ...").
The real anchor is --head (the value stored in Meko artifact gb-audit-head); the HEAD file next to the chain is a convenience.
Limit: a deleted card file is not detected (a rewritten card leaves older hashes in the chain, so a missing file is ambiguous).
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ZERO = "0" * 64


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha(obj):
    return hashlib.sha256(canon(obj)).hexdigest()


def hashed_view(card):
    """Card minus "audit" and policy's memory_search view fields (same rule as countersign.card.hashed_view)."""
    body = {k: v for k, v in card.items() if k != "audit"}
    if body.get("steps"):
        body["steps"] = [{k: v for k, v in s.items() if k != "policy_memory_search"} if isinstance(s, dict) else s
                         for s in body["steps"]]
    if body.get("learnings_cited"):
        drop = ("policy_memory_id", "found_by", "found_by_agent_id")
        body["learnings_cited"] = [{k: v for k, v in c.items() if k not in drop} if isinstance(c, dict) else c
                                   for c in body["learnings_cited"]]
    return body


def fail_at(seq, why):
    print(f"FIRST_BAD seq={seq} {why}")
    return 1


def check_chain(path):
    """Returns (exit_code, head_hash, card_hashes_in_chain, record_count)."""
    cards = set()
    prev_hash, prev_seq, n = ZERO, -1, 0
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as e:
        print(f"FIRST_BAD seq=0 chain unreadable: {e}")
        return 1, "", cards, 0
    for line in lines:
        if not line.strip():
            continue
        want = prev_seq + 1
        try:
            rec = json.loads(line)
            seq = rec["seq"]
        except (ValueError, KeyError, TypeError):
            return fail_at(want, "line does not parse"), "", cards, n
        if not isinstance(rec, dict) or seq != want:
            return fail_at(want, f"seq out of order (found {seq})"), "", cards, n
        if rec.get("prev_hash") != prev_hash:
            return fail_at(seq, "prev_hash does not link to the record before"), "", cards, n
        if rec.get("hash") != sha({k: v for k, v in rec.items() if k != "hash"}):
            return fail_at(seq, "hash does not match record"), "", cards, n
        if rec.get("kind") == "card":
            cards.add(rec.get("payload_sha256"))
        prev_hash, prev_seq, n = rec["hash"], seq, n + 1
    if n == 0:
        return fail_at(0, "chain is empty"), "", cards, 0
    return 0, prev_hash, cards, n


def check_cards(cards_dir, in_chain):
    bad = 0
    for f in sorted(Path(cards_dir).glob("*.json")):
        try:
            card = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print(f"card hash not in chain: {f.name} (unreadable)")
            bad += 1
            continue
        h = sha(hashed_view(card))   # card minus audit and policy memory_search view fields
        if h not in in_chain or (card.get("audit") or {}).get("card_sha256") != h:
            print(f"card hash not in chain: {f.name}")
            bad += 1
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("chain")
    ap.add_argument("--cards")
    ap.add_argument("--head", help="expected head hash (e.g. read back from Meko artifact gb-audit-head)")
    a = ap.parse_args(argv)
    if not Path(a.chain).exists():
        print(f"NO_CHAIN {a.chain} does not exist yet (fresh clone?). Fix: run `make demo` first, then `make verify`")
        return 1
    code, head, in_chain, n = check_chain(a.chain)
    if code:
        return 1
    expect = a.head
    if expect is None:
        print("note: no --head given; the local HEAD file only catches accidents, not a rewrite of both files")
        hp = Path(a.chain).parent / "HEAD"
        expect = hp.read_text(encoding="utf-8").strip() if hp.exists() else None
    if expect is not None and expect != head:
        print(f"HEAD_MISMATCH chain head {head[:12]} differs from expected {expect[:12]} (records removed or added?)")
        return 1
    n_cards = 0
    if a.cards:
        bad = check_cards(a.cards, in_chain)
        if bad:
            return 1
        n_cards = len(list(Path(a.cards).glob("*.json")))
    print(f"OK records={n} cards={n_cards} head={head}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
