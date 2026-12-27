"""The plan hand-off a developer turn's final card ends with (#106)."""

from __future__ import annotations

from typing import Any

from codaf.a2ui.engine import A2UIEngine
from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import FactoryRepo
from codaf.llm.plan_handoff import build_plan_handoff_blocks


async def plan_handoff_blocks(
    conn: DbTarget, a2ui: A2UIEngine, *, github_host: str, batch: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """The server-built ``Next step`` section for a turn whose last draft validated (#106).

    Reads the factory repo from Postgres only; never calls GitHub.
    """
    if not batch or not batch.get("drafts"):
        return []
    fid = str(batch["factory_id"])
    async with acquire_connection(conn) as db:
        factory = await FactoryRepo(db).get_factory(fid)
    repo = (factory or {}).get("config", {}).get("repo")
    return build_plan_handoff_blocks(
        repo=str(repo) if repo else None,
        drafts=list(batch["drafts"]),
        github_host=github_host,
        workspace_host=a2ui.workspace_host,
    )
