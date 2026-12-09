"""CLI entry: python -m countersign <cmd>. Unbuilt commands exit 2 with "not built: <cmd>"."""
from __future__ import annotations

import argparse
import os
import sys

# command -> help. A command without a handler below exits 2.
COMMANDS: dict[str, str] = {
    "run": "decide all PRs (or one with --pr) in date order",
    "cards": "re-render out/cards/*.md from JSON",
    "audit": "audit report from traces (--period YYYY-MM)",
    "resume": "resume a PR from its last checkpoint (--pr)",
    "learn": "turn an override into a learning (--override OV-0x)",
    "revoke": "revoke a learning, compute blast radius, reopen",
    "control": "counterfactual run without a learning",
    "probe-access": "cross-cost-centre access probe (T8)",
    "bench": "run both benchmark arms (--runs N)",
    "site": "build out/site",
    "demo": "full end-to-end demo",
    "quota": "print phase/lifetime quota table",
    "live": "live Meko operations: setup | record | smoke",
    "cold-read": "write N prompt files for cold-read tests",
    "pin-amp-cert": "pin the AMP server TLS certificate (SHA-256); sends no password",
    "amp-health": "SELECT 1 on the AMP writer through the pinned TLS (needs AMP_PW and the pin)",
    "verify": "check the audit chain and cards (same as tools/verify_chain.py)",
    "clean": "remove out/ (never .quota/)",
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="countersign", description="Countersign")
    sub = p.add_subparsers(dest="cmd", metavar="<cmd>")
    for name, text in COMMANDS.items():
        s = sub.add_parser(name, help=text, description=text)
        if name in ("run", "resume", "control"):
            s.add_argument("--pr")
        if name == "audit":
            s.add_argument("--period")
        if name == "learn":
            s.add_argument("--override")
        if name == "revoke":
            s.add_argument("--learning")
            s.add_argument("--reason")
            s.add_argument("--on")
        if name == "control":
            s.add_argument("--without")
        if name == "bench":
            # no default: a bare bench in record mode would spend ~800 turns
            s.add_argument("--runs", type=int)
            s.add_argument("--seed", type=int)
        if name == "cold-read":
            s.add_argument("--n", type=int, default=5)
        if name in ("pin-amp-cert", "amp-health"):
            s.add_argument("--address", help="host:port (default: amp.address in fixtures ids.json)")
        if name == "amp-health":
            s.add_argument("--user", default=os.environ.get("AMP_USER", "admin"))
            s.add_argument("--database", default=os.environ.get("AMP_DB", "postgres"))
        if name == "live":
            s.add_argument("action", choices=["setup", "record", "smoke"])
            s.add_argument("--scenario", default="demo")
    return p


def _clean() -> int:
    import shutil

    from countersign import config

    shutil.rmtree(config.load().out, ignore_errors=True)
    return 0


def _conn(cfg):
    """Open the ledger; seed it the first time (the schema is not re-applied on every command)."""
    from countersign import db

    conn = db.connect(cfg.db_url)
    cur = conn.cursor()
    try:
        cur.execute("SELECT 1 FROM purchase_requests LIMIT 1")
        if cur.fetchone() is None:
            raise LookupError
    except Exception:
        db.seed(conn)
    return conn


async def _with_meko(cfg, fn):
    from countersign.meko.client import meko

    m = meko(cfg)
    try:
        return await fn(m)
    finally:
        await m.close()


def _print_card(k: dict) -> None:
    cites = ",".join(f"{c.get('learn_id')}<-{c.get('source_override')}" for c in k.get("learnings_cited") or [])
    print(f"{k['pr_id']} {str(k.get('outcome', '')).upper()} clauses={','.join(k.get('deciding_clauses') or []) or '-'}"
          + (f" cites={cites}" if cites else ""))


