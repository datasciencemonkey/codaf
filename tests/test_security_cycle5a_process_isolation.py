"""TDD tests for Issue #37: child env isolation, prctl/UID gate, Marketplace default-off flags."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import httpx
import pytest

from codaf.app import create_main_app
from codaf.auth.databricks_oidc import ephemeral_cli_env
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.execution.in_app import InAppDisabledError, InAppWorktreeTarget
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.protocols import FakeCredentialBroker, FakeLeaderLease, InMemoryWebAuthnStore
from codaf.security.child_env import build_child_env

BASE_URL = "https://codaf.cloud.databricksapps.com"


def test_build_child_env_strips_all_process_secrets_and_credential_urls() -> None:
    dirty = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/home/app",
        "DATABRICKS_CLIENT_SECRET": "sp-secret",
        "DATABRICKS_TOKEN": "dapi-secret",
        "CODAF_CRED_KEY": "cred-secret",
        "CODAF_CSRF_SECRET": "csrf-secret",
        "GH_TOKEN": "gho-secret",
        "HTTPS_PROXY": "https://user:pass@proxy.internal:3128",
    }
    clean = build_child_env(dirty)
    assert clean["PATH"] == "/usr/local/bin:/usr/bin:/bin"
    assert clean["HOME"] == "/home/app"
    for forbidden in (
        "DATABRICKS_CLIENT_SECRET",
        "DATABRICKS_TOKEN",
        "CODAF_CRED_KEY",
        "CODAF_CSRF_SECRET",
        "GH_TOKEN",
        "HTTPS_PROXY",
    ):
        assert forbidden not in clean


def test_ephemeral_cli_env_uses_0600_config_file_without_token_in_environ() -> None:
    dirty = {
        "PATH": "/usr/bin:/bin",
        "DATABRICKS_CLIENT_SECRET": "sp-secret",
        "CODAF_CRED_KEY": "cred-secret",
        "CODAF_CSRF_SECRET": "csrf-secret",
        "GH_TOKEN": "gho-secret",
    }
    cfg_path: Path | None = None
    with ephemeral_cli_env(
        workspace_host="https://ws.cloud.databricks.com/",
        access_token="short-lived-token-123",
        base_env=dirty,
    ) as env:
        assert "DATABRICKS_TOKEN" not in env
        assert "DATABRICKS_CLIENT_SECRET" not in env
        assert "CODAF_CRED_KEY" not in env
        assert "CODAF_CSRF_SECRET" not in env
        assert "GH_TOKEN" not in env
        cfg_path = Path(env["DATABRICKS_CONFIG_FILE"])
        assert cfg_path.exists()
        assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(cfg_path.parent.stat().st_mode) == 0o700
        text = cfg_path.read_text(encoding="utf-8")
        assert "https://ws.cloud.databricks.com" in text
        assert "short-lived-token-123" in text

    assert cfg_path is not None and not cfg_path.exists()
    assert not cfg_path.parent.exists()


async def test_omnigent_supervisor_passes_scrubbed_child_env_to_spawned_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "top-secret-sp")
    monkeypatch.setenv("CODAF_CRED_KEY", "top-secret-cred")
    monkeypatch.setenv("CODAF_CSRF_SECRET", "top-secret-csrf")

    captured_env: dict[str, str] = {}

    class _FakeProc:
        returncode: int | None = None

        def terminate(self) -> None:
            self.returncode = 0

    def spawner(argv: list[str], env: dict[str, str] | None = None) -> _FakeProc:
        assert env is not None
        captured_env.update(env)
        return _FakeProc()

    sup = OmnigentHostSupervisor(
        enabled=True,
        server_url="https://ws.cloud.databricks.com/omnigent",
        lease=FakeLeaderLease(),
        broker=FakeCredentialBroker(),
        process_spawner=spawner,
    )
    await sup.start()
    assert "PATH" in captured_env
    assert "DATABRICKS_CLIENT_SECRET" not in captured_env
    assert "CODAF_CRED_KEY" not in captured_env
    assert "CODAF_CSRF_SECRET" not in captured_env
    await sup.stop()


async def test_marketplace_defaults_disable_pty_in_app_and_omnigent_and_gate_on_prctl(
    tmp_path: Path,
) -> None:
    mp_cfg = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_BUILD_VARIANT": "marketplace",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
        }
    )
    assert mp_cfg.enable_terminal is False
    assert mp_cfg.enable_in_app is False
    assert mp_cfg.enable_omnigent_host is False

    # InAppWorktreeTarget defaults to closed (B8) AND honors from_settings
    default_target = InAppWorktreeTarget(
        origin_repo_path=tmp_path,
        scratch_root=tmp_path / "scratch-default",
        broker=FakeCredentialBroker(),
    )
    with pytest.raises(InAppDisabledError, match="disabled"):
        await default_target.create(run_id="r0", factory_id="f1", base_sha="abc")

    target = InAppWorktreeTarget.from_settings(
        mp_cfg,
        origin_repo_path=tmp_path,
        scratch_root=tmp_path / "scratch",
        broker=FakeCredentialBroker(),
    )
    with pytest.raises(InAppDisabledError, match="disabled"):
        await target.create(run_id="r1", factory_id="f1", base_sha="abc")

    # Terminal endpoint returns 503 when disabled in Marketplace (even with dev_mode bypassed via
    # direct settings override test)
    dev_mp_disabled = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_BUILD_VARIANT": "marketplace",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_ENABLE_TERMINAL": "false",
        }
    )
    app_disabled = create_main_app(
        settings=dev_mp_disabled,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    csrf = issue_csrf_token(dev_mp_disabled.csrf_secret, "owner-42")
    hdrs = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_disabled, client=("203.0.113.5", 44444)),
        base_url="http://localhost:8000",
    ) as client:
        r_term = await client.post("/api/terminal/sessions", json={}, headers=hdrs)
        assert r_term.status_code == 503
        r_omni = await client.post("/api/omnigent/start", headers=hdrs)
        assert r_omni.status_code == 503

    # When opted-in, failing prctl / UID == 0 MUST fail closed with 503 on PTY & Omnigent
    opted_in = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_BUILD_VARIANT": "marketplace",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_ENABLE_TERMINAL": "true",
            "CODAF_ENABLE_OMNIGENT_HOST": "true",
        }
    )
    app_unhardened = create_main_app(
        settings=opted_in,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    app_unhardened.state.process_hardened = False
    app_unhardened.state.enforce_process_hardening = True
    app_unhardened.state.omnigent_supervisor = OmnigentHostSupervisor(
        enabled=True,
        server_url="https://ws.cloud.databricks.com/omnigent",
        lease=FakeLeaderLease(),
        broker=FakeCredentialBroker(),
    )
    csrf2 = issue_csrf_token(opted_in.csrf_secret, "owner-42")
    hdrs2 = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf2,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_unhardened, client=("203.0.113.5", 44444)),
        base_url="http://localhost:8000",
    ) as client:
        r_t2 = await client.post("/api/terminal/sessions", json={}, headers=hdrs2)
        assert r_t2.status_code == 503
        assert "isolation" in r_t2.json()["detail"].lower()
        r_o2 = await client.post("/api/omnigent/start", headers=hdrs2)
        assert r_o2.status_code == 503
        assert "isolation" in r_o2.json()["detail"].lower()

    assert os.getuid() >= 0
