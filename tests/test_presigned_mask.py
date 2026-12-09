"""The recorder masks presigned S3 forms and URLs before a fixture line is written (WP9)."""
import asyncio
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from countersign.meko import transport  # noqa: E402

KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
SIG = "f" * 64
UP = {"url": f"https://b.s3.amazonaws.com/k?X-Amz-Credential={KEY}%2F20261207&X-Amz-Signature={SIG}&keep=1",
      "key": "a/b/c.md",
      "fields": {"X-Amz-Credential": f"{KEY}/20261207/us-east-2/s3/aws4_request", "X-Amz-Signature": SIG,
                 "X-Amz-Algorithm": "AWS4-HMAC-SHA256", "policy": "eyJleHBpcmF0aW9uIjoi", "key": "a/b/c.md"}}


class _Live:
    async def send(self, tool, args):
        return json.loads(json.dumps(UP))


def test_record_writes_masked_presigned_form(tmp_path, monkeypatch):
    monkeypatch.delenv("GB_RECORD_RESUME", raising=False)
    transport.reset_streams()
    path = tmp_path / "rec.jsonl"
    rec = transport.RecordTransport(_Live(), path)
    got = asyncio.run(rec.send("knowledgebase_upload_document", {"filename": "c.md"}))
    assert got["fields"]["X-Amz-Signature"] == SIG  # the caller still gets the live form to POST
    text = path.read_text()
    assert KEY not in text and SIG not in text and "eyJleHBpcmF0aW9uIjoi" not in text
    line = json.loads(text)
    assert line["result"]["fields"]["key"] == "a/b/c.md" and line["result"]["key"] == "a/b/c.md"
    assert line["result"]["url"].endswith("X-Amz-Credential=<masked>&X-Amz-Signature=<masked>&keep=1")
    transport.reset_streams()


def test_committed_fixtures_hold_no_presigned_secrets():
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "meko")
    pat = re.compile(r'AKIA[0-9A-Z]{16}|X-Amz-Signature=[0-9a-f]|"X-Amz-(Signature|Credential)": "(?!<masked>)')
    for d, _, files in os.walk(root):
        for name in files:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                assert not pat.search(f.read()), os.path.join(d, name)