def _dispatch(args) -> int:
    import asyncio
    from datetime import date
    from pathlib import Path

    from countersign import config, orchestrator

    cfg = config.load()
    run = asyncio.run
    if args.cmd == "run":
        (Path(cfg.out) / "fake-meko.json").unlink(missing_ok=True)   # a fresh run starts a fresh fake store
        conn = _conn(cfg)
        for k in run(_with_meko(cfg, lambda m: orchestrator.run_all(cfg, conn, m, pr=args.pr))):
            _print_card(k)
        return 0
    if args.cmd == "resume":
        if not args.pr:
            print("Fix: pass --pr PR-00NN", file=sys.stderr)
            return 2
        conn = _conn(cfg)
        _print_card(run(_with_meko(cfg, lambda m: orchestrator.resume(cfg, conn, m, args.pr))))
        return 0
    if args.cmd == "probe-access":
        conn = _conn(cfg)
        rc = run(_with_meko(cfg, lambda m: orchestrator.probe_access(cfg, conn, m)))
        print("probe-access: cross-cost-centre ask denied and recorded" if rc == 0 else "probe-access: NOT denied")
        return rc
    if args.cmd == "cards":
        from countersign import card

        return card.cmd_cards(cfg)
    if args.cmd == "audit":
        from countersign import audit

        return audit.cmd_audit(cfg, args.period or "2026-09")
    if args.cmd == "site":
        from countersign import site

        print(site.build_site(cfg.out))
        return 0
    if args.cmd == "quota":
        from countersign.meko import quota

        for row in quota.table(cfg):
            print(" ".join(f"{k}={v}" for k, v in row.items() if v is not None))
        return 0
    if args.cmd == "learn":
        from countersign import learn

        lr = run(_with_meko(cfg, lambda m: learn.apply_override(cfg, m, args.override)))
        print(f"{lr.learn_id} <- {lr.source_override} clause {lr.clause}")
        return 0
    if args.cmd == "revoke":
        from countersign import learn

        on = date.fromisoformat(args.on) if args.on else date.today()
        hit = run(_with_meko(cfg, lambda m: learn.revoke(cfg, m, args.learning, args.reason or "", on)))
        print(f"revoked {args.learning} on {on}; blast radius: {', '.join(hit) or 'none'}")
        return 0
    if args.cmd == "control":
        from countersign import learn

        conn = _conn(cfg)

        async def _control(m):
            asof = date.fromisoformat(str(orchestrator.hooks.build_facts(conn, args.pr, []).pr["submitted_at"])[:10])
            keep = [lr for lr in await learn.active_learnings(m, asof) if lr.learn_id != args.without]
            ccfg = __import__("dataclasses").replace(cfg, out=Path(cfg.out) / "control")
            return await orchestrator.decide_pr(ccfg, conn, m, args.pr, learnings=keep)
        k = run(_with_meko(cfg, _control))
        print(f"control without {args.without}: ", end="")
        _print_card(k)
        return 0
    if args.cmd == "demo":
        from countersign import demo

        return demo.run_demo(cfg)
    print(f"not built: {args.cmd}", file=sys.stderr)
    return 2


def _amp_address(address: str | None) -> str | None:
    import json
    from pathlib import Path

    from countersign import config

    if not address:
        ids = Path(config.load().fixtures) / "ids.json"
        address = (json.loads(ids.read_text(encoding="utf-8")) if ids.exists() else {}).get("amp", {}).get("address")
    return address if address and ":" in address else None


