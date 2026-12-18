"""TDD tests: PTY env wires the Databricks CLI to the metadata-service endpoint (#121)."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

from codaf.security.child_env import build_child_env
from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.terminal.bearer_source import Bearer, TerminalBearerSource
from codaf.terminal.env import build_safe_pty_env
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.ug_wiring import UgTerminalProvisioner, build_terminal_ug_env

WS_BARE = "dbc-env-121.cloud.databricks.com"
WS = f"https://{WS_BARE}"
MD_URL = "http://127.0.0.1:45678/per-boot-secret-path-segment-0123456789abcdef"
SECRET_HOST_ENV = {
    "DATABRICKS_CLIENT_ID": "sp-client-id",
    "DATABRICKS_CLIENT_SECRET": "sp-super-secret",
    "DATABRICKS_TOKEN": "dapi_raw_pat",
    "DATABRICKS_BEARER": "raw_bearer_in_host_env",
    "ANTHROPIC_API_KEY": "sk-ant-bad",
    "ANTHROPIC_AUTH_TOKEN": "bad-auth-tok",
    "DATABRICKS_AUTH_TYPE": "oauth-m2m",
    "DATABRICKS_METADATA_SERVICE_URL": "http://127.0.0.1:1/host-leak",
}


def test_pty_env_adds_metadata_service_auth_and_keeps_every_strip(tmp_path: Path) -> None:
    extra = build_terminal_ug_env(
        workspace_host=WS_BARE,
        bearer_socket=tmp_path / "bearer.sock",
        metadata_service_url=MD_URL,
        home_dir=tmp_path,
        python_executable=sys.executable,
    )
    clean = build_safe_pty_env({"PATH": "/usr/bin:/bin", **SECRET_HOST_ENV}, extra_safe=extra)

    assert clean["DATABRICKS_HOST"] == WS
    assert clean["DATABRICKS_AUTH_TYPE"] == "metadata-service"
    assert clean["DATABRICKS_METADATA_SERVICE_URL"] == MD_URL
    # ug keeps its own path (consistent bearer, same seam)
    assert "codaf.terminal.bearer_helper" in clean["DATABRICKS_BEARER_COMMAND"]
    for forbidden in (
        "DATABRICKS_CLIENT_ID",
        "DATABRICKS_CLIENT_SECRET",
        "DATABRICKS_TOKEN",
        "DATABRICKS_BEARER",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
    ):
        assert forbidden not in clean
    joined = "\n".join(clean.values())
    for secret in SECRET_HOST_ENV.values():
        assert secret not in joined


def test_no_metadata_service_means_no_cli_auth_override(tmp_path: Path) -> None:
    extra = build_terminal_ug_env(
        workspace_host=WS, bearer_socket=None, home_dir=tmp_path, python_executable=sys.executable
    )
    clean = build_safe_pty_env({"PATH": "/usr/bin", **SECRET_HOST_ENV}, extra_safe=extra)
    assert "DATABRICKS_AUTH_TYPE" not in clean
    assert "DATABRICKS_METADATA_SERVICE_URL" not in clean


def test_child_env_passes_only_the_non_secret_auth_type_through_extras() -> None:
    clean = build_child_env(
        {"PATH": "/bin", "DATABRICKS_AUTH_TYPE": "pat"},
        extra_safe={
            "DATABRICKS_AUTH_TYPE": "metadata-service",
            "MY_AUTH_TOKEN": "nope",
            "SOME_SECRET": "nope",
        },
    )
    assert clean["DATABRICKS_AUTH_TYPE"] == "metadata-service"
    assert "MY_AUTH_TOKEN" not in clean and "SOME_SECRET" not in clean
    # never inherited from the app's own environment
    assert "DATABRICKS_AUTH_TYPE" not in build_child_env({"DATABRICKS_AUTH_TYPE": "pat"})


def _provisioner(tmp_path: Path, seam: TerminalBearerSource | None) -> UgTerminalProvisioner:
    return UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=tmp_path,
        bearer_socket=tmp_path / "bearer.sock",
        metadata_service_url=MD_URL,
        bearer_source=seam,
        obo_cache=OboTokenCache(),
        search_path="/usr/bin:/bin",
    )


async def test_real_pty_env_has_cli_wiring_and_zero_token_material(tmp_path: Path) -> None:
    fake = "fake-obo-never-in-env-121"

    async def _source() -> Bearer | None:
        return Bearer(token=fake, expires_on=int(time.time()) + 300)

    prov = _provisioner(tmp_path, TerminalBearerSource(_source))
    mgr = PtySessionManager(extra_env_provider=prov.build_pty_env)
    info = await mgr.create_session()
    sess = mgr.get_session(info["session_id"])
    assert sess is not None
    try:
        os.write(sess.master_fd, b"env; echo __END_ENV__\n")
        buf = b""
        deadline = time.monotonic() + 10
        while b"__END_ENV__\r\n" not in buf.split(b"echo __END_ENV__", 1)[-1]:
            assert time.monotonic() < deadline, buf[-400:]
            try:
                buf += os.read(sess.master_fd, 65536)
            except BlockingIOError:
                await asyncio.sleep(0.02)
        out = buf.decode(errors="replace")
        assert "DATABRICKS_AUTH_TYPE=metadata-service" in out
        assert f"DATABRICKS_METADATA_SERVICE_URL={MD_URL}" in out
        assert f"DATABRICKS_HOST={WS}" in out
        assert fake not in out
        for key in ("DATABRICKS_TOKEN=", "DATABRICKS_BEARER=", "DATABRICKS_CLIENT_SECRET="):
            assert key not in out
        assert not list(tmp_path.rglob("*token*"))  # nothing written to disk either
    finally:
        await mgr.close_session(info["session_id"])


async def test_status_reports_obo_auth_mode_scopes_and_readiness(tmp_path: Path) -> None:
    bearer: list[Bearer] = []

    async def _source() -> Bearer | None:
        return bearer[0] if bearer else None

    seam = TerminalBearerSource(_source)
    prov = UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=tmp_path,
        metadata_service_url=MD_URL,
        bearer_source=seam,
        search_path="/nonexistent",
        bearer_probe=lambda: _has(seam),
    )
    status = await prov.status()
    assert status["auth"] == {
        "mode": "OBO",
        "cli_auth": "metadata-service",
        "scopes": ["model-serving", "ai-gateway", "unity-catalog", "genie", "files"],
        "ready": False,
        "paused": False,
        "origin": None,
        "conflict": None,
        "knob": None,  # no auth plugin -> OBO is the only mode (#122)
    }
    bearer.append(Bearer(token="t", expires_on=int(time.time()) + 60))
    status = await prov.status()
    assert status["auth"]["ready"] is True
    assert status["auth"]["origin"] == "obo"
    assert "t" not in {str(v) for v in status["auth"].values()}

    # No metadata-service endpoint (e.g. a bare provisioner): no auth indicator at all.
    bare = UgTerminalProvisioner(workspace_host=WS, home_dir=tmp_path, search_path="/x")
    assert (await bare.status())["auth"] is None


async def _has(seam: TerminalBearerSource) -> bool:
    return (await seam()) is not None


def test_pty_home_is_the_provisioner_home_so_cli_config_is_consistent(tmp_path: Path) -> None:
    # The CLI reads ~/.databrickscfg (a [__settings__] default_profile there outranks the env
    # wiring in CLI 1.31.0), so the PTY HOME must be the home CoDAF provisioned, never whatever
    # HOME the server process happened to inherit.
    extra = build_terminal_ug_env(
        workspace_host=WS, bearer_socket=None, metadata_service_url=MD_URL, home_dir=tmp_path
    )
    clean = build_safe_pty_env({"PATH": "/usr/bin", "HOME": "/somewhere/else"}, extra_safe=extra)
    assert clean["HOME"] == str(tmp_path)


async def test_status_flags_broker_origin_and_cli_profile_conflicts(tmp_path: Path) -> None:
    current: list[Bearer] = [Bearer(token="t", expires_on=int(time.time()) + 60, origin="broker")]

    async def _source() -> Bearer | None:
        return current[0] if current else None

    prov = UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=tmp_path,
        metadata_service_url=MD_URL,
        bearer_source=TerminalBearerSource(_source),
        search_path="/nonexistent",
    )
    auth = (await prov.status())["auth"]
    assert auth["ready"] is True and auth["origin"] == "broker"
    assert auth["scopes"] == []  # an offline broker token isn't limited to the OBO scopes
    assert auth["conflict"] is None

    # A CLI default_profile outranks the env wiring: surface it instead of claiming OBO.
    (tmp_path / ".databrickscfg").write_text(
        "[__settings__]\ndefault_profile = mine\n\n[mine]\nhost = https://x\ntoken = dapi-secret\n"
    )
    status = await prov.status()
    assert status["auth"]["conflict"] == "default_profile"
    assert "dapi-secret" not in repr(status)
    (tmp_path / ".databrickscfg").write_text("[DEFAULT]\nhost = https://x\n")
    assert (await prov.status())["auth"]["conflict"] is None


async def test_no_workspace_means_no_auth_indicator(tmp_path: Path) -> None:
    prov = UgTerminalProvisioner(
        workspace_host="", home_dir=tmp_path, metadata_service_url=MD_URL, search_path="/x"
    )
    assert (await prov.status())["auth"] is None


async def test_swapping_the_seam_retries_a_deferred_configure(tmp_path: Path) -> None:
    async def _none() -> Bearer | None:
        return None

    seam = TerminalBearerSource(_none)
    prov = UgTerminalProvisioner(
        workspace_host=WS, home_dir=tmp_path, metadata_service_url=MD_URL, bearer_source=seam
    )
    kicked: list[bool] = []
    prov.kick_if_pending = lambda: kicked.append(True)  # type: ignore[method-assign]
    seam.use(_none, mode="Other", scopes=())
    assert kicked == [True]
