"""TDD tests for CoDAF settings validation (fail-closed) and core protocols."""

from __future__ import annotations

import pytest

from codaf.config import ConfigurationError, PeerPolicy, load_settings
from codaf.protocols import (
    CredentialBroker,
    FakeCredentialBroker,
    FakeLeaderLease,
    InMemoryWebAuthnStore,
    LeaderLease,
    WebAuthnCredential,
    WebAuthnCredentialStore,
)


def test_marketplace_env_boots_with_runtime_owner_binding_and_jwks_auto() -> None:
    """#189: app.yaml sets neither CODAF_OWNER_USER nor CODAF_JWKS_*; a DAB deploy's win."""
    app_yaml_env = {
        "DATABRICKS_HOST": "ws.cloud.databricks.com",
        "DATABRICKS_APP_NAME": "codaf",
        "DATABRICKS_APP_PORT": "8000",
        "DATABRICKS_APP_URL": "https://codaf-7474645105283837.aws.databricksapps.com",
        "CODAF_BUILD_VARIANT": "marketplace",
        "CODAF_PEER_POLICY": "allow_cidrs",
        "CODAF_ALLOWED_PEER_CIDRS": "127.0.0.1/32,::1/128",
    }
    cfg = load_settings(app_yaml_env)
    assert cfg.owner_user == ""  # bound at runtime by the creator's claim
    assert cfg.workspace_id == "7474645105283837"
    assert cfg.jwks_url == "https://ws.cloud.databricks.com/oidc/.well-known/oauth-authorization-server"
    assert cfg.jwks_issuer == "https://ws.cloud.databricks.com/oidc"
    assert cfg.jwks_audience == "7474645105283837"

    dab = load_settings(
        {
            **app_yaml_env,
            "CODAF_OWNER_USER": "5584783103064141",
            "CODAF_JWKS_URL": "https://ws.cloud.databricks.com/oidc/v1/keys",
            "CODAF_JWKS_ISSUER": "https://issuer.example/oidc",
            "CODAF_JWKS_AUDIENCE": "codaf",
        }
    )
    assert dab.owner_user == "5584783103064141@7474645105283837"
    assert dab.jwks_url == "https://ws.cloud.databricks.com/oidc/v1/keys"
    assert (dab.jwks_issuer, dab.jwks_audience) == ("https://issuer.example/oidc", "codaf")


def test_unconfigured_oauth_client_id_is_treated_as_absent() -> None:
    base = {"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "o"}
    cfg = load_settings({**base, "CODAF_OAUTH_CLIENT_ID": "unconfigured"})
    assert cfg.oauth_client_id is None and cfg.enable_offline_oauth is False


def test_dev_mode_refused_when_databricks_app_env_present() -> None:
    with pytest.raises(ConfigurationError, match="DATABRICKS_APP"):
        load_settings(
            {
                "CODAF_DEV_MODE": "true",
                "CODAF_OWNER_USER": "user-123",
                "DATABRICKS_APP_NAME": "codaf-prod",
            }
        )


def test_dev_mode_refused_when_databricks_app_port_present() -> None:
    with pytest.raises(ConfigurationError, match="DATABRICKS_APP"):
        load_settings(
            {
                "CODAF_DEV_MODE": "true",
                "CODAF_OWNER_USER": "user-123",
                "DATABRICKS_APP_PORT": "8000",
            }
        )


def test_prod_refuses_in_memory_webauthn_store_by_default() -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "user-123",
            "CODAF_APP_HOST": "codaf.example.databricksapps.com",
        }
    )
    assert settings.peer_policy is PeerPolicy.REJECT_LOCAL
    assert settings.build_variant == "marketplace"
    with pytest.raises(ConfigurationError, match="InMemoryWebAuthnStore"):
        settings.validate_webauthn_store(InMemoryWebAuthnStore())


def test_dev_mode_allows_in_memory_webauthn_store_and_defaults() -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "dev-owner",
        }
    )
    assert settings.dev_mode is True
    assert settings.owner_user == "dev-owner"
    settings.validate_webauthn_store(InMemoryWebAuthnStore())


def test_peer_policy_allow_cidrs_parses_networks() -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "user-123",
            "CODAF_APP_HOST": "codaf.example.databricksapps.com",
            "CODAF_PEER_POLICY": "allow_cidrs",
            "CODAF_ALLOWED_PEER_CIDRS": "10.0.0.0/8, 172.16.0.0/12",
        }
    )
    assert settings.peer_policy is PeerPolicy.ALLOW_CIDRS
    assert len(settings.allowed_peer_cidrs) == 2


async def test_fake_credential_broker_and_leader_lease_implement_protocols() -> None:
    broker = FakeCredentialBroker(token="tok-1", remaining_ttl_seconds=14400)
    assert isinstance(broker, CredentialBroker)
    assert await broker.get_access_token() == "tok-1"
    assert await broker.remaining_ttl_seconds() == 14400

    lease = FakeLeaderLease()
    assert isinstance(lease, LeaderLease)
    epoch = await lease.acquire(lock_key=0x434F44410001, holder="worker-1")
    assert epoch == 1
    assert await lease.is_alive() is True
    await lease.release()
    assert await lease.is_alive() is False


async def test_in_memory_webauthn_store_protocol_and_sign_count() -> None:
    store = InMemoryWebAuthnStore()
    assert isinstance(store, WebAuthnCredentialStore)
    assert await store.list_credentials("owner-1") == []
    cred = WebAuthnCredential(
        cred_id="cred-1",
        owner_user="owner-1",
        public_key_pem=b"pem",
        sign_count=0,
    )
    await store.save_credential(cred)
    loaded = await store.get_credential("cred-1")
    assert loaded is not None
    assert loaded.sign_count == 0
    await store.update_sign_count("cred-1", 5)
    updated = await store.get_credential("cred-1")
    assert updated is not None and updated.sign_count == 5
