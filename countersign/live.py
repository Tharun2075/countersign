"""WP8 live Meko operations: setup | record | smoke. The only module that spends real Meko quota.

Secrets come from the environment of the same command only (MEKO_API_KEY, ANTHROPIC_API_KEY, AMP_PW);
nothing here writes them anywhere. The ledger URL is built in memory and never logged.
"""
from __future__ import annotations

import asyncio
import csv
import dataclasses
import io
import json
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import quote
from countersign import recorded

ROOT = Path(__file__).resolve().parent.parent
SMOKE_PRS = ("PR-0005", "PR-0012", "PR-0019")


def _items(r) -> list[dict]:
    if isinstance(r, dict):
        for k in ("items", "datapacks", "results"):
            if isinstance(r.get(k), list):
                r = r[k]
                break
        else:
            return []
    return [x for x in r if isinstance(x, dict)] if isinstance(r, list) else []


def _id(d: dict, *keys) -> str | None:
    for k in keys + ("id",):
        if d.get(k):
            return str(d[k])
    return None


def _ids_path(cfg) -> Path:
    return Path(cfg.fixtures) / "ids.json"


def _load_ids(cfg) -> dict:
    p = _ids_path(cfg)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_ids(cfg, ids: dict) -> None:
    p = _ids_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ids, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _csv_md(path: Path, title: str) -> str:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith("#")]
    rows = list(csv.reader(io.StringIO("\n".join(lines))))
    head, body = rows[0], rows[1:]
    # One short paragraph per row: Meko indexed a 30 KB table-only doc into 0 chunks (state FAILED, 2026-12-07)
    out = [f"# {title}", "", "Synthetic data, fictional, generated for a demo.", ""]
    for r in body:
        out += [f"## {r[0]}", "", "; ".join(f"{h}: {c}" for h, c in zip(head, r) if c) + ".", ""]
    return "\n".join(out)


def setup_docs() -> list[tuple[str, str, bytes]]:
    """(datapack name, filename, bytes) for the three datapacks."""
    d = ROOT / "data"
    return [
        ("gb-policy", "procurement-policy.md", (d / "policy" / "procurement-policy.md").read_bytes()),
        ("gb-vendor-risk", "vendor-risk.md", (_csv_md(d / "vendors.csv", "Vendor register")
                                              + "\n" + _csv_md(d / "vendor_events.csv", "Vendor risk events")).encode()),
        ("gb-budget", "cost-centre-budgets.md", _csv_md(d / "cost_centres.csv", "Cost-centre budgets").encode()),
    ]


def _pick(items: list[dict], pred) -> dict | None:
    return next((x for x in items if pred(x)), items[0] if items else None)


async def _setup(cfg, m) -> dict:
    from countersign.meko import kb
    from countersign.orchestrator import DATAPACK_IDS

    conv = await m.session_conversation(recorded.SETUP_SESSION_TITLE)
    pol = DATAPACK_IDS["gb-policy"]
    a = {"datapack_id": pol, "conversation_id": conv}
    trace: dict = {"conversation_id": conv, "steps": []}
    budget = await m.call("amp_core_budget", a)
    trace["steps"].append({"tool": "amp_core_budget", "result": budget})
    cl = _pick(_items(await m.call("amp_cluster_list", a)), lambda x: str(x.get("state", "")).lower() == "ready")
    if cl is None:
        raise RuntimeError("no AMP cluster. Fix: create one in the Meko console for gb-policy, then re-run setup")
    cid = _id(cl, "cluster_id")
    br = _pick(_items(await m.call("amp_branch_list", {**a, "cluster_id": cid})), lambda x: x.get("name") == "main")
    bid = _id(br or {}, "branch_id")
    cp = _pick(_items(await m.call("amp_compute_list", {**a, "cluster_id": cid, "branch_id": bid})),
               lambda x: x.get("role") == "read_write" and x.get("address"))
    if cp is None or not cp.get("address"):
        raise RuntimeError("no AMP compute with an address. Fix: start the compute in the Meko console, then re-run")
    amp = {"cluster_id": cid, "branch_id": bid, "compute_id": _id(cp, "compute_id"), "address": cp["address"],
           "login_user": cp.get("login_user") or "admin", "database": os.environ.get("AMP_DB", "postgres")}
    trace["steps"] += [{"tool": "amp_cluster_list", "picked": cid}, {"tool": "amp_branch_list", "picked": bid},
                       {"tool": "amp_compute_list", "picked": amp["compute_id"], "address": amp["address"]}]

    have = {d.get("datapack_name") or d.get("name"): _id(d, "datapack_id") for d in
            _items(await m.call("datapack_list", {"query": "gb-", "conversation_id": conv}))}
    dps = {"gb-policy": pol, "gb-vendor-risk": DATAPACK_IDS["gb-vendor-risk"]}
    dps.update({k: v for k, v in have.items() if k in ("gb-policy", "gb-vendor-risk", "gb-budget") and v})
    if not dps.get("gb-budget"):
        r = await m.call("datapack_create", {"name": "gb-budget", "conversation_id": conv})
        dps["gb-budget"] = _id(r, "datapack_id") or _id(r.get("datapack") or {}, "datapack_id")
        trace["steps"].append({"tool": "datapack_create", "name": "gb-budget", "id": dps["gb-budget"]})
    trace["datapacks"] = dps
    trace["docs"] = []
    for dp, name, raw in setup_docs():
        key = await kb.put_doc(m, name, raw, dps[dp])
        trace["docs"].append({"datapack": dp, "filename": name, "bytes": len(raw), "key": key})
    trace["amp"] = amp
    return trace


