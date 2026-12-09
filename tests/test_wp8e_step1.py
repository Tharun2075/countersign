"""wp8e step 1: the approver's findings resource is never cut, so a late failing clause stays visible."""
import asyncio
import json

from countersign.agents.base import fetch_resource


def _findings():
    fs = [{"agent": "policy", "clause": f"P-{i}", "result": "pass", "evidence": ["x" * 40]} for i in range(6)]
    fs.append({"agent": "vendor_risk", "clause": "VR-LATE", "result": "fail", "evidence": ["sanctions hit"]})
    return fs


class _Ctx:
    def all_findings(self):
        return _findings()


def test_digest_keeps_late_failing_clause():
    from countersign.agents.base import findings_digest
    d = findings_digest(_findings())
    assert "VR-LATE fail [sanctions hit]" in d["vendor_risk"]
    assert d["policy"].count("P-") == 6


def test_findings_resource_not_cut_at_200():
    snip = asyncio.run(fetch_resource(_Ctx(), "approver", "findings:*"))["snippet"]
    assert len(snip) > 200                       # the old jdump(...)[:200] would end here
    assert "VR-LATE fail" in snip                # and this clause would be lost
    assert json.loads(snip)["vendor_risk"].startswith("VR-LATE")
