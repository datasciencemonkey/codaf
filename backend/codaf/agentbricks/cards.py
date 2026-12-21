"""The main agent's server-built cards (moved out of the retired orchestrator, #257).

Every card is a custom-catalog A2UI v1.0 surface built through ``A2UIEngine`` (AGENTS.md
invariant 8): the outcome alert with its retry button, and the final card that appends the
server-built plan hand-off (``codaf.llm.plan_handoff``) when a draft validated.
"""

from __future__ import annotations

from typing import Any

from codaf.a2ui.engine import A2UIEngine, A2UIValidationError
from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import FactoryRepo
from codaf.llm.plan_handoff import build_plan_handoff_blocks


def alert_envelope(
    a2ui: A2UIEngine,
    *,
    mode: str,
    title: str,
    alert_message: str,
    tone: str = "warning",
    body_markdown: str = "",
    retry_prompt: str | None = None,
) -> dict[str, Any]:
    """An ``Alert`` card, then the partial answer (if any), then a Retry Turn button."""
    blocks: list[dict[str, Any]] = [
        {
            "id": "outcome-alert",
            "component": "Alert",
            "props": {"tone": tone, "title": title, "message": alert_message},
        }
    ]
    if body_markdown.strip():
        blocks.append(
            {"id": "partial-md", "component": "Markdown", "props": {"text": body_markdown.strip()}}
        )
    if retry_prompt:
        blocks.append(
            {
                "id": "retry-btn",
                "component": "Button",
                "props": {
                    "label": "Retry Turn",
                    "onClick": {
                        "@call": "invoke_codaf_action",
                        "action": "run_genie_followup",
                        "payload": {"prompt": retry_prompt[:500]},
                    },
                },
            }
        )
    return a2ui.create_structured_surface(title=title, mode=mode, blocks=blocks)


def final_surface(
    a2ui: A2UIEngine,
    *,
    title: str | None,
    mode: str,
    blocks: list[dict[str, Any]],
    handoff: list[dict[str, Any]],
    data_model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Final card with the hand-off appended; a hand-off that fails validation is dropped.

    The planner card itself must still reach the owner even if the hand-off cannot render
    (for example a plan so large it would exceed the A2UI payload cap).
    """
    if handoff:
        try:
            return a2ui.create_structured_surface(
                title=title, mode=mode, blocks=[*blocks, *handoff], data_model=data_model
            )
        except A2UIValidationError:
            pass
    return a2ui.create_structured_surface(
        title=title, mode=mode, blocks=blocks, data_model=data_model
    )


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
