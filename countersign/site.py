"""Static viewer: reads out/ (cards, learnings, audit, bench) and writes out/site/. No server, no login, no external requests."""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parents[1]
SITE_SRC = ROOT / "site"
DATA = ROOT / "data"
FIXTURES = ROOT / "fixtures" / "meko"
TOKENS = ROOT / "brand-tokens" / "tokens.css"
CARD_SHA = FIXTURES / "demo-cards.sha256"
VERIFY_CMD = "python tools/verify_chain.py out/audit/chain.jsonl --cards out/cards"
CHIP = {"approve": "ok", "reject": "bad", "escalate": "warn"}
MEKO_HOW = (
    "How to open in Meko: sign in to the Meko portal, open Conversations, paste this ID "
    "(or call conversation_get with it)."
)


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _inr(n) -> str:
    """Indian digit grouping: 290000 -> 2,90,000."""
    try:
        s = str(int(n))
    except (TypeError, ValueError):
        return str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def _policy_lines() -> list[str]:
    p = DATA / "policy" / "procurement-policy.md"
    try:
        return p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def _policy_text(ref: str, lines: list[str]) -> str:
    m = re.search(r"#L(\d+)$", ref or "")
    if m and 0 < int(m.group(1)) <= len(lines):
        # policy file is markdown; cards show plain text ("**3.3** A request" -> "3.3 A request")
        return re.sub(r"(\*\*|__)(.+?)\1", r"\2", lines[int(m.group(1)) - 1]).strip()
    return ""


def _load_cards(out: Path) -> list[dict]:
    cards = []
    for p in sorted((out / "cards").glob("PR-*.json")):
        c = _load(p, None)
        if isinstance(c, dict) and c.get("pr_id"):
            c["_slug"] = p.name[: -len(".json")]
            cards.append(c)
    return cards


def _load_learnings(out: Path) -> list[dict]:
    """Learning records in SHARED-NAMES shape. Falls back to the data pack when out/learnings.json is absent."""
    raw = _load(out / "learnings.json", None)
    if isinstance(raw, dict):
        raw = raw.get("learnings", list(raw.values()))
    if isinstance(raw, list) and raw:
        return [x for x in raw if isinstance(x, dict) and x.get("learn_id")]
    pack = _load(DATA / "human_overrides.json", {})
    ovs = {o["override_id"]: o for o in pack.get("overrides", []) if o.get("creates_learning")}
    by_learn = {o["creates_learning"]: o for o in ovs.values()}
    res = []
    for lr in pack.get("learnings", []):
        ov = by_learn.get(lr["learning_id"], {})
        res.append({
            "learn_id": lr["learning_id"], "clause": lr.get("clause"), "source_override": ov.get("override_id"),
            "source_pr": lr.get("source_pr"), "decided_by": lr.get("author"), "created_at": lr.get("created_on"),
            "expires_at": lr.get("expires_on"), "status": lr.get("status"), "revoked_at": lr.get("revoked_on"),
            "revoked_reason": lr.get("revocation_reason"), "text": lr.get("scope"),
        })
    return res


def _override_for(lr: dict) -> dict:
    pack = _load(DATA / "human_overrides.json", {})
    for o in pack.get("overrides", []):
        if o.get("override_id") == lr.get("source_override"):
            return o
    return {}


def _record_date() -> str:
    """Day of the live Meko session behind the replay: the most common server created_at date in demo.jsonl."""
    try:
        text = (FIXTURES / "demo.jsonl").read_text(encoding="utf-8")
    except OSError:
        return ""
    days = Counter(re.findall(r'"created_at":\s*"(\d{4}-\d{2}-\d{2})T', text))
    return days.most_common(1)[0][0] if days else ""


def _banner(cards: list[dict]) -> str:
    modes = {(c.get("meko") or {}).get("mode") for c in cards}
    if modes == {"live-recorded"}:
        day = _record_date() or "an unknown date"
        return f"Recorded replay of a live Meko run on {day}; not a live agent service."
    return "Offline run with a fake Meko (MEKO_MODE=fake); not a live agent service."


def _ctx_common(depth: int) -> dict:
    return {"root": "../" * depth, "today": date.today().isoformat(), "meko_how": MEKO_HOW}


def _approver(card: dict) -> str:
    for p in card.get("agent_proposals") or []:
        if p.get("agent") == "approver":
            return p.get("proposal") or ""
    return ""


