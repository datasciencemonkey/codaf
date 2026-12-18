"""TDD: coding-agent setup failures map to friendly next actions; raw text only in logs (#128)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.terminal.tool_install import ToolInstallError
from codaf.terminal.ug_wiring import UgTerminalProvisioner

WS = "https://ws-128.cloud.databricks.com"
RAW_MARKERS = ("[Errno", "Traceback", "CERTIFICATE_VERIFY_FAILED", "ConnectError", "\n")


def _exe(path: Path, body: str = "#!/bin/sh\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class _Runner:
    def __init__(
        self,
        *,
        uv_missing: bool = False,
        uv_stderr: str = "",
        npm_stderr: str = "",
        configure_stderr: str = "",
    ):
        self.uv_missing = uv_missing
        self.uv_stderr = uv_stderr
        self.npm_stderr = npm_stderr
        self.configure_stderr = configure_stderr

    async def __call__(
        self, argv: list[str], env: dict[str, str], _timeout: float
    ) -> tuple[int, str, str]:
        name = Path(argv[0]).name
        if name == "uv":
            if self.uv_missing:
                raise FileNotFoundError(2, "No such file or directory", "uv")
            if self.uv_stderr:
                return (2, "", self.uv_stderr)
        if argv[-1] == "--version":
            return (0, "Databricks CLI v1.31.0" if name == "databricks" else "0.2.5", "")
        if name == "npm" and self.npm_stderr:
            return (1, "", self.npm_stderr)
        if len(argv) > 1 and argv[1] == "configure" and self.configure_stderr:
            return (1, "", self.configure_stderr)
        return (0, "", "")


def _prov(
    tmp_path: Path,
    runner: _Runner,
    *,
    ug: bool = True,
    cli: bool = True,
    npm: bool = False,
    cli_installer: Any = None,
    agent_fallbacks: Any = None,
) -> UgTerminalProvisioner:
    home = tmp_path / "home"
    sys_dir = tmp_path / "sys"
    sys_dir.mkdir(parents=True, exist_ok=True)
    if ug:
        _exe(home / ".local" / "bin" / "ug")
    if cli:
        _exe(sys_dir / "databricks")
    if npm:
        _exe(sys_dir / "npm")
    cache = OboTokenCache()
    cache.update("tok")
    return UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=home,
        obo_cache=cache,
        uv_bin="uv",
        search_path=str(sys_dir),
        runner=runner,
        cli_installer=cli_installer,
        agent_fallbacks=agent_fallbacks if agent_fallbacks is not None else {},
    )


def _fail_with(exc: BaseException) -> Any:
    async def _install(**_kwargs: Any) -> Path:
        raise exc

    return _install


def _chained(outer: Exception, inner: Exception) -> Exception:
    try:
        raise outer from inner
    except Exception as exc:  # noqa: BLE001 - build a real __cause__ chain
        return exc


async def _error(prov: UgTerminalProvisioner) -> str:
    with pytest.raises(RuntimeError):
        await prov.ensure_ready()
    st = await prov.status()
    assert st["phase"] == "error"
    err = st["error"]
    assert err and len(err) <= 160, err
    for marker in RAW_MARKERS:
        assert marker not in err, (marker, err)
    return err


async def test_missing_uv_names_the_fix(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    prov = _prov(tmp_path, _Runner(uv_missing=True), ug=False)
    err = await _error(prov)
    assert "uv isn't installed" in err and "Retry" in err
    assert "No such file or directory" in caplog.text  # raw errno text stays in the logs


async def test_missing_npm_and_failed_direct_download(tmp_path: Path) -> None:
    fallbacks = {
        "claude": _fail_with(ToolInstallError("Claude Code: unexpected release version")),
        "codex": _fail_with(ToolInstallError("Codex: release archive is missing bin/codex")),
    }
    err = await _error(_prov(tmp_path, _Runner(), agent_fallbacks=fallbacks))
    assert "npm" in err and "Node.js" in err
    assert "Claude Code and Codex" in err  # one line for both agents, not two run-ons


async def test_tls_interception_is_named(tmp_path: Path) -> None:
    tls = _chained(
        ToolInstallError("Download failed (ConnectError)"),
        httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
    )
    err = await _error(_prov(tmp_path, _Runner(), cli=False, cli_installer=_fail_with(tls)))
    assert err.startswith("Couldn't install the Databricks CLI")
    assert "TLS" in err and "trust store" in err and err.endswith("then Retry.")


async def test_network_failure_is_named(tmp_path: Path) -> None:
    net = _chained(
        ToolInstallError("Download failed (ConnectError)"),
        httpx.ConnectError("[Errno -2] Name or service not known"),
    )
    err = await _error(_prov(tmp_path, _Runner(), cli=False, cli_installer=_fail_with(net)))
    assert "network" in err.lower() and "Retry" in err


async def test_uv_network_stderr_is_classified(tmp_path: Path) -> None:
    stderr = (
        "error: Request failed after 3 retries\n  Caused by: dns error: failed to lookup address"
    )
    err = await _error(_prov(tmp_path, _Runner(uv_stderr=stderr), ug=False))
    assert err.startswith("Couldn't install the Unity Gateway CLI")
    assert "network" in err.lower()


async def test_npm_tls_stderr_is_classified(tmp_path: Path) -> None:
    stderr = "npm ERR! code SELF_SIGNED_CERT_IN_CHAIN\nnpm ERR! self-signed certificate in chain"
    tls = _chained(
        ToolInstallError("Download failed (ConnectError)"),
        httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
    )
    err = await _error(
        _prov(
            tmp_path,
            _Runner(npm_stderr=stderr),
            npm=True,
            agent_fallbacks={"claude": _fail_with(tls), "codex": _fail_with(tls)},
        )
    )
    assert "TLS" in err


async def test_checksum_mismatch_is_named(tmp_path: Path) -> None:
    bad = ToolInstallError(
        "databricks_cli_1.31.0_linux_amd64.zip: checksum mismatch (download rejected)"
    )
    err = await _error(_prov(tmp_path, _Runner(), cli=False, cli_installer=_fail_with(bad)))
    assert "checksum" in err and "Retry" in err


async def test_unexpected_oserror_never_leaks_errno(tmp_path: Path) -> None:
    boom = PermissionError(13, "Permission denied", "/home/app/.local/bin/databricks")
    err = await _error(_prov(tmp_path, _Runner(), cli=False, cli_installer=_fail_with(boom)))
    assert err.startswith("Couldn't install the Databricks CLI")
    assert "app logs" in err


def test_every_friendly_line_fits_whole_in_one_bar_line() -> None:
    from codaf.terminal.setup_errors import MAX_ERROR_CHARS, SetupStepError

    names = ("Claude Code and Codex", "the Unity Gateway CLI", "the coding agent tools")
    for what in names:
        for reason in ("tool:uv", "npm", "tls", "network", "checksum", None):
            line = str(SetupStepError(what, reason))
            assert len(line) <= MAX_ERROR_CHARS and line.endswith("."), line


async def test_file_not_found_inside_an_installer_is_not_a_missing_tool(tmp_path: Path) -> None:
    inner = FileNotFoundError(2, "No such file or directory", "/home/app/.local/bin/.codex.1.lnk")
    bad = _chained(ToolInstallError("Codex: release archive is malformed or unsafe"), inner)
    err = await _error(
        _prov(
            tmp_path,
            _Runner(),
            npm=True,
            agent_fallbacks={"claude": _fail_with(bad), "codex": _fail_with(bad)},
        )
    )
    assert ".lnk" not in err and "isn't installed on this app" not in err


async def test_codaf_authored_install_reason_is_kept(tmp_path: Path) -> None:
    arch = ToolInstallError("Unsupported CPU architecture: riscv64")
    err = await _error(_prov(tmp_path, _Runner(), cli=False, cli_installer=_fail_with(arch)))
    assert "Unsupported CPU architecture: riscv64" in err


def test_different_reasons_name_every_failed_component() -> None:
    from codaf.terminal.setup_errors import SetupStepError, combine

    line = str(combine([SetupStepError("Claude Code", "npm"), SetupStepError("Codex", "checksum")]))
    assert "Claude Code" in line and "Codex" in line


def test_long_tool_names_never_push_the_next_action_off_the_line() -> None:
    from codaf.terminal.setup_errors import SetupStepError

    line = str(SetupStepError("the coding agent tools", "tool:" + "x" * 60))
    assert len(line) <= 160 and line.endswith("then Retry.")


# ug 0.2.5 `_raise_unity_gateway_scope_failure` (ucode/databricks.py), as seen live on 9cefok.
UC_SCOPE_403 = (
    "ERROR The access token for https://ws-128.cloud.databricks.com is missing an OAuth scope "
    "required by the Unity Gateway APIs (HTTP 403 Forbidden: {\"error_code\":403,\"message\":"
    "\"Provided OAuth token does not have required scopes: unity-catalog\"}). Re-authenticate "
    "to mint a token with the needed scopes:\n  databricks auth login --host "
    "https://ws-128.cloud.databricks.com\n"
)
CONFIGURE_RAW = ("403", "unity-catalog", "required scopes", "databricks auth login", "error_code")


def _assert_no_raw_configure_text(err: str) -> None:
    for marker in CONFIGURE_RAW:
        assert marker not in err, (marker, err)


async def test_unity_catalog_scope_403_says_reload_and_approve(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    err = await _error(_prov(tmp_path, _Runner(configure_stderr=UC_SCOPE_403)))
    assert "Unity Catalog" in err and "Reload the app" in err and err.endswith("then Retry.")
    _assert_no_raw_configure_text(err)
    # The raw ug text is only in the server logs.
    assert "required scopes: unity-catalog" in caplog.text


async def test_scope_403_wrapped_across_lines_is_still_recognised(tmp_path: Path) -> None:
    # Rich may wrap ug's error at the console width; matching must not depend on line breaks.
    wrapped = UC_SCOPE_403.replace("required scopes: ", "required\nscopes: ")
    err = await _error(_prov(tmp_path, _Runner(configure_stderr=wrapped)))
    assert "Unity Catalog" in err


async def test_other_missing_scope_403_gets_the_generic_permission_line(tmp_path: Path) -> None:
    # A scope the deploy requests but this session's token lacks: reloading re-consents.
    other = UC_SCOPE_403.replace("required scopes: unity-catalog", "required scopes: genie")
    err = await _error(_prov(tmp_path, _Runner(configure_stderr=other)))
    assert "Unity Catalog" not in err
    assert "permission" in err and "Reload the app" in err and "Retry" in err
    _assert_no_raw_configure_text(err)
    assert "genie" not in err


async def test_non_scope_configure_failure_keeps_the_generic_line(tmp_path: Path) -> None:
    grants = (
        "ERROR Databricks Unity Gateway model service access could not be verified on "
        "https://ws-128.cloud.databricks.com (HTTP 403 Forbidden: PERMISSION_DENIED). Listing "
        "Unity Catalog model services requires USE CATALOG on `system`.\n"
    )
    err = await _error(_prov(tmp_path, _Runner(configure_stderr=grants)))
    assert err == "Couldn't connect coding agents to Databricks (ug configure failed)."


def test_configure_lines_fit_whole_in_one_bar_line() -> None:
    from codaf.terminal.setup_errors import (
        CONFIGURE_FAILED,
        MAX_ERROR_CHARS,
        MISSING_SCOPE,
        MISSING_UNITY_CATALOG_SCOPE,
        MISSING_UNREQUESTED_SCOPE,
    )

    for line in (CONFIGURE_FAILED, MISSING_SCOPE, MISSING_UNITY_CATALOG_SCOPE,
                 MISSING_UNREQUESTED_SCOPE):
        assert len(line) <= MAX_ERROR_CHARS and line.endswith(".") and "\n" not in line, line
        # Plain-text bar copy: no ASCII hyphen a browser could wrap at (#127 trap).
        assert "-" not in line, line


async def test_scope_403_on_an_offline_session_says_fix_the_oauth_app_not_reload(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A plugin-provided (offline) bearer carries the custom OAuth app's scopes: reloading the app
    # can't add a scope to it, so the next step is the app's scope list plus a new sign-in.
    import time

    from codaf.terminal.bearer_source import Bearer, TerminalBearerSource

    async def _offline() -> Bearer:
        return Bearer(token="offline-tok", expires_on=int(time.time()) + 600, origin="offline")

    seam = TerminalBearerSource(_offline, mode="Unattended", scopes=("ai-gateway",))
    prov = _prov(tmp_path, _Runner(configure_stderr=UC_SCOPE_403))
    prov._bearer_source = seam
    err = await _error(prov)
    assert "Unity Catalog" in err and "OAuth app" in err and "sign in again" in err
    assert "Reload" not in err
    _assert_no_raw_configure_text(err)


def test_offline_configure_lines_fit_whole_in_one_bar_line() -> None:
    from codaf.terminal.setup_errors import (
        MAX_ERROR_CHARS,
        OFFLINE_MISSING_SCOPE,
        OFFLINE_MISSING_UNITY_CATALOG_SCOPE,
    )

    for line in (OFFLINE_MISSING_SCOPE, OFFLINE_MISSING_UNITY_CATALOG_SCOPE):
        assert len(line) <= MAX_ERROR_CHARS and line.endswith(".") and "-" not in line, line


async def test_broker_fallback_in_obo_mode_says_reload_not_fix_the_oauth_app(
    tmp_path: Path,
) -> None:
    # Review: with no OBO token cached, the OBO seam serves the broker's token. Opening the app
    # refills the OBO cache, so the reload line is the step that works.
    import time

    from codaf.terminal.bearer_source import OBO_MODE, Bearer, TerminalBearerSource

    async def _broker() -> Bearer:
        return Bearer(token="broker-tok", expires_on=int(time.time()) + 600, origin="broker")

    prov = _prov(tmp_path, _Runner(configure_stderr=UC_SCOPE_403))
    prov._bearer_source = TerminalBearerSource(_broker, mode=OBO_MODE)
    err = await _error(prov)
    assert "Reload the app" in err and "OAuth app" not in err


def test_scope_matcher_edge_cases() -> None:
    from codaf.terminal.setup_errors import (
        CONFIGURE_FAILED,
        MISSING_UNITY_CATALOG_SCOPE,
        configure_failure_line,
    )

    trailing = UC_SCOPE_403.replace('unity-catalog\\"}', "unity-catalog.")
    assert configure_failure_line(trailing) == MISSING_UNITY_CATALOG_SCOPE
    # "403" inside another number is not an HTTP 403.
    not_403 = UC_SCOPE_403.replace("HTTP 403 Forbidden", "HTTP 500 error 40312").replace(
        '"error_code":403', '"error_code":500'
    )
    assert configure_failure_line(not_403) == CONFIGURE_FAILED


def test_a_scope_the_deploy_never_requests_says_redeploy_not_reload() -> None:
    from codaf.terminal.setup_errors import (
        MISSING_SCOPE,
        MISSING_UNREQUESTED_SCOPE,
        configure_failure_line,
    )

    sql = UC_SCOPE_403.replace("required scopes: unity-catalog", "required scopes: sql")
    requested = ("model-serving", "ai-gateway", "unity-catalog", "genie", "files")
    line = configure_failure_line(sql, requested=requested)
    assert line == MISSING_UNREQUESTED_SCOPE and "redeploy" in line and "sql" not in line
    assert len(line) <= 160 and "-" not in line
    # Without a parsed scope there is nothing to compare: reloading is the best next step.
    vague = "ERROR ... missing an OAuth scope required by the Unity Gateway APIs (HTTP 403)"
    assert configure_failure_line(vague, requested=requested) == MISSING_SCOPE
