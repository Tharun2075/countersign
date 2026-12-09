"""Environment-driven configuration (see SHARED-NAMES for the variable table)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    mode: str
    out: Path
    db_url: str
    quota_file: Path
    quota_phase: str | None
    llm: str
    crash_after: str | None
    fixtures: Path
    scenario: str
    llm_model_fast: str = "claude-haiku-5-5"
    llm_model_strong: str = "claude-sonnet-5-5"
    policy_stuff: bool = False  # bench arm B: whole policy text in every agent prompt, no memory


PHASE_CAPS: dict[str, dict[str, int]] = {
    # 2026-12-07: the approver-fix re-record may use the leftover dev (30) and bench (10)
    # turns and the whole reserve (150 turns, 100 searches); they moved into record, so the sum stays 680 turns.
    # 2026-12-07 re-record: record +50 (220 used + 264 planned + 16 slack), demo -50; sum still 680.
    # 2026-12-07: PR-0031 resume + rest needs 67 turns, <=63 searches (fake count) vs 125/60 left:
    # record searches +30 (sum 520 <= 950 lifetime-margin); turns unchanged, bench untouched.
    # bench (2026-12-07): bench has used its 80 turns; 2 seeds x 96-turn run cap -> bench
    # 80 -> 272 turns. LIFETIME is unchanged (phase sum 872 <= 950 lifetime-margin); runs only via quota/bench-seed1.sh.
    "dev": {"turns": 30, "searches": 40, "mem": 200, "datapacks": 0},
    "test": {"turns": 60, "searches": 40, "mem": 200, "datapacks": 0},
    "record": {"turns": 500, "searches": 240, "mem": 600, "datapacks": 1},
    "bench": {"turns": 272, "searches": 170, "mem": 300, "datapacks": 0},
    "demo": {"turns": 10, "searches": 30, "mem": 150, "datapacks": 0},
    "reserve": {"turns": 0, "searches": 0, "mem": 400, "datapacks": 1},
    # polsearch (2026-12-08): policy's own memory_search as gb-policy, recorded once into
    # fixtures/meko/policy-search.jsonl: <=60 searches, 0 turns; searches sum 520 -> 580 (<=950).
    "polsearch": {"turns": 0, "searches": 60, "mem": 0, "datapacks": 0},
}
LIFETIME = {"turns": 1000, "searches": 1000, "mem": 10000, "datapacks": 10}
SAFETY_MARGIN = 50


REPO = Path(__file__).resolve().parents[1]
LOCAL_QUOTA = Path(".quota/ledger.jsonl")  # fake/replay scratch only; live/record refuse it (quota.require_ledger)


def _env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines of a small env file (# comments, optional quotes); {} when missing."""
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        k, sep, v = line.strip().partition("=")
        if sep and k and not k.startswith("#"):
            out[k.strip().removeprefix("export ").strip()] = v.strip().strip("'\"")
    return out


def quota_path(env=None) -> Path:
    """The shared Meko quota ledger. Free quotas never reset, so every checkout and worktree must charge the
    same file. Order: GB_QUOTA_FILE, then $GB_HOME/quota/ledger.jsonl, then the same two keys in the config file
    outside the repo (GB_CONFIG_FILE, default ~/.config/countersign/env), then the repo's gitignored .env.local.
    Only when none is set does it fall back to the relative .quota/ledger.jsonl, which live/record refuse."""
    env = os.environ if env is None else env
    cfg_file = Path(env.get("GB_CONFIG_FILE") or Path.home() / ".config" / "countersign" / "env").expanduser()
    for src in (env, _env_file(cfg_file), _env_file(REPO / ".env.local")):
        if src.get("GB_QUOTA_FILE"):
            return Path(src["GB_QUOTA_FILE"]).expanduser()
        if src.get("GB_HOME"):
            return Path(src["GB_HOME"]).expanduser() / "quota" / "ledger.jsonl"
    return LOCAL_QUOTA


def load() -> Config:
    env = os.environ
    fixtures = Path(env.get("GB_FIXTURES", "fixtures/meko"))
    mode = env.get("MEKO_MODE") or ("replay" if (fixtures / "demo.jsonl").exists() else "fake")
    out = Path(env.get("GB_OUT", "out/"))
    return Config(
        mode=mode,
        out=out,
        db_url=env.get("GB_DB_URL", "sqlite:///out/ledger.db"),
        quota_file=quota_path(env),
        quota_phase=env.get("GB_QUOTA_PHASE") or None,
        llm=env.get("GB_LLM", "off"),
        crash_after=env.get("GB_CRASH_AFTER") or None,
        fixtures=fixtures,
        scenario=env.get("GB_SCENARIO", "demo"),
        llm_model_fast=env.get("GB_LLM_MODEL_FAST", "claude-haiku-5-5"),
        llm_model_strong=env.get("GB_LLM_MODEL_STRONG", "claude-sonnet-5-5"),
        policy_stuff=env.get("GB_POLICY_STUFF") == "1",
    )
