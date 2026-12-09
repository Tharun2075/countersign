"""The recorder masks account emails and home paths before a fixture line is written; fictional data stays."""
import asyncio
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from countersign.meko import transport  # noqa: E402

OWNER = "some.owner" + "@" + "gmail.com"
OPS = "ops" + "@" + "corp.io"
RESULT = {"sessions": [{"user_id": "u1", "user_email_id": OWNER, "note": f"mail {OWNER} or " + OPS}],
          "rows": [{"email": "asha.rao@example.invalid"}, {"email": "x@amp.example.com"}],
          "from": "noreply@thatched.ai", "file": "/" + "Users/someone/work/a.md", "other": "see /" + "home/bob/x.txt now"}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Live:
    async def send(self, tool, args):
        return json.loads(json.dumps(RESULT))


def test_record_masks_emails_and_home_paths(tmp_path, monkeypatch):
    monkeypatch.delenv("GB_RECORD_RESUME", raising=False)
    transport.reset_streams()
    path = tmp_path / "rec.jsonl"
    rec = transport.RecordTransport(_Live(), path)
    got = asyncio.run(rec.send("memory_list_sessions", {"owner": OWNER}))
    assert got["sessions"][0]["user_email_id"] == OWNER  # the caller still gets the live response
    text = path.read_text()
    assert OWNER not in text and OPS not in text and "/" + "Users/" not in text and "/" + "home/" not in text
    line = json.loads(text)
    s = line["result"]["sessions"][0]
    assert s["user_email_id"] == "<masked-email>" and s["note"] == "mail <masked-email> or <masked-email>"
    assert line["args"]["owner"] == "<masked-email>"
    assert line["args_key"] == transport.args_key("memory_list_sessions", {"owner": OWNER})  # replay key unchanged
    assert [r["email"] for r in line["result"]["rows"]] == ["asha.rao@example.invalid", "x@amp.example.com"]
    assert line["result"]["from"] == "noreply@thatched.ai"
    assert line["result"]["file"] == "<path>" and line["result"]["other"] == "see <path> now"
    transport.reset_streams()


def test_committed_fixtures_hold_no_owner_email_or_home_path():
    for dirpath, _, files in os.walk(os.path.join(ROOT, "fixtures", "meko")):
        for f in files:
            name = os.path.join(dirpath, f)
            text = open(name, encoding="utf-8").read()
            assert not re.search(r"@gm(?:ail)\.|/(?:Users|home)/", text), name
            assert not re.search(r'"user_email_id": "[^<]', text), name
