"""TDD (#137): the component registry behind ``runtime.register_component`` (spec §18)."""

from __future__ import annotations

import importlib
import sys
import types
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from tests.fake_sandbox import InMemorySandboxClient

from codaf.editions import load_parts
from codaf.interfaces.components import (
    COMPONENT_PROVIDER_MODULES,
    COMPONENT_SLOTS,
    SLOT_BROKER,
    SLOT_PREPARE_WORKER,
    ComponentConflictError,
    ComponentContext,
    ComponentRegistry,
    ComponentTypeError,
)
from codaf.protocols import FakeCredentialBroker


def _ctx(**overrides: Any) -> ComponentContext:
    base: dict[str, Any] = {
        "settings": object(),
        "workspace_host": "https://ws.example.com",
        "pool": object(),
        "cred_store": object(),
        "owner_workspace_user": "owner",
    }
    base.update(overrides)
    return ComponentContext(**base)


def _defaults() -> dict[str, Any]:
    return {
        "broker": lambda ctx: FakeCredentialBroker(token="default"),
        "sandbox_client": lambda ctx: None,
        "prepare_worker": lambda ctx: None,
        "target_resolver": lambda ctx: (lambda name, cfg: None),
        "publisher": lambda ctx: None,
        "main_agent": lambda ctx: None,
    }


def test_slots_and_build_order_match_the_spec() -> None:
    # broker first (everything needs it); target_resolver consumes the two before it; the
    # publisher (#145), then the main agent (#182) that builds on everything before it.
    assert COMPONENT_SLOTS == (
        "broker",
        "sandbox_client",
        "prepare_worker",
        "target_resolver",
        "publisher",
        "main_agent",
    )


def _provider_modules(*, developer_mode: bool) -> tuple[str, ...]:
    """What ``bootstrap_runtime`` loads: each part's own, then core's."""
    parts = load_parts(SimpleNamespace(developer_mode=developer_mode))
    return (*(m for part in parts for m in part.providers), *COMPONENT_PROVIDER_MODULES)


def test_provider_modules_are_the_owning_issue_files() -> None:
    assert _provider_modules(developer_mode=False) == ("codaf.agentbricks",)
    assert _provider_modules(developer_mode=True) == (
        "codaf.auth.secure_code",  # issue 4 (#138): broker
        "codaf.execution.sandbox",  # issue 5 (#139): sandbox_client, target_resolver
        "codaf.execution.worker_bootstrap",  # issue 6 (#140): prepare_worker
        "codaf.publisher.run_publisher",  # #145: publisher
        "codaf.agentbricks",  # #182: main_agent
    )


def test_registry_requires_a_default_for_every_slot() -> None:
    partial = _defaults()
    del partial["prepare_worker"]
    with pytest.raises(ValueError, match="prepare_worker"):
        ComponentRegistry(partial)


def test_build_uses_the_default_until_a_factory_is_registered() -> None:
    reg = ComponentRegistry(_defaults())
    assert not reg.is_overridden("broker")
    assert reg.build("sandbox_client", _ctx()) is None

    fake = InMemorySandboxClient()
    reg.register("sandbox_client", lambda ctx: fake)
    assert reg.is_overridden("sandbox_client")
    assert reg.build("sandbox_client", _ctx()) is fake


def test_factories_receive_the_context() -> None:
    reg = ComponentRegistry(_defaults())
    seen: list[ComponentContext] = []
    reg.register("target_resolver", lambda ctx: seen.append(ctx) or (lambda n, c: None))
    broker = FakeCredentialBroker()
    ctx = replace(_ctx(), broker=broker)
    reg.build("target_resolver", ctx)
    assert seen == [ctx]
    assert seen[0].broker is broker


def test_unknown_slot_is_rejected() -> None:
    reg = ComponentRegistry(_defaults())
    with pytest.raises(KeyError, match="orchestrator"):
        reg.register("orchestrator", lambda ctx: None)
    with pytest.raises(KeyError):
        reg.build("nope", _ctx())


def test_one_owner_per_slot_re_registering_the_same_factory_is_a_no_op() -> None:
    reg = ComponentRegistry(_defaults())

    def factory(ctx: ComponentContext) -> None:
        return None

    reg.register("prepare_worker", factory)
    reg.register("prepare_worker", factory)
    with pytest.raises(ComponentConflictError, match="prepare_worker"):
        reg.register("prepare_worker", lambda ctx: None)


def test_non_callable_factory_is_rejected() -> None:
    reg = ComponentRegistry(_defaults())
    with pytest.raises(TypeError):
        reg.register("broker", object())  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "slot,bad",
    [
        ("broker", None),
        ("broker", object()),
        ("sandbox_client", object()),
        ("prepare_worker", "not callable"),
        ("target_resolver", None),
        ("publisher", object()),
        ("publisher", "not a publisher"),
        ("main_agent", object()),
    ],
)
def test_build_validates_what_each_slot_returns(slot: str, bad: object) -> None:
    reg = ComponentRegistry(_defaults())
    reg.register(slot, lambda ctx: bad)
    with pytest.raises(ComponentTypeError, match=slot):
        reg.build(slot, _ctx())


