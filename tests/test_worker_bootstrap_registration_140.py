"""TDD (#140): ``codaf.execution.worker_bootstrap`` fills the ``prepare_worker`` slot."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import codaf.runtime as runtime
from codaf.execution.worker_bootstrap import (
    SandboxWorkerPreparer,
    build_prepare_worker,
    register_components,
)
from codaf.interfaces.components import SLOT_PREPARE_WORKER, ComponentContext
from codaf.interfaces.worker import PrepareWorker, require_prepare_worker


def _ctx() -> ComponentContext:
    return ComponentContext(
        settings=SimpleNamespace(),
        workspace_host="https://ws.example.com",
        pool=None,
        cred_store=None,
        owner_workspace_user="owner@example.com",
    )


def test_register_components_owns_only_the_prepare_worker_slot() -> None:
    reg = runtime.build_component_registry()
    register_components(reg)
    register_components(reg)  # same factory again is a no-op
    assert reg.factory_for(SLOT_PREPARE_WORKER) is build_prepare_worker
    others = ("broker", "sandbox_client", "target_resolver")
    assert [s for s in others if reg.is_overridden(s)] == []


def test_an_already_overridden_slot_keeps_its_factory() -> None:
    reg = runtime.build_component_registry()

    def mine(ctx: ComponentContext) -> None:
        return None

    reg.register(SLOT_PREPARE_WORKER, mine)
    register_components(reg)
    assert reg.factory_for(SLOT_PREPARE_WORKER) is mine


def test_factory_builds_a_preparer_from_the_app_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODAF_JUDGE_WAREHOUSE_ID", "abcdef0123456789")
    monkeypatch.setenv("CODAF_APP_SOURCE_PATH", "/Workspace/Apps/pf")
    built = runtime.build_component_registry()
    register_components(built)
    preparer = built.build(SLOT_PREPARE_WORKER, _ctx())
    assert isinstance(preparer, SandboxWorkerPreparer)
    assert isinstance(preparer, PrepareWorker)
    assert require_prepare_worker(preparer) is preparer
    assert preparer.settings.warehouse_id == "abcdef0123456789"
    assert preparer.settings.protected_paths == (
        "/Workspace/Apps/pf",
        "/Workspace/Users/owner@example.com/.bundle",
    )
