"""One prompt recorded twice with different answers replays in record order (bench arms A and B, PR-0005)."""
import json

from countersign import llm


def test_same_prompt_twice_replays_in_record_order(tmp_path):
    sha = llm.prompt_sha("intake", "m", "same prompt")
    fx = tmp_path / "llm-bench.jsonl"
    rows = [{"agent": "intake", "model": "m", "prompt_sha256": sha, "match": None, "json": {"n": i},
             "input_tokens": 1, "output_tokens": 1} for i in (1, 2)]
    fx.write_text("".join(json.dumps(r) + "\n" for r in rows))
    llm.configure("replay", fx)
    try:
        got = [llm._replay("intake", "same prompt", "m")["json"]["n"] for _ in range(3)]
    finally:
        llm.configure(None, None)
    assert got == [1, 2, 2]
