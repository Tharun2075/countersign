import json

from countersign.agents.base import Agent
from countersign.learn import APP, REVOKED_TAG, _policy_dp

POLICY_AGENT_ID = "gb-policy"   # the Meko agent_id policy searches as (orchestrator.agent_id("policy"))


def _learn_id(lr):
    return getattr(lr, "learn_id", None) or (lr.get("learn_id") if isinstance(lr, dict) else None)


class Policy(Agent):
    name = "policy"
    clauses = ("4.1", "4.2", "4.3", "4.4", "6.2", "6.3", "9.2", "10.2")
    tier = "strong"
    reads = ("sql:pr_lines", "sql:same_cost_centre_category_window", "sql:split_same_requester_vendor",
             "sql:duplicate_checks")

    async def act(self, ctx) -> dict:
        await self.memory_search(ctx)
        return await super().act(ctx)

    async def memory_search(self, ctx) -> list[dict]:
        """Policy runs its own Meko memory_search as gb-policy before it proposes: one search per decision that
        has active learnings (the orchestrator's context_search found them), in the gb-policy datapack the
        learnings were written to. A hit counts only with the same trust checks as learn.active_learnings
        (metadata app + learn_id, not revoked) and only when its id is the memory id we wrote for that learning
        (or one memory_add returned to us), so a look-alike memory from another run is never cited.
        ctx.policy_memory carries the hits; the step metadata and the card citation read it."""
        known = {}
        for lr in getattr(ctx, "learnings", None) or []:
            lid = _learn_id(lr)
            if lid:
                known[lid] = getattr(lr, "memory_id", None) or (lr.get("memory_id") if isinstance(lr, dict) else None)
        ctx.policy_memory = []
        if not known:
            return ctx.policy_memory
        ids = sorted(known)
        query = f"{ctx.pr_id} policy check: Learning {' '.join(ids)} override clause purchase approval policy"
        conv = getattr(ctx, "conversation_id", None)
        if not conv:            # Meko memory_search requires conversation_id
            return ctx.policy_memory
        args = {"query": query, "agent_id": POLICY_AGENT_ID, "conversation_id": conv,
                "datapack_id": _policy_dp(ctx.m), "limit": 10}
        try:
            res = await ctx.m.call("memory_search", args)
        except Exception:       # a failed or unrecorded search is never fatal for the step
            return ctx.policy_memory
        recorded = getattr(ctx.m, "recorded_ids", None) or set()
        best: dict[str, dict] = {}
        rows = res.get("results") if isinstance(res, dict) else res
        if isinstance(rows, dict):  # context_search-style buckets
            rows = rows.get("memory") or rows.get("memories") or []
        if isinstance(res, dict) and not rows:
            rows = res.get("memories") or []
        for h in rows or []:
            if not isinstance(h, dict) or not h.get("id"):
                continue
            meta = h.get("metadata") or {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except ValueError:
                    meta = {}
            lid = meta.get("learn_id") if isinstance(meta, dict) else None
            text = str(h.get("memory") or h.get("text") or "")
            if lid not in known or meta.get("app") != APP:
                continue
            if REVOKED_TAG in text or meta.get("status") == "revoked":
                continue
            if h["id"] != known[lid] and h["id"] not in recorded:
                continue
            if lid not in best or (h.get("score") or 0) > (best[lid].get("score") or 0):
                best[lid] = {"learn_id": lid, "memory_id": h["id"], "score": h.get("score"), "query": query,
                             "agent": self.name, "agent_id": POLICY_AGENT_ID, "tool": "memory_search"}
        ctx.policy_memory = [best[k] for k in sorted(best)]
        return ctx.policy_memory
