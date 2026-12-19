"""TDD (#138): the secure-code module owns the ``broker`` slot (PartyFact spec §19 issue 4).

The factory builds ``DatabricksCredentialBroker(client_id="databricks-cli",
enable_offline_oauth=True, …)`` directly and never reads ``settings.oauth_client_id`` or
``settings.enable_offline_oauth``. The ``SECURE_CODE`` CredentialProvider never falls back to OBO.
"""

from __future__ import annotations

from typing import Any

import httpx
import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import codaf.auth.secure_code as secure_code
from codaf.auth.broker import DatabricksCredentialBroker
from codaf.auth.cred_store import EncryptedCredentialStore
from codaf.interfaces.components import (
    COMPONENT_PROVIDER_MODULES,
    SLOT_BROKER,
    ComponentContext,
    ComponentRegistry,
)
from codaf.interfaces.credentials import CredentialKind, CredentialUnavailableError
from codaf.runtime import build_component_registry
from secure_code_idp import SecureCodeIdP

HOST = "https://ws-138.cloud.databricks.com"


class _NoOAuthSettings:
    """Settings stand-in that fails loudly if the factory reads the old OAuth knobs."""

    def __getattr__(self, name: str) -> object:
        if name in {"oauth_client_id", "enable_offline_oauth", "oauth_scopes"}:
            raise AssertionError(f"secure-code broker factory must not read settings.{name}")
        raise AttributeError(name)


def _ctx(conn: object) -> ComponentContext:
    key = AESGCM.generate_key(bit_length=256)
    store = EncryptedCredentialStore(conn, active_key_id="k1", keys={"k1": key})  # type: ignore[arg-type]
    return ComponentContext(
        settings=_NoOAuthSettings(),
        workspace_host=HOST,
        pool=conn,
        cred_store=store,
        owner_workspace_user="owner@example.com",
    )


def test_module_is_the_listed_broker_provider() -> None:
    assert "codaf.auth.secure_code" in COMPONENT_PROVIDER_MODULES


def test_register_components_claims_only_the_broker_slot() -> None:
    registry: ComponentRegistry = build_component_registry()
    registry.load_providers(["codaf.auth.secure_code"])
    assert registry.is_overridden(SLOT_BROKER)
    assert registry.factory_for(SLOT_BROKER) is secure_code.build_secure_code_broker
    for slot in ("sandbox_client", "prepare_worker", "target_resolver"):
        assert not registry.is_overridden(slot)


async def test_factory_builds_the_secure_code_broker_without_reading_oauth_settings(
    db_conn: psycopg.AsyncConnection,
) -> None:
    registry = build_component_registry()
    secure_code.register_components(registry)
    broker = registry.build(SLOT_BROKER, _ctx(db_conn))

    assert type(broker) is DatabricksCredentialBroker
    assert broker._client_id == "databricks-cli"
    assert broker._enable_offline_oauth is True
    assert broker._credential_key == secure_code.SECURE_CODE_ROW_KEY == "secure_code_user"
    assert broker._token_endpoint == f"{HOST}/oidc/v1/token"
    assert broker._obo_available is True
    service = secure_code.sign_in_for(broker)
    assert service is not None and service.broker is broker
    assert (await service.status())["state"] == "signed_out"


async def test_credential_provider_is_secure_code_and_never_falls_back_to_obo(
    db_conn: psycopg.AsyncConnection,
) -> None:
    clock = {"t": 4_000_000.0}
    idp = SecureCodeIdP(HOST, clock=lambda: clock["t"])
    ctx = _ctx(db_conn)
    transport = httpx.MockTransport(idp)
    broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=ctx.cred_store,
        token_endpoint=f"{HOST}/oidc/v1/token",
        client_id=secure_code.SECURE_CODE_CLIENT_ID,
        credential_key=secure_code.SECURE_CODE_ROW_KEY,
        transport=transport,
        clock=lambda: clock["t"],
    )
    service = secure_code.SecureCodeSignIn(
        workspace_host=HOST, broker=broker, transport=transport, clock=lambda: clock["t"]
    )
    provider = secure_code.secure_code_credential_provider(broker)
    assert provider is service.credential_provider
    assert provider.kind is CredentialKind.SECURE_CODE

    assert await provider.is_available() is False
    with pytest.raises(CredentialUnavailableError):
        await provider.access_token()

    started = await service.start()
    await service.confirm(started["flow_id"], idp.confirmation_code_for(started["user_code"]))
    assert await provider.is_available() is True
    assert (await provider.access_token()).startswith("fake-sc-at-")
    assert await provider.remaining_ttl_seconds() == secure_code.SESSION_SECONDS

    clock["t"] += secure_code.SESSION_SECONDS + 1
    with pytest.raises(CredentialUnavailableError):
        await provider.access_token()


def test_provider_for_a_foreign_broker_is_none() -> None:
    assert secure_code.secure_code_credential_provider(object()) is None


async def test_real_bootstrap_wires_the_secure_code_broker_everywhere(
    pg_dsn: str, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import codaf.runtime as runtime
    from codaf.config import load_settings

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "owner-138@example.com",
            "CODAF_APP_HOST": "127.0.0.1:1",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
            "CODAF_ENABLE_TERMINAL": "false",
        }
    )
    async with runtime.bootstrap_runtime(
        settings, dsn=pg_dsn, workspace_host=HOST, cred_key="v1:test-key-138"
    ) as rt:
        assert rt.broker._credential_key == "secure_code_user"
        assert rt.broker._client_id == "databricks-cli"
        assert rt.broker._store is rt.cred_store
        assert rt.worker.broker is rt.broker and rt.genie._broker is rt.broker
        service = secure_code.sign_in_for(rt.broker)
        assert service is not None
        assert (await service.status())["state"] == "signed_out"
