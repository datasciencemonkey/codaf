"""The main agent's server-built cards (moved out of the retired orchestrator, #257).

Every card is a custom-catalog A2UI v1.0 surface built through ``A2UIEngine`` (AGENTS.md
invariant 8): the outcome alert with its retry button, and the final card that appends the
blocks a part adds (the developer app's plan hand-off, ``codaf.llm.plan_handoff``).
"""

from __future__ import annotations

from typing import Any

from codaf.a2ui.engine import A2UIEngine, A2UIValidationError

# Reserved for server-built blocks: a model block with such an id is dropped from the final card
HANDOFF_ID_PREFIX = "handoff-"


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
