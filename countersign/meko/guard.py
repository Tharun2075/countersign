"""Tool allow-list for every Meko call (runs before quota and transport).

agent_id is not a security boundary on Meko (PITFALLS-meko.md), so this
module is the only place that decides which tools the product may call.
"""
from __future__ import annotations

import re


class DestructiveToolRefused(Exception):
    def __init__(self, tool: str, why: str) -> None:
        self.tool = tool
        super().__init__(f"{tool}: {why}")


DENY_ALWAYS: frozenset[str] = frozenset({
    "memory_delete_all", "conversation_delete", "datapack_delete", "project_delete",
    "knowledgebase_delete_document", "amp_cluster_create", "amp_cluster_delete",
    "amp_compute_create", "amp_compute_delete", "amp_compute_resize",
    "amp_branch_delete", "project_remove_datapack",
})

ADMIN_ONLY: frozenset[str] = frozenset({
    "datapack_create", "datapack_update", "knowledgebase_upload_document",
    "project_create", "amp_branch_create",
})


ALLOWED: frozenset[str] = frozenset({
    "conversation_create", "conversation_add_message", "conversation_get", "conversation_list",
    "context_search", "memory_add", "memory_search", "memory_update", "memory_promote",
    "memory_get_by_id", "memory_delete_by_id", "knowledgebase_document_status", "knowledgebase_search",
    "datapack_list", "datapack_search", "artifact_put", "artifact_get", "selflearning_shortfalls",
    "selflearning_query_log", "selflearning_status", "track_token_usage", "amp_cluster_get", "amp_core_budget",
    "amp_cluster_list", "amp_branch_list", "amp_compute_list",
})


class FirewallShapeRefused(Exception):
    def __init__(self, tool: str, msg: str) -> None:
        super().__init__(f"{tool}: {msg}")
        self.tool = tool


# Meko sits behind an AWS load balancer firewall that answers a bare HTTP 403 (the mcp SDK shows it as
# "Server returned an error response") to SQL-injection-looking bodies; the call still costs quota (recfix).
SQL_TEXT = re.compile(r"\bUNION\s+(?:ALL\s+)?SELECT\b|\bSELECT\s+[^;]{0,200}?\bFROM\s+\w")  # upper case only: prose like "select a vendor from" stays allowed


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def check_firewall_shape(tool: str, args: dict) -> None:
    for s in _strings(args or {}):
        m = SQL_TEXT.search(s)
        if m:
            raise FirewallShapeRefused(tool, f"payload holds SQL text {m.group(0)[:40]!r}; Meko's firewall answers 403 to it. "
                                             "Fix: send the query name and query_sha256 (agents.base.sql_read), never the SQL text")


def check(tool: str, args: dict, *, admin: bool, sweep_ids: set[str], recorded_ids: set[str] | None = None) -> None:
    if tool in DENY_ALWAYS:
        raise DestructiveToolRefused(tool, "never allowed. Fix: remove this call; Countersign never deletes or resizes Meko resources")
    if tool not in ALLOWED and tool not in ADMIN_ONLY:
        raise DestructiveToolRefused(tool, "not on the allow-list. Fix: add it to guard.ALLOWED after review")
    if tool in ADMIN_ONLY and not admin:
        raise DestructiveToolRefused(tool, "admin only. Fix: run it from setup with GB_ALLOW_ADMIN=1")
    if tool == "memory_delete_by_id":
        mid = (args or {}).get("memory_id")
        if not mid or mid not in sweep_ids:
            raise DestructiveToolRefused(
                tool, f"memory_id {mid!r} is not an expired learning of ours. Fix: delete only through the learnings sweep")
    if recorded_ids is not None and tool in ("memory_update", "memory_promote"):
        a = args or {}
        ids = [a["memory_id"]] if tool == "memory_update" else list(a.get("memory_ids") or [])
        bad = [i for i in ids if not i or i not in recorded_ids]
        if not ids or bad:
            raise DestructiveToolRefused(
                tool, f"memory ids {bad or ids!r} were not added by Countersign. Fix: change only memories this product recorded with memory_add")