def build_site(out: Path) -> Path:
    out = Path(out)
    site = out / "site"
    if site.exists():
        shutil.rmtree(site)
    (site / "cards").mkdir(parents=True)
    (site / "learnings").mkdir()
    shutil.copytree(SITE_SRC / "assets", site / "assets")
    if TOKENS.exists():  # brand-kit output, copied byte for byte so brand-check accepts its GEN mark
        shutil.copy(TOKENS, site / "assets" / "tokens.css")
    if CARD_SHA.exists():  # golden hashes of the recorded cards, checked in the browser by site.js
        shutil.copy(CARD_SHA, site / "cards" / "demo-cards.sha256")

    env = Environment(loader=FileSystemLoader(str(SITE_SRC / "templates")),
                      autoescape=select_autoescape(["html", "j2"]), trim_blocks=True, lstrip_blocks=True)
    env.filters["inr"] = _inr
    env.globals["chip"] = lambda o: CHIP.get(o, "warn")

    cards = _load_cards(out)
    banner = _banner(cards)

    def render(rel: str, tpl: str, depth: int, **kw) -> None:
        (site / rel).write_text(env.get_template(tpl).render(**_ctx_common(depth), banner=banner, **kw),
                                encoding="utf-8")

    learnings = _load_learnings(out)
    lines = _policy_lines()
    by_slug = {c["_slug"]: c for c in cards}
    reopened_of = {}  # PR id -> slug of its newest reopened card
    for c in cards:
        if c["_slug"] != c["pr_id"]:
            reopened_of[c["pr_id"]] = c["_slug"]

    # cards
    for p in (out / "cards").glob("PR-*.json"):
        shutil.copy(p, site / "cards" / p.name)
    for c in cards:
        for st in c.get("steps", []):
            for f in st.get("findings", []):
                f["policy_line"] = _policy_text(f.get("text_ref", ""), lines)
        cited = []
        by_learn = {lr["learn_id"]: lr for lr in learnings}
        for lc in c.get("learnings_cited") or []:
            # learnings are written to Meko memory by the orchestrator agent (countersign/learn.py)
            author = (by_learn.get(lc["learn_id"]) or {}).get("agent_id") or "orchestrator"
            cited.append({**lc, "override": _override_for(lc), "author_agent": author})
        render(f"cards/{c['_slug']}.html", "card.html.j2", 1, card=c, cited=cited,
               reopened_slug=reopened_of.get(c["pr_id"]) if c["_slug"] == c["pr_id"] else None,
               original_slug=c["pr_id"] if c["_slug"] != c["pr_id"] else None,
               title=f"{c['pr_id']} decision card")

    # learnings
    cites: dict[str, list[dict]] = {}
    for c in cards:
        for lc in c.get("learnings_cited") or []:
            cites.setdefault(lc["learn_id"], []).append(c)
    for lr in learnings:
        citing = cites.get(lr["learn_id"], [])
        blast = []
        if lr.get("status") == "revoked":
            for c in citing:
                if c["_slug"] != c["pr_id"]:
                    continue  # reopened copies are shown through their original
                blast.append({"pr_id": c["pr_id"], "outcome": c.get("outcome"),
                              "reopened_slug": reopened_of.get(c["pr_id"]),
                              "reopened_outcome": (by_slug.get(reopened_of.get(c["pr_id"])) or {}).get("outcome")})
        render(f"learnings/{lr['learn_id']}.html", "learning.html.j2", 1, lr=lr, override=_override_for(lr),
               citing=[c for c in citing if c["_slug"] == c["pr_id"]], blast=blast,
               title=f"{lr['learn_id']} learning")

    # audit
    reports = sorted(out.glob("audit-*.md"))
    report_text = reports[-1].read_text(encoding="utf-8") if reports else ""
    head_file = out / "audit" / "HEAD"
    head = head_file.read_text(encoding="utf-8").strip() if head_file.exists() else ""
    render("audit.html", "audit.html.j2", 0, report=report_text, report_name=reports[-1].name if reports else "",
           head=head, verify_cmd=VERIFY_CMD, title="Audit")

    # metrics
    chart = out / "bench" / "chart.svg"
    summary = _load(out / "bench" / "summary.json", None)
    render("metrics.html", "metrics.html.j2", 0, chart=chart.read_text(encoding="utf-8") if chart.exists() else "",
           summary=summary, title="Metrics")

    # index
    rows = [c for c in cards if c["_slug"] == c["pr_id"]]
    for c in cards:
        c["_approver"] = _approver(c)
        c["_agrees"] = bool((c.get("verifier") or {}).get("agrees_with_approver"))
    start = by_slug.get("PR-0019")
    revoked = [lr for lr in learnings if lr.get("status") == "revoked"]
    render("index.html", "index.html.j2", 0, rows=rows, all_cards=cards, start=start, learnings=learnings,
           revoked=revoked, agree_n=sum(1 for c in cards if c["_agrees"]),
           reopened_of=reopened_of, counts={o: sum(1 for c in rows if c.get("outcome") == o)
                                            for o in ("approve", "reject", "escalate")},
           title="Countersign")
    return site
