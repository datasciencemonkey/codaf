"""TDD tests for CoDAF settings validation (fail-closed) and core protocols."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from codaf.config import ConfigurationError, PeerPolicy, load_settings
from codaf.protocols import (
    CredentialBroker,
    FakeCredentialBroker,
    FakeLeaderLease,
    LeaderLease,
)
from codaf.validation import record

REPO_ROOT = Path(__file__).resolve().parents[1]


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


def test_prod_defaults_reject_local_peers_and_marketplace_variant() -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "user-123",
            "CODAF_APP_HOST": "codaf.example.databricksapps.com",
        }
    )
    assert settings.peer_policy is PeerPolicy.REJECT_LOCAL
    assert settings.build_variant == "marketplace"


_LABS = {
    "CODAF_OWNER_USER": "user-123",
    "CODAF_APP_HOST": "codaf.example.databricksapps.com",
    "CODAF_BUILD_VARIANT": "dev",
    "CODAF_ENABLE_TERMINAL": "true",
    "CODAF_ENABLE_RUN_TERMINAL": "true",
    "CODAF_ENABLE_OMNIGENT_HOST": "true",
}


@pytest.mark.parametrize(
    ("raw", "on"),
    [(None, False), ("", False), ("treu", False), ("false", False), ("true", True)],
)
def test_developer_mode_is_off_unless_it_says_true_and_off_turns_its_features_off(
    raw: str | None, on: bool
) -> None:
    """#373: one switch. With it off, no developer feature's own flag survives."""
    settings = load_settings({**_LABS, **({} if raw is None else {"CODAF_DEVELOPER_MODE": raw})})
    assert settings.developer_mode is on
    features = (
        settings.enable_terminal, settings.enable_run_terminal, settings.enable_omnigent_host
    )
    assert features == (on, on, on)


def test_developer_mode_is_refused_on_a_marketplace_build() -> None:
    """#373: a Marketplace build refuses to start with it on; a developer's machine may."""
    env = {"CODAF_OWNER_USER": "u", "CODAF_APP_HOST": "h.example", "CODAF_DEVELOPER_MODE": "true"}
    for variant in ({}, {"CODAF_BUILD_VARIANT": "marketplace"}):
        with pytest.raises(ConfigurationError, match="CODAF_DEVELOPER_MODE"):
            load_settings({**env, **variant})
    assert load_settings({**env, "CODAF_DEV_MODE": "true"}).developer_mode is True


def test_a_deploys_validation_volumes_are_checked_at_boot() -> None:
    names = ("CODAF_VALIDATION_PRIVATE_VOLUME", "CODAF_VALIDATION_OUTBOX_VOLUME")
    # A bundle refuses an empty value, so its default is a word
    default = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text())
    app_env = default["resources"]["apps"]["codaf_app"]["config"]["env"]
    for name in names:
        (value,) = [e["value"] for e in app_env if e["name"] == name]
        unset = default["variables"][value.removeprefix("${var.").removesuffix("}")]["default"]
        for text in (unset, " "):
            empty = load_settings({"CODAF_DEV_MODE": "true", name: text})
            assert unset and empty.validation_private_volume is None
            assert empty.validation_outbox_volume is None
    cfg = load_settings({"CODAF_DEV_MODE": "true", names[0]: "/Volumes/Main/pf/Private"})
    assert (cfg.validation_private_volume, cfg.validation_outbox_volume) == (
        "/Volumes/main/pf/private", None,
    )
    for text in ("/Volumes/Main/p_f/a-1", "/Volumes/a/b", "/Volumes/a/b/c/", "/Volumes/a/b/c/d",
                 "/volumes/a/b/c", "/Volumes/a/../c", "/Volumes/a/b/c.d", "/Volumes/a/b/\u00e9"):
        parsed: list[str | None] = []
        for parse in (
            lambda t: load_settings(
                {"CODAF_DEV_MODE": "true", names[1]: t}
            ).validation_outbox_volume,
            record.parse_volume,
        ):
            try:
                parsed.append(parse(text))
            except (ConfigurationError, record.RecordError):
                parsed.append(None)
        assert parsed[0] == parsed[1], text
    for private, outbox in (
        ("/Volumes/main/pf", ""), ("/Volumes/main/pf/a/..", ""), ("", "main.pf.outbox"),
        ("/Volumes/main/pf/one", "/Volumes/Main/PF/One"),
    ):
        with pytest.raises(ConfigurationError, match="CODAF_VALIDATION"):
            load_settings({"CODAF_DEV_MODE": "true", names[0]: private, names[1]: outbox})


def test_the_run_terminal_is_refused_on_a_marketplace_build() -> None:
    """#348: on in labs (the dev build), refused at boot on a Marketplace build."""
    env = {
        "CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
        "CODAF_ENABLE_RUN_TERMINAL": "true",
    }
    assert load_settings({**env, "CODAF_BUILD_VARIANT": "dev"}).enable_run_terminal is True
    with pytest.raises(ConfigurationError, match="CODAF_ENABLE_RUN_TERMINAL"):
        load_settings(env)  # the build variant defaults to marketplace
    assert load_settings({"CODAF_DEV_MODE": "true"}).enable_run_terminal is False


def test_the_local_terminal_flag_is_reserved_and_refused() -> None:
    """#348: the app-container terminal is parked; its own flag cannot turn it on yet."""
    for variant in ("dev", "marketplace"):
        with pytest.raises(ConfigurationError, match="CODAF_ENABLE_LOCAL_TERMINAL"):
            load_settings({"CODAF_DEV_MODE": "true", "CODAF_BUILD_VARIANT": variant,
                           "CODAF_ENABLE_LOCAL_TERMINAL": "true"})
    load_settings({"CODAF_DEV_MODE": "true", "CODAF_ENABLE_LOCAL_TERMINAL": "false"})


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