def _pg_url(amp: dict, user: str, pw: str) -> str:
    host, _, port = amp["address"].rpartition(":")
    return f"postgresql://{quote(user, safe='')}:{quote(pw, safe='')}@{host}:{port}/{amp['database']}?sslmode=require"


def _seed_amp(amp: dict) -> dict:
    """Seed the AMP ledger over pg8000 + TLS pinned to the AMP server certificate (sslmode=require + pin,
    see db/seed.py _ssl_context). Tries the compute's login_user, then cloud_admin."""
    from countersign import db

    pw = os.environ.get("AMP_PW", "")
    if not pw:
        raise RuntimeError("AMP_PW is empty. Fix: AMP_PW=\"$(secret-get meko-contextcon-amp cloud_admin)\" make setup-live")
    last = None
    for user in dict.fromkeys([os.environ.get("AMP_USER") or amp["login_user"], "cloud_admin"]):
        try:
            conn = db.connect(_pg_url(amp, user, pw))
        except db._seed.PinError:
            raise  # wrong or missing certificate pin: no password was sent; trying another user would not help
        except Exception as e:  # noqa: BLE001 - message only, never the URL
            last = f"{user}: {type(e).__name__}"
            continue
        db.seed(conn)
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM purchase_requests")
        n = cur.fetchone()[0]
        conn.close()
        return {"user": user, "sslmode": "require", "purchase_requests": int(n)}
    raise RuntimeError(f"AMP login failed ({last}). Fix: check the AMP password in Bitwarden (meko-contextcon-amp)")


