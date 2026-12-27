"""The developer app's part (#394)."""

from __future__ import annotations

import os

from codaf.api.path_a_app import create_path_a_app
from codaf.developer.agent.part import DeveloperAgent
from codaf.developer.agent.routing import AiDecideRouter
from codaf.developer.readouts import DeveloperReadouts
from codaf.developer.runtime import DeveloperRuntime
from codaf.github.public_repo import DEFAULT_GITHUB_HOST
from codaf.interfaces.components import ComponentContext
from codaf.part import Part


def build_agent(ctx: ComponentContext) -> DeveloperAgent:
    return DeveloperAgent(
        conn=ctx.pool,
        ticket_drafter=ctx.ticket_drafter,
        a2ui_engine=ctx.a2ui_engine,
        workspace_host=ctx.workspace_host,
        broker=ctx.broker,
        genie=ctx.genie,
        github_host=getattr(ctx.github_vault, "host", None) or DEFAULT_GITHUB_HOST,
        # #272: the route tie-breaker uses the workers' ai_decide warehouse (else discovery)
        router=AiDecideRouter(
            workspace_host=ctx.workspace_host,
            warehouse_id=os.environ.get("CODAF_JUDGE_WAREHOUSE_ID") or None,
        ),
    )


PART = Part(
    name="developer",
    agent=build_agent,
    runtime=DeveloperRuntime,
    providers=(
        "codaf.auth.secure_code",
        "codaf.execution.sandbox",
        "codaf.execution.worker_bootstrap",
        "codaf.publisher.run_publisher",
    ),
    path_a_app=create_path_a_app,
    readouts=DeveloperReadouts(),
)
