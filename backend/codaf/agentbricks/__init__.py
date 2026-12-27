"""Embedded Agent Bricks main agent (#182, PartyFact spec §5 and §5.1).

``AgentBricksMainAgent`` (``codaf.agentbricks.agent``) implements the ``MainAgent`` protocol on
the ``DurableAgentServer`` of ``databricks-agentbricks`` with the OpenAI Agents SDK, a pinned
``system.ai`` Claude model through Unity Gateway, and its runtime + session stores on the app's
Lakebase in the ``agentbricks`` schema (``codaf.agentbricks.store``). See
``project-knowhow/agentbricks-main-agent-182.md``.

This module is the ``main_agent`` slot provider: since #257 it is the only main agent, so the
slot always builds it. It stays import-light: the agent stack (Agents SDK, SQLAlchemy, AgentKit)
is imported only when the slot is built.
"""

from __future__ import annotations

import os
from typing import Any

from codaf.github.public_repo import DEFAULT_GITHUB_HOST
from codaf.interfaces.components import SLOT_MAIN_AGENT, ComponentContext, ComponentRegistry


def build_main_agent(ctx: ComponentContext) -> Any:
    """The ``main_agent`` slot: the embedded Agent Bricks agent."""
    if ctx.ticket_drafter is None or ctx.a2ui_engine is None:
        raise ValueError("main_agent needs ComponentContext.ticket_drafter and .a2ui_engine")
    from codaf.agentbricks.agent import AgentBricksMainAgent
    from codaf.agentbricks.routing import AiDecideRouter
    from codaf.agentbricks.store import build_engine

    pool = ctx.pool
    return AgentBricksMainAgent(
        conn=pool,
        ticket_drafter=ctx.ticket_drafter,
        a2ui_engine=ctx.a2ui_engine,
        workspace_host=ctx.workspace_host,
        broker=ctx.broker,
        genie=ctx.genie,
        github_host=getattr(ctx.github_vault, "host", None) or DEFAULT_GITHUB_HOST,
        # The same conninfo source as the codaf pool (app-SP OAuth refresher in production).
        engine=build_engine(pool.conninfo),
        model=ctx.ticket_drafter.model,
        # #257: optional; a refused turn reruns on this model (unset: it ends refused)
        refusal_fallback_model=os.environ.get("CODAF_REFUSAL_FALLBACK_MODEL"),
        # #272: the route tie-breaker uses the workers' ai_decide warehouse (else discovery)
        router=AiDecideRouter(
            workspace_host=ctx.workspace_host,
            warehouse_id=os.environ.get("CODAF_JUDGE_WAREHOUSE_ID") or None,
        ),
        developer_mode=ctx.settings.developer_mode,
    )


def register_components(registry: ComponentRegistry) -> None:
    if not registry.is_overridden(SLOT_MAIN_AGENT):
        registry.register(SLOT_MAIN_AGENT, build_main_agent)