def setup(cfg) -> int:
    from countersign.meko.client import Meko

    os.environ["GB_ALLOW_ADMIN"] = "1"
    cfg = dataclasses.replace(cfg, mode="fake" if cfg.mode == "fake" else "live", scenario="setup")
    m = Meko(cfg)

    async def go():
        try:
            return await _setup(cfg, m)
        finally:
            await m.close()
    trace = asyncio.run(go())
    trace["db"] = {"skipped": "fake mode"} if cfg.mode == "fake" else _seed_amp(trace["amp"])
    ids = _load_ids(cfg)
    ids["datapacks"] = trace["datapacks"]
    ids["amp"] = trace["amp"]
    ids["setup_conversation"] = trace["conversation_id"]
    _save_ids(cfg, ids)
    tp = Path(cfg.fixtures) / "setup-trace.json"
    tp.write_text(json.dumps(trace, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(f"setup: datapacks={','.join(f'{k}={v}' for k, v in trace['datapacks'].items())}")
    print(f"setup: amp compute {trace['amp']['compute_id']} at {trace['amp']['address']} db={trace['db']}")
    print(f"setup: trace {tp}")
    return 0


def _card_ids(out: Path) -> dict:
    convs, arts = set(), set()
    for f in sorted((out / "cards").glob("PR-*.json")) if (out / "cards").exists() else []:
        k = json.loads(f.read_text(encoding="utf-8"))
        mk = k.get("meko") or {}
        if mk.get("conversation_id"):
            convs.add(mk["conversation_id"])
        if mk.get("artifact_key"):
            arts.add(mk["artifact_key"])
    mp = out / "meko-memory-ids.json"
    mems = sorted(json.loads(mp.read_text())) if mp.exists() else []
    lp = out / "learnings.json"   # MEKO-USE.md cites a KB document key, so ids.json must carry them
    rows = json.loads(lp.read_text(encoding="utf-8")).get("learnings", {}) if lp.exists() else {}
    kb_docs = sorted({r["kb_doc_id"] for r in rows.values() if r.get("kb_doc_id")})
    return {"conversations": sorted(convs), "artifacts": sorted(arts), "memories": mems, "kb_documents": kb_docs}


async def _check_traces(cfg, conv_ids: list[str]) -> dict:
    """conversation_get on each id through a plain live session, so the check is not in the fixture."""
    from countersign.meko.client import Meko, MekoError

    if cfg.mode == "fake":
        return {"checked": 0, "ok": 0, "skipped": "fake mode"}
    from countersign.orchestrator import datapack_id

    dp = datapack_id(cfg, "gb-policy")  # decision conversations: gb-policy, agent orchestrator (fresh session: no create-time binding)
    m = Meko(dataclasses.replace(cfg, mode="live", out=Path(cfg.out) / "trace-check"))
    ok, bad = 0, []
    try:
        for c in conv_ids:
            try:
                r = await m.call("conversation_get", {"conversation_id": c, "datapack_id": dp, "agent_id": "orchestrator"})
                ok += 1 if (r.get("id") or r.get("conversation_id") or r.get("title")) else 0
            except MekoError as e:
                bad.append(f"{c}: {e}")
    finally:
        await m.close()
    return {"checked": len(conv_ids), "ok": ok, "failed": bad}


def record(cfg, scenario: str) -> int:
    from countersign import demo

    if cfg.mode not in ("record", "fake"):
        cfg = dataclasses.replace(cfg, mode="record")
    os.environ["MEKO_MODE"] = cfg.mode
    os.environ["GB_SCENARIO"] = scenario
    fx = Path(cfg.fixtures)
    if scenario == "demo":
        if cfg.mode == "record" and os.environ.get("GB_LLM", "off") == "record" \
                and os.environ.get("GB_RECORD_RESUME") != "1":
            (fx / "llm-demo.jsonl").unlink(missing_ok=True)   # llm record appends
        rcfg = dataclasses.replace(cfg, scenario="demo")
        rc = demo.run_demo(rcfg)
        out = Path(rcfg.out)
    elif scenario == "bench-lite":
        from countersign import bench

        os.environ["GB_BENCH_LITE"] = "1"
        rcfg = dataclasses.replace(cfg, scenario="bench-lite", out=Path(cfg.out) / "bench-lite")
        shutil.rmtree(rcfg.out, ignore_errors=True)
        p = bench.run_bench(rcfg, runs=int(os.environ.get("GB_BENCH_RUNS", "1")))
        print(f"bench-lite: {p}")
        rc, out = 0, None
    else:
        print(f"unknown scenario {scenario!r}. Fix: --scenario demo|bench-lite", file=sys.stderr)
        return 2
    ids = _load_ids(cfg)
    got = _card_ids(out) if out else {"conversations": [], "artifacts": [], "memories": []}
    if out:
        got["trace_check"] = asyncio.run(_check_traces(cfg, got["conversations"]))
        print(f"trace ids: {got['trace_check'].get('ok')}/{len(got['conversations'])} conversation_get ok")
    ids.setdefault("record", {})[scenario] = got
    _save_ids(cfg, ids)
    return rc


def smoke(cfg) -> int:
    """Dev-phase smoke: three PRs through live Meko and the live model, own out dir, no fixture."""
    from countersign import card, db, orchestrator
    from countersign.meko.client import Meko

    out = Path(cfg.out) / "smoke"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    cfg = dataclasses.replace(cfg, mode="fake" if cfg.mode == "fake" else "live", scenario="smoke", out=out,
                              db_url=f"sqlite:///{out}/ledger.db")
    conn = db.connect(cfg.db_url)
    db.seed(conn)
    m = Meko(cfg)

    async def go():
        try:
            return [(await orchestrator.run_all(cfg, conn, m, pr=p))[0] for p in SMOKE_PRS]
        finally:
            await m.close()
    cards = asyncio.run(go())
    card.render_cards(out)
    fails = 0
    for k in cards:
        llm = k.get("llm") or {}
        props = k.get("agent_proposals") or []
        model_text = bool(llm.get("model")) and any(p.get("model") and p.get("rationale") for p in props)
        agree = (k.get("verifier") or {}).get("outcome") == k.get("outcome")
        print(f"{k['pr_id']} outcome={k.get('outcome')} verifier={(k.get('verifier') or {}).get('outcome')} "
              f"model={llm.get('model')} model_text={model_text} conv={(k.get('meko') or {}).get('conversation_id')}")
        fails += (not agree) + (os.environ.get("GB_LLM", "off") != "off" and not model_text)
    chk = asyncio.run(_check_traces(cfg, sorted({(k.get("meko") or {}).get("conversation_id") for k in cards} - {None})))
    print(f"smoke trace ids: {chk}")
    if chk.get("failed"):
        fails += 1
    return 1 if fails else 0


def main(cfg, action: str, scenario: str = "demo") -> int:
    if action == "setup":
        return setup(cfg)
    if action == "record":
        return record(cfg, scenario)
    if action == "smoke":
        return smoke(cfg)
    print(f"unknown live action {action!r}. Fix: setup | record | smoke", file=sys.stderr)
    return 2
