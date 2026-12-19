"""TDD (#137): ``runtime.register_component`` hook; default slots reproduce pre-#137 wiring."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

import codaf.runtime as runtime
from codaf.auth.broker import DatabricksCredentialBroker
from codaf.config import load_settings
from codaf.execution.sandbox import (
    SandboxDispatcher,
    SandboxTarget,
    build_default_target_resolver,
)
from codaf.execution.sandbox_sdk import SdkSandboxClient
from codaf.execution.worker_bootstrap import SandboxWorkerPreparer
from codaf.interfaces.components import (
    COMPONENT_SLOTS,
    ComponentConflictError,
    ComponentContext,
    ComponentRegistry,
)
from codaf.interfaces.fake_sandbox import InMemorySandboxClient
from codaf.protocols import FakeCredentialBroker
from codaf.publisher.run_publisher import RunPublisher

WS = "https://ws-137.cloud.databricks.com"

_BROKER_ATTRS = (
    "_conn",
    "_store",
    "_token_endpoint",
    "_client_id",
    "_max_wall_clock_seconds",
    "_obo_available",
    "_enable_offline_oauth",
    "_transport",
    "_invalid_grant_backoff",
)


def _broker_fields(b: DatabricksCredentialBroker) -> dict[str, Any]:
    return {a: getattr(b, a) for a in _BROKER_ATTRS}


def _target_fields(t: SandboxTarget) -> dict[str, Any]:
    # #139: the CLI adapters are gone; the default resolver is the SDK dispatcher.
    return {
        "owner": t._owner,
        "idle": t.idle_timeout_seconds,
        "host": t._host,
        "client": (type(t._client), t._client._host, t._client._provider._broker),
        "credentials": (t._credentials.kind, t._credentials._broker),
        "prepare": t._prepare_slot,
    }


def _ctx(settings: Any, **overrides: Any) -> ComponentContext:
    base: dict[str, Any] = {
        "settings": settings,
        "workspace_host": WS,
        "pool": object(),
        "cred_store": object(),
        "owner_workspace_user": "owner-137@example.com",
    }
    base.update(overrides)
    return ComponentContext(**base)


# --- Default factories == the code they replaced ----------------------------------------------


@pytest.mark.parametrize(
    "settings",
    [
        SimpleNamespace(oauth_client_id=None, enable_offline_oauth=False),
        SimpleNamespace(oauth_client_id="custom-app-client", enable_offline_oauth=True),
    ],
)
def test_default_broker_factory_builds_the_same_broker_as_before(settings: Any) -> None:
    ctx = _ctx(settings)
    built = runtime.build_component_registry().build("broker", ctx)
    before = DatabricksCredentialBroker(
        conn=ctx.pool,
        cred_store=ctx.cred_store,
        token_endpoint=f"{WS}/oidc/v1/token",
        client_id=settings.oauth_client_id or "",
        obo_available=True,
        enable_offline_oauth=settings.enable_offline_oauth,
    )
    assert type(built) is DatabricksCredentialBroker
    assert _broker_fields(built) == _broker_fields(before)


@pytest.mark.parametrize("cfg", [{}, {"idle_timeout_minutes": 30}, {"idle_timeout_minutes": 99999}])
def test_default_target_resolver_factory_matches_build_default_target_resolver(
    cfg: dict[str, Any],
) -> None:
    broker = FakeCredentialBroker()
    ctx = _ctx(SimpleNamespace(), broker=broker)
    resolver = runtime.build_component_registry().build("target_resolver", ctx)
    before = build_default_target_resolver(
        workspace_host=WS, broker=broker, owner_workspace_user=ctx.owner_workspace_user
    )
    new_target, old_target = resolver("sandbox", cfg), before("sandbox", cfg)
    assert isinstance(new_target, SandboxTarget) and isinstance(old_target, SandboxTarget)
    assert _target_fields(new_target) == _target_fields(old_target)
    assert resolver("in_app", cfg) is None and before("in_app", cfg) is None


def test_default_sandbox_client_prepare_worker_and_publisher_slots_are_empty() -> None:
    reg = runtime.build_component_registry()
    ctx = _ctx(SimpleNamespace(), broker=FakeCredentialBroker())
    assert reg.build("sandbox_client", ctx) is None
    assert reg.build("prepare_worker", ctx) is None
    assert reg.build("publisher", ctx) is None
    assert reg.build("main_agent", ctx) is None


def test_module_registry_covers_every_slot_and_starts_unoverridden() -> None:
    reg = runtime.build_component_registry()
    assert isinstance(runtime.COMPONENTS, ComponentRegistry)
    assert not any(reg.is_overridden(s) for s in COMPONENT_SLOTS)


def test_register_component_targets_the_process_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fresh = runtime.build_component_registry()
    monkeypatch.setattr(runtime, "COMPONENTS", fresh)
    fake = InMemorySandboxClient()

    def factory(ctx: ComponentContext) -> InMemorySandboxClient:
        return fake

    runtime.register_component("sandbox_client", factory)
    assert fresh.build("sandbox_client", _ctx(SimpleNamespace())) is fake
    with pytest.raises(ComponentConflictError):
        runtime.register_component("sandbox_client", lambda ctx: None)


# --- bootstrap_runtime consults the slots ------------------------------------------------------


def _settings(tmp_path: Path) -> Any:
    return load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "owner-137@example.com",
            "CODAF_APP_HOST": "127.0.0.1:1",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
            "CODAF_ENABLE_TERMINAL": "false",
        }
    )


def _stub_secure_code_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """#138: ``codaf.auth.secure_code`` now registers the broker slot when bootstrap loads it.

    A test that registers its own broker first stubs that provider out, or the two owners
    conflict (``ComponentConflictError``), as the one-owner-per-slot rule intends.
    """
    import codaf.auth.secure_code as secure_code

    # Disable only the hook: other modules import names from codaf.auth.secure_code.
    monkeypatch.setattr(secure_code, "register_components", lambda registry: None)


async def _fresh_schema(pg_dsn: str) -> None:
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")


async def test_bootstrap_with_default_slots_wires_the_sdk_dispatcher(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # codaf.execution.sandbox (#139) owns sandbox_client/target_resolver and
    # codaf.execution.worker_bootstrap (#140) owns prepare_worker; the broker keeps its default.
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    await _fresh_schema(pg_dsn)
    async with runtime.bootstrap_runtime(
        _settings(tmp_path), dsn=pg_dsn, workspace_host=WS, cred_key="v1:test-key-137"
    ) as rt:
        assert type(rt.broker) is DatabricksCredentialBroker
        assert rt.broker._token_endpoint == f"{WS}/oidc/v1/token"
        assert rt.broker._store is rt.cred_store
        assert rt.genie._broker is rt.broker
        assert rt.worker.broker is rt.broker
        assert isinstance(rt.sandbox_client, SdkSandboxClient)
        assert rt.sandbox_client._provider._broker is rt.broker
        # #140: codaf.execution.worker_bootstrap fills the prepare_worker slot.
        assert isinstance(rt.prepare_worker, SandboxWorkerPreparer)
        resolver = rt.worker._target_resolver
        assert isinstance(resolver, SandboxDispatcher)
        assert resolver.client is rt.sandbox_client
        assert resolver.prepare_worker is rt.prepare_worker
        target = resolver("sandbox", {})
        assert isinstance(target, SandboxTarget)
        assert target._owner == "owner-137@example.com"
        assert target._credentials._broker is rt.broker
        # #145: codaf.publisher.run_publisher fills the publisher slot over the token vault.
        assert isinstance(rt.worker._publisher, RunPublisher)
        assert rt.worker._publisher.vault is rt.github_vault
    assert rt.sandbox_client.closed


async def test_bootstrap_builds_registered_slots_in_order_with_context(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    _stub_secure_code_provider(monkeypatch)
    broker = FakeCredentialBroker(token="slot-broker")
    client = InMemorySandboxClient()

    async def prepare(sandbox_client: Any, attempt: Any) -> Any:
        raise AssertionError("not called at boot")

    seen: dict[str, ComponentContext] = {}

    def resolver(name: str, cfg: dict[str, Any]) -> None:
        return None

    def target_factory(ctx: ComponentContext) -> Any:
        seen["ctx"] = ctx
        return resolver

    runtime.register_component("broker", lambda ctx: broker)
    runtime.register_component("sandbox_client", lambda ctx: client)
    runtime.register_component("prepare_worker", lambda ctx: prepare)
    runtime.register_component("target_resolver", target_factory)
    publisher = SimpleNamespace(publish_run=lambda **kw: None)
    publisher_ctx: dict[str, ComponentContext] = {}

    def publisher_factory(ctx: ComponentContext) -> Any:
        publisher_ctx["ctx"] = ctx
        return publisher

    runtime.register_component("publisher", publisher_factory)

    await _fresh_schema(pg_dsn)
    async with runtime.bootstrap_runtime(
        _settings(tmp_path), dsn=pg_dsn, workspace_host=WS, cred_key="v1:test-key-137"
    ) as rt:
        assert rt.broker is broker
        assert rt.sandbox_client is client
        assert rt.prepare_worker is prepare
        assert rt.worker._target_resolver is resolver
        ctx = seen["ctx"]
        assert ctx.broker is broker
        assert ctx.sandbox_client is client
        assert ctx.prepare_worker is prepare
        assert ctx.pool is rt.pool and ctx.cred_store is rt.cred_store
        assert ctx.workspace_host == WS
        assert ctx.owner_workspace_user == "owner-137@example.com"
        assert client.closed is False
        assert rt.worker._publisher is publisher
        assert publisher_ctx["ctx"].github_vault is rt.github_vault
        assert publisher_ctx["ctx"].broker is broker
    assert client.closed is True  # runtime shutdown closes the registered SandboxClient


async def test_broker_override_still_wins_over_the_broker_slot(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    _stub_secure_code_provider(monkeypatch)
    runtime.register_component("broker", lambda ctx: FakeCredentialBroker(token="slot"))
    override = FakeCredentialBroker(token="override")
    await _fresh_schema(pg_dsn)
    async with runtime.bootstrap_runtime(
        _settings(tmp_path),
        dsn=pg_dsn,
        workspace_host=WS,
        cred_key="v1:test-key-137",
        broker_override=override,
    ) as rt:
        assert rt.broker is override


async def test_bootstrap_loads_provider_modules_so_issue_files_register_themselves(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    provider_broker = FakeCredentialBroker(token="secure-code-provider")
    mod = types.ModuleType("codaf.auth.secure_code")

    def register_components(registry: ComponentRegistry) -> None:
        registry.register("broker", lambda ctx: provider_broker)

    mod.register_components = register_components  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "codaf.auth.secure_code", mod)

    await _fresh_schema(pg_dsn)
    async with runtime.bootstrap_runtime(
        _settings(tmp_path), dsn=pg_dsn, workspace_host=WS, cred_key="v1:test-key-137"
    ) as rt:
        assert rt.broker is provider_broker


async def test_bootstrap_surfaces_a_provider_factory_that_breaks_its_slot_contract(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codaf.interfaces.components import ComponentTypeError

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    runtime.register_component("sandbox_client", lambda ctx: object())
    await _fresh_schema(pg_dsn)
    with pytest.raises(ComponentTypeError, match="sandbox_client"):
        async with runtime.bootstrap_runtime(
            _settings(tmp_path), dsn=pg_dsn, workspace_host=WS, cred_key="v1:test-key-137"
        ):
            pass