def test_load_providers_calls_register_components_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[ComponentRegistry] = []
    mod = types.ModuleType("codaf_test_provider_137")
    mod.register_components = lambda registry: calls.append(registry)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "codaf_test_provider_137", mod)

    reg = ComponentRegistry(_defaults())
    assert reg.load_providers(("codaf_test_provider_137",)) == ["codaf_test_provider_137"]
    assert reg.load_providers(("codaf_test_provider_137",)) == []
    assert calls == [reg]


def test_load_providers_skips_modules_that_do_not_exist_yet() -> None:
    reg = ComponentRegistry(_defaults())
    assert reg.load_providers(("codaf.does_not_exist_137",)) == []


def test_load_providers_skips_modules_without_a_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "codaf_test_nohook_137", types.ModuleType("x"))
    reg = ComponentRegistry(_defaults())
    assert reg.load_providers(("codaf_test_nohook_137",)) == []


def test_load_providers_surfaces_broken_imports_inside_a_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    (tmp_path / "codaf_test_broken_137.py").write_text("import codaf_missing_dependency_137\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    reg = ComponentRegistry(_defaults())
    with pytest.raises(ModuleNotFoundError, match="codaf_missing_dependency_137"):
        reg.load_providers(("codaf_test_broken_137",))


# The one slot-ownership table: each provider module, the slots it owns (slot -> factory name),
# and whether its hook leaves a slot someone (e.g. a test) already overrode alone.
SLOT_OWNERS = (
    ("codaf.auth.secure_code", {SLOT_BROKER: "build_secure_code_broker"}, False),
    (
        "codaf.execution.sandbox",
        {"sandbox_client": "build_sandbox_client", "target_resolver": "build_target_resolver"},
        True,
    ),
    ("codaf.execution.worker_bootstrap", {SLOT_PREPARE_WORKER: "build_prepare_worker"}, True),
    ("codaf.publisher.run_publisher", {"publisher": "build_run_publisher"}, True),
    ("codaf.agentbricks", {"main_agent": "build_main_agent"}, True),
)


def test_the_ownership_table_lists_every_provider_module_in_load_order() -> None:
    modules = _provider_modules(developer_mode=True)
    assert tuple(module for module, _, _ in SLOT_OWNERS) == modules
    reg = ComponentRegistry(_defaults())
    assert reg.load_providers(modules) == list(modules)
    assert all(reg.is_overridden(s) for s in COMPONENT_SLOTS)


@pytest.mark.parametrize(("module", "owned", "keeps_override"), SLOT_OWNERS)
def test_each_provider_module_owns_only_its_slots(
    module: str, owned: dict[str, str], keeps_override: bool
) -> None:
    mod = importlib.import_module(module)
    reg = ComponentRegistry(_defaults())
    assert reg.load_providers((module,)) == [module]
    assert {s for s in COMPONENT_SLOTS if reg.is_overridden(s)} == set(owned)
    for slot, factory_name in owned.items():
        assert reg.factory_for(slot) is getattr(mod, factory_name)
    mod.register_components(reg)  # the same factories again are a no-op
    assert {s for s in COMPONENT_SLOTS if reg.is_overridden(s)} == set(owned)
    assert all(reg.factory_for(slot) is getattr(mod, name) for slot, name in owned.items())

    if keeps_override:
        mine = ComponentRegistry(_defaults())

        def override(ctx: ComponentContext) -> None:
            return None

        for slot in owned:
            mine.register(slot, override)
        mod.register_components(mine)
        assert all(mine.factory_for(slot) is override for slot in owned)


def test_a_hook_that_fails_partway_is_retried_on_the_next_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[int] = []

    def flaky(registry: ComponentRegistry) -> None:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("provider bug")

    mod = types.ModuleType("codaf_test_flaky_137")
    mod.register_components = flaky  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "codaf_test_flaky_137", mod)
    reg = ComponentRegistry(_defaults())
    with pytest.raises(RuntimeError):
        reg.load_providers(("codaf_test_flaky_137",))
    assert reg.load_providers(("codaf_test_flaky_137",)) == ["codaf_test_flaky_137"]


def test_skipping_a_missing_provider_logs_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    reg = ComponentRegistry(_defaults())
    with caplog.at_level("WARNING", logger="codaf.interfaces.components"):
        reg.load_providers(("codaf.execution.worker_bootstrp",))
    assert "codaf.execution.worker_bootstrp" in caplog.text


def test_publisher_slot_accepts_none_or_an_object_with_publish_run() -> None:
    reg = ComponentRegistry(_defaults())
    assert reg.build("publisher", _ctx()) is None

    class _Pub:
        async def publish_run(self, **kwargs: Any) -> Any:
            return None

    pub = _Pub()
    reg.register("publisher", lambda ctx: pub)
    assert reg.build("publisher", _ctx()) is pub


def test_context_carries_the_github_vault_for_the_publisher() -> None:
    vault = object()
    assert _ctx().github_vault is None
    assert replace(_ctx(), github_vault=vault).github_vault is vault