def _amp_health(address: str | None, user: str, database: str) -> int:
    """SELECT 1 on the AMP writer via pg8000 + pinned TLS (db/seed.py). No pin -> PinError, no password sent."""
    from countersign import live
    from countersign.db import _seed as seed

    address = _amp_address(address)
    if not address:
        print("no AMP address. Fix: pass --address host:port (from the runbook meko-contextcon-amp)", file=sys.stderr)
        return 2
    pw = os.environ.get("AMP_PW", "")
    if not pw:
        print("AMP_PW is empty. Fix: AMP_PW=\"$(secret-get meko-contextcon-amp cloud_admin)\" python -m countersign amp-health",
              file=sys.stderr)
        return 2
    try:
        conn = seed.pg8000_connect(live._pg_url({"address": address, "database": database}, user, pw))
    except seed.PinError as e:
        print(f"FAIL pin: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001 - type only, never the URL (it holds the password)
        print(f"FAIL connect {user}@{address}: {type(e).__name__}. Fix: check AMP_PW / --user, then the runbook",
              file=sys.stderr)
        return 1
    cur = conn.cursor()
    cur.execute("SELECT 1")
    ok = cur.fetchone()[0] == 1
    conn.close()
    print(f"{'OK' if ok else 'FAIL'} {user}@{address} pinned TLS SELECT 1")
    return 0 if ok else 1


def _pin_amp_cert(address: str | None) -> int:
    """Fetch the AMP server certificate after SSLRequest (no user, no password), print and pin its SHA-256."""
    import hashlib
    import json
    from pathlib import Path

    from countersign import config
    from countersign.db import _seed as seed

    if not address:
        ids = Path(config.load().fixtures) / "ids.json"
        address = (json.loads(ids.read_text(encoding="utf-8")) if ids.exists() else {}).get("amp", {}).get("address")
    if not address or ":" not in address:
        print("no AMP address. Fix: pass --address host:port (from the runbook meko-contextcon-amp)", file=sys.stderr)
        return 2
    host, _, port = address.rpartition(":")
    sha = hashlib.sha256(seed.fetch_server_cert(host, int(port))).hexdigest()
    path = seed.write_pin(host, int(port), sha)
    print(f"host {host}:{port}")
    print(f"sha256 {sha}")
    print(f"pinned in {path}. Check it once out of band: openssl s_client -starttls postgres -connect {host}:{port}"
          " </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256")
    return 0


LLM_MODES = ("off", "replay", "claude", "record")
MEKO_MODES = ("fake", "replay", "record", "live")


def check_env(env=None) -> str | None:
    """Refuse bad env at process start, before any setup or transport call. Returns the error or None."""
    from countersign.config import PHASE_CAPS, quota_path

    env = os.environ if env is None else env
    llm, mode = env.get("GB_LLM"), env.get("MEKO_MODE")
    if llm is not None and llm not in LLM_MODES:
        return f"GB_LLM={llm!r} is not valid. Fix: export GB_LLM=" + "|".join(LLM_MODES)
    if mode is not None and mode not in MEKO_MODES:
        return f"MEKO_MODE={mode!r} is not valid. Fix: export MEKO_MODE=" + "|".join(MEKO_MODES)
    if mode in ("record", "live"):
        phase = env.get("GB_QUOTA_PHASE")
        if phase not in PHASE_CAPS:
            return (f"MEKO_MODE={mode} needs GB_QUOTA_PHASE, got {phase!r}. "
                    "Fix: export GB_QUOTA_PHASE=" + "|".join(PHASE_CAPS))
        q = quota_path(env)
        if q is None or not q.is_absolute():
            return (f"MEKO_MODE={mode} needs an absolute GB_QUOTA_FILE, got {q!r}. "
                    "Fix: export GB_QUOTA_FILE=<abs path>/build/quota/ledger.jsonl")
    return None


def main(argv: list[str] | None = None) -> int:
    bad = check_env()
    if bad:
        print(f"countersign: {bad}", file=sys.stderr)
        return 2
    p = build_parser()
    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return 2
    if args.cmd == "clean":
        return _clean()
    if args.cmd == "verify":
        import importlib.util
        from pathlib import Path

        from countersign import config

        spec = importlib.util.spec_from_file_location("verify_chain", Path(__file__).resolve().parent.parent / "tools" / "verify_chain.py")
        verify_chain = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verify_chain)

        out = config.load().out
        return verify_chain.main([str(out / "audit" / "chain.jsonl"), "--cards", str(out / "cards")])
    if args.cmd == "pin-amp-cert":
        return _pin_amp_cert(args.address)
    if args.cmd == "amp-health":
        return _amp_health(args.address, args.user, args.database)
    if args.cmd == "live":
        from countersign import config, live

        return live.main(config.load(), args.action, args.scenario)
    if args.cmd == "bench":
        from countersign import bench, config

        try:
            if args.runs is None or args.seed is None or args.runs < 1:
                print("bench: --runs and --seed are required. Fix: make bench RUNS=<n> SEED=<first seed> "
                      "(each run costs real quota outside MEKO_MODE=fake|replay)", file=sys.stderr)
                return 2
            print(bench.run_bench(config.load(), runs=args.runs, seed=args.seed))
        except bench.NeedsWP3 as e:
            print(f"not built: {e}", file=sys.stderr)
            return 2
        return 0
    return _dispatch(args)

if __name__ == "__main__":
    sys.exit(main())
