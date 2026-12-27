"""The agent's bounded tools: the shape they share, and ``render_surface`` (PartyFact spec §5.1).

``render_surface`` builds A2UI through the engine (AGENTS.md invariant 8). The developer app's
tools of this shape are in ``codaf.developer.agent.bounded``.

Every result is capped at ``MAX_TOOL_RESULT_BYTES`` and redacted of the turn's tokens, because an
upstream error can echo a bearer and tool output is stored in the session.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from agents import FunctionTool, RunContextWrapper

from codaf.a2ui.engine import ALLOWED_COMPONENTS, A2UIEngine, A2UIValidationError

MAX_TOOL_RESULT_BYTES = 8192
TRUNCATION_MARKER = "\n...[TRUNCATED]"
REDACTED = "[REDACTED]"


def cap_tool_result(raw: str, *, max_bytes: int = MAX_TOOL_RESULT_BYTES) -> str:
    """Cap tool result UTF-8 payload to max_bytes with an explicit truncation marker (#73)."""
    encoded = raw.encode("utf-8")
    if len(encoded) <= max_bytes:
        return raw
    marker_bytes = TRUNCATION_MARKER.encode("utf-8")
    budget = max(0, max_bytes - len(marker_bytes))
    trimmed = encoded[:budget].decode("utf-8", errors="ignore")
    return trimmed + TRUNCATION_MARKER


def redact(text: str, secrets: tuple[str, ...]) -> str:
    """Remove the turn's credentials from anything handed back to the model (and so stored)."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return text


def str_prop(description: str, title: str, default: str | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"description": description, "title": title, "type": "string"}
    if default is not None:
        prop = {"default": default, **prop}
    return prop


def object_schema(
    properties: dict[str, Any], required: list[str] | None = None
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "additionalProperties": False,
        "properties": properties,
        "type": "object",
    }
    if required:
        schema["required"] = required
    return schema


def text_tool(
    name: str,
    description: str,
    schema: dict[str, Any],
    fn: Callable[[dict[str, Any]], Awaitable[str]],
    secrets: tuple[str, ...],
) -> FunctionTool:
    async def _invoke(_ctx: RunContextWrapper[Any], raw_args: str) -> str:
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError as exc:
            return json.dumps({"error": f"Invalid tool arguments: {exc.msg}"})
        if not isinstance(args, dict):
            return json.dumps({"error": "Tool arguments must be a JSON object"})
        try:
            return redact(await fn(args), secrets)
        except Exception as exc:  # errors go back to the model, as they always did
            return redact(json.dumps({"error": str(exc)}), secrets)

    return FunctionTool(
        name=name,
        description=description,
        params_json_schema=schema,
        on_invoke_tool=_invoke,
        strict_json_schema=False,
    )


def build_render_tool(
    *, a2ui: A2UIEngine, mode: str, emitted: list[dict[str, Any]], secrets: tuple[str, ...] = ()
) -> FunctionTool:
    """``render_surface`` for one turn; ``emitted`` collects its cards."""
    repairs = {"count": 0}

    async def render_surface(args: dict[str, Any]) -> str:
        data_model_json = str(args.get("data_model_json") or "")
        try:
            blocks = json.loads(str(args["blocks_json"]))
            if not isinstance(blocks, list):
                raise A2UIValidationError("blocks_json must be a JSON array")
            data_model = json.loads(data_model_json) if data_model_json.strip() else None
            if data_model is not None and not isinstance(data_model, dict):
                raise A2UIValidationError("data_model_json must be a JSON object")
            env = a2ui.create_structured_surface(
                title=str(args["title"]), mode=mode, blocks=blocks, data_model=data_model
            )
        except (json.JSONDecodeError, A2UIValidationError) as exc:
            repairs["count"] += 1
            return json.dumps(
                {
                    "error": str(exc),
                    "repair_attempt": repairs["count"],
                    "max_repairs": 2,
                    "allowed_components": sorted(ALLOWED_COMPONENTS),
                }
            )
        emitted.append(env)
        return json.dumps({"surface_id": env["surface_id"], "envelope_seq": env["envelope_seq"]})

    return text_tool(
        "render_surface",
        "Render a schema-validated custom-catalog A2UI v1.0 surface to the Control Plane."
        "\n\nSupports all 18 catalog components (Table, Metric, CodeBlock, DiffPreview, "
        "Progress,\nAlert, Markdown, Badge, Form, Input, Select, CheckBox, Button, Row, "
        "Column, Card,\nText, Container) plus optional RFC 6901 `@path` bindings against "
        "data_model_json.",
        object_schema(
            {
                "title": str_prop("Card heading displayed to the user.", "Title"),
                "blocks_json": str_prop(
                    "JSON array of `{component, props, children?}` objects.", "Blocks Json"
                ),
                "data_model_json": str_prop(
                    'Optional JSON object bound via `{"@path": "/..."}` pointers.',
                    "Data Model Json",
                    "",
                ),
            },
            ["title", "blocks_json"],
        ),
        render_surface,
        secrets,
    )
