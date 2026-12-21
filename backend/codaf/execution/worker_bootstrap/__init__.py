"""Worker bootstrap and hardening: the ``prepare_worker`` provider (spec §9.0-§9.3, #140).

``bootstrap_runtime`` imports this package (it is listed in ``COMPONENT_PROVIDER_MODULES``) and
calls ``register_components``, which fills the ``prepare_worker`` slot with a
``SandboxWorkerPreparer``. Modules:

* ``preparer``: the bootstrap upload, ``nohup sudo`` start, sentinel poll, install
  verification, preflight and user launch file.
* ``script``: the root bootstrap script. ``files``: the fixed files it installs.
* ``preflight``: the five checks, run as ``sandbox-agent``.
* ``settings``: install-level settings (warehouse, judge model, protected paths, Lakebase host).
* ``hooks/``: the stdlib-only ``pf-guard`` (PreToolUse) and ``pf-judge`` (PostToolUse) scripts
  installed into the Sandbox.
"""

from __future__ import annotations

import os

from codaf.db.pool import acquire_connection
from codaf.execution.worker_bootstrap.preparer import SandboxWorkerPreparer
from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
from codaf.interfaces.components import (
    SLOT_PREPARE_WORKER,
    ComponentContext,
    ComponentRegistry,
)
from codaf.skills.archive import AddedSkill
from codaf.skills.store import builtin_skills_enabled_for_run, published_worker_skills

__all__ = ["SandboxWorkerPreparer", "WorkerGuardSettings", "build_prepare_worker",
           "register_components"]


def build_prepare_worker(ctx: ComponentContext) -> SandboxWorkerPreparer:
    """The ``prepare_worker`` slot factory: settings from the app env, no I/O."""
    settings = WorkerGuardSettings.from_env(
        os.environ, owner_workspace_user=ctx.owner_workspace_user
    )
    preparer = SandboxWorkerPreparer(settings)
    pool = ctx.pool
    if pool is not None:

        async def _added_skills() -> list[AddedSkill]:
            # #187: owner-approved skills published from the Skills view reach the next run
            async with acquire_connection(pool) as conn:
                return await published_worker_skills(conn)

        async def _builtin_skills_on(run_id: str) -> bool:
            # #280: the run owner's pack switch, read app-side (the Sandbox never reads Lakebase)
            async with acquire_connection(pool) as conn:
                return await builtin_skills_enabled_for_run(conn, run_id)

        preparer.added_skills = _added_skills
        preparer.builtin_skills_on = _builtin_skills_on
    return preparer


def register_components(registry: ComponentRegistry) -> None:
    """Own the ``prepare_worker`` slot. A slot someone already overrode (e.g. a test) keeps
    theirs, the same rule as ``codaf.execution.sandbox`` (#139)."""
    if not registry.is_overridden(SLOT_PREPARE_WORKER):
        registry.register(SLOT_PREPARE_WORKER, build_prepare_worker)
