"""LLM wrapper for the agents (amendment 0b).

ask(agent, prompt, tools, *, model) -> {"json", "input_tokens", "output_tokens", "model"}

Modes (env GB_LLM, or configure()):
  off     no call; agents use template rationales built from the verifier's findings (CI default)
  replay  serve recorded responses from a JSONL fixture; no key, no network
  claude  live call through the anthropic SDK (structured output via a forced tool, temperature 0)
  record  live call, and append each response to the fixture so replay reproduces it byte-for-byte

Fixture line: {"agent","model","prompt_sha256","match","json","input_tokens","output_tokens"}.
Replay matches on agent + prompt_sha256 first, then agent + `match` (a substring of the prompt,
e.g. "PR-0019"), so hand-written fixtures (tests, forced disagreement) need no hash.
One prompt recorded twice (the bench sends PR-0005 with the same prompt in arms A and B and Claude answered
differently, 2026-12-07) replays in record order: the nth call gets the nth line, later calls the last one.
The key is read by the SDK from ANTHROPIC_API_KEY in the environment only.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("countersign.llm")

PROPOSALS = ("approve", "reject", "escalate", "none")
STATUSES = ("pass", "fail", "flag", "n/a")
SUBMIT_TOOL = "submit_assessment"
MAX_PICKS = 3
MAX_TOKENS = 2048   # 1024 cut 7 policy replies mid-rationale (stop_reason max_tokens)

_state: dict = {"mode": None, "fixture": None, "lines": None, "used": {}}


class LLMReplayMiss(Exception):
    pass


def configure(mode: str | None = None, fixture: str | Path | None = None) -> None:
    _state.update(mode=mode, fixture=Path(fixture) if fixture else None, lines=None, used={})


def mode() -> str:
    m = _state["mode"] or os.environ.get("GB_LLM")
    if not m and os.environ.get("MEKO_MODE", "replay") == "replay" and fixture_path().exists():
        m = "replay"                                # recorded Claude text replays with the Meko stream
    return (m or "off").lower()


def fixture_path() -> Path:
    if _state["fixture"]:
        return _state["fixture"]
    env = os.environ.get("GB_LLM_FIXTURE")
    if env:
        return Path(env)
    base = Path(os.environ.get("GB_FIXTURES") or "fixtures/meko")
    return base / f"llm-{os.environ.get('GB_SCENARIO') or 'demo'}.jsonl"


def prompt_sha(agent: str, model: str, prompt: str) -> str:
    return hashlib.sha256(f"{agent}\n{model}\n{prompt}".encode("utf-8")).hexdigest()


def output_schema(tools: list[dict]) -> dict:
    names = [t["name"] for t in tools]
    return {
        "type": "object",
        "properties": {
            "picks": {"type": "array", "maxItems": MAX_PICKS,
                      "items": {"type": "string", "enum": names} if names else {"type": "string"},
                      "description": "at most 3 resources you want read (kind:name)"},
            "findings": {"type": "array", "items": {
                "type": "object",
                "properties": {"clause": {"type": "string"},
                               "status": {"type": "string", "enum": list(STATUSES)},
                               "evidence_refs": {"type": "array", "items": {"type": "string"}}},
                "required": ["clause", "status", "evidence_refs"]}},
            "proposal": {"type": "string", "enum": list(PROPOSALS)},
            "rationale": {"type": "string", "description": "at most 60 words; describe patterns, never intent"},
        },
        "required": ["findings", "proposal", "rationale"],
    }


def _load_lines() -> list[dict]:
    if _state["lines"] is None:
        p = fixture_path()
        lines = []
        if p.exists():
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    lines.append(json.loads(ln))
        _state["lines"] = lines
        _state["used"] = {}
    return _state["lines"]


def _replay(agent: str, prompt: str, model: str) -> dict:
    sha = prompt_sha(agent, model, prompt)
    lines = [ln for ln in _load_lines() if ln.get("agent") == agent]
    same = [ln for ln in lines if ln.get("prompt_sha256") == sha]
    used = _state.setdefault("used", {})
    hit = same[min(used.get(sha, 0), len(same) - 1)] if same else None  # nth call of one prompt gets the nth answer
    used[sha] = used.get(sha, 0) + 1
    if hit is None:
        hit = next((ln for ln in lines if ln.get("match") and ln["match"] in prompt), None)
    if hit is None:
        raise LLMReplayMiss(f"no recorded LLM response for agent={agent} prompt_sha256={sha[:12]} in {fixture_path()}")
    return {"json": hit["json"], "input_tokens": int(hit.get("input_tokens", 0)),
            "output_tokens": int(hit.get("output_tokens", 0)), "model": hit.get("model") or model}


def _live(agent: str, prompt: str, tools: list[dict], model: str) -> dict:  # pragma: no cover - never in tests
    import anthropic  # MIT, optional extra `llm`

    client = anthropic.Anthropic()
    system_path = Path(__file__).parent / "agents" / "prompts" / f"{agent}.md"
    system = system_path.read_text(encoding="utf-8") if system_path.exists() else ""
    kw = dict(model=model, max_tokens=MAX_TOKENS, system=system,  # SDK 2.x has no temperature; replay fixtures give repeatability
              messages=[{"role": "user", "content": prompt}],
              tools=[{"name": SUBMIT_TOOL, "description": "Submit your assessment for this purchase request.",
                      "input_schema": output_schema(tools)}])
    try:
        resp = client.messages.create(**kw, tool_choice={"type": "tool", "name": SUBMIT_TOOL})
    except anthropic.BadRequestError as e:
        # claude-sonnet-5-5 refuses forced tool_choice (400, seen 2026-12-07); one retry on auto
        if "tool_choice" not in str(e):
            raise
        kw["messages"][0]["content"] = f"{prompt}\n\nAnswer only by calling the {SUBMIT_TOOL} tool."
        resp = client.messages.create(**kw, tool_choice={"type": "auto"})
    return _parse_response(agent, model, resp)


def _parse_response(agent: str, model: str, resp) -> dict:
    """Tool input of a reply. A reply cut at max_tokens is logged and flagged, never passed on silently."""
    block = next((b for b in resp.content if getattr(b, "type", "") == "tool_use"), None)
    if block is None:
        raise RuntimeError(f"{agent}: {model} answered without calling {SUBMIT_TOOL}. Fix: check prompts/{agent}.md")
    out = {"json": dict(block.input), "input_tokens": resp.usage.input_tokens,
           "output_tokens": resp.usage.output_tokens, "model": resp.model}
    if getattr(resp, "stop_reason", None) == "max_tokens":
        log.warning("%s: reply cut at max_tokens=%d (%d output tokens); rationale may be empty. "
                    "Fix: raise llm.MAX_TOKENS or shorten prompts/%s.md", agent, MAX_TOKENS, out["output_tokens"], agent)
        out["truncated"] = True
    return out


def _record(agent: str, prompt: str, model: str, out: dict) -> None:  # pragma: no cover
    m = re.search(r"PR-\d{4}", prompt)
    line = {"agent": agent, "model": out["model"], "prompt_sha256": prompt_sha(agent, model, prompt),
            "match": m.group(0) if m else None, "json": out["json"],
            "input_tokens": out["input_tokens"], "output_tokens": out["output_tokens"]}
    if out.get("truncated"):
        line["truncated"] = True
    p = fixture_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, sort_keys=True, ensure_ascii=False) + "\n")
    _state["lines"] = None


def ask(agent: str, prompt: str, tools: list[dict], *, model: str) -> dict:
    md = mode()
    if md == "off":
        return {"json": None, "input_tokens": 0, "output_tokens": 0, "model": None}
    if md in ("replay", "fake"):
        return _replay(agent, prompt, model)
    if md == "record" and os.environ.get("GB_RECORD_RESUME") == "1":
        sha = prompt_sha(agent, model, prompt)  # resumed record run: answers already recorded are reused as-is
        hit = next((ln for ln in _load_lines() if ln.get("agent") == agent and ln.get("prompt_sha256") == sha), None)
        if hit is not None:
            return {"json": hit["json"], "input_tokens": int(hit.get("input_tokens", 0)),
                    "output_tokens": int(hit.get("output_tokens", 0)), "model": hit.get("model") or model}
    if md in ("claude", "live", "record"):  # pragma: no cover
        out = _live(agent, prompt, tools, model)
        if md == "record":
            _record(agent, prompt, model, out)
        return out
    raise ValueError(f"GB_LLM={md!r}: use off|replay|claude|record")
