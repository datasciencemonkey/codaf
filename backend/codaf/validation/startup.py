"""Runs the background runner for as long as the app is up, in both builds (#377).

``ValidationRuntime`` has the steps that a part of the app goes through (``codaf.part``, #394), and
takes what core has ready: ``context`` (its ``pool`` and ``workspace_host``), ``lease_dsn`` and
``bearer``, the owner's newest sign-in.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from codaf.api import _validation_signals as signals
from codaf.interfaces.main_agent import DEFAULT_MAIN_AGENT_MODEL
from codaf.validation.handlers import make_handlers
from codaf.validation.runner import ValidationRunner


class ValidationRuntime:
    task_name = "codaf-validation-runner"

    def __init__(self, core: Any) -> None:
        self._core = core
        self.runner: ValidationRunner | None = None

    def build(self) -> None:
        context = self._core.context
        host = str(context.workspace_host)
        self.runner = ValidationRunner(
            context.pool,
            self._core.lease_dsn,
            make_handlers(
                context.pool,
                host=host if "://" in host else f"https://{host}",
                review_model=os.environ.get("CODAF_ORCHESTRATOR_MODEL") or DEFAULT_MAIN_AGENT_MODEL,
            ),
            on_change=signals.changed,
            bearer=self._core.bearer,
        )

    async def start(self) -> None:
        """Nothing is needed before the first request: ``run`` starts the runner."""

    def attach(self, main_app: Any, path_a_app: Any | None) -> None:
        main_app.state.validation_runner = self.runner  # what ``api/validations.py`` wakes

    async def run(self, stop: asyncio.Event) -> None:
        assert self.runner is not None
        await self.runner.start()
        try:
            await stop.wait()
        finally:
            await self.runner.stop()  # within its own 4.5 s

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.stop()
