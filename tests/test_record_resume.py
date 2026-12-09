"""GB_RECORD_RESUME=1: a record run that died part-way re-serves its recorded prefix, then records live."""
from __future__ import annotations

import asyncio
import json

from countersign.meko import transport as tr


class _Live:
    def __init__(self):
        self.calls = []

    async def send(self, tool, args):
        self.calls.append(tool)
        return {"tool": tool, "n": len(self.calls)}


def _run(path, calls, monkeypatch, resume):
    tr.reset_streams()
    if resume:
        monkeypatch.setenv("GB_RECORD_RESUME", "1")
    else:
        monkeypatch.delenv("GB_RECORD_RESUME", raising=False)
    live = _Live()
    rec = tr.RecordTransport(live, path)
    out = []
    for tool, args in calls:
        hit = rec.prefix_hit(tool, args)
        out.append((hit, asyncio.run(rec.send(tool, args))))
    return live, out


def test_resume_serves_prefix_then_records_the_rest(tmp_path, monkeypatch):
    fx = tmp_path / "demo.jsonl"
    first = [("a", {"x": 1}), ("b", {"x": 2}), ("stale", {"x": 3})]
    _run(fx, first, monkeypatch, resume=False)
    live, out = _run(fx, [("a", {"x": 1}), ("b", {"x": 2}), ("c", {"x": 9}), ("d", {})], monkeypatch, resume=True)
    assert [h for h, _ in out] == [True, True, False, False]
    assert out[0][1] == {"tool": "a", "n": 1} and live.calls == ["c", "d"]
    lines = [json.loads(l) for l in fx.read_text().splitlines()]
    assert [l["tool"] for l in lines] == ["a", "b", "c", "d"] and [l["seq"] for l in lines] == [0, 1, 2, 3]


def test_record_without_resume_starts_empty(tmp_path, monkeypatch):
    fx = tmp_path / "demo.jsonl"
    _run(fx, [("a", {})], monkeypatch, resume=False)
    live, _ = _run(fx, [("b", {})], monkeypatch, resume=False)
    assert live.calls == ["b"] and [json.loads(l)["tool"] for l in fx.read_text().splitlines()] == ["b"]
