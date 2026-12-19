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

pytestmark = pytest.mark.terminal

WS = "https://ws-128.cloud.databricks.com"
RAW_MARKERS = ("[Errno", "Traceback", "CERTIFICATE_VERIFY_FAILED", "ConnectError", "\n")


def _exe(path: Path, body: str = "#!/bin/sh\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class _Runner:
    def __init__(self, *, uv_missing: bool = False, uv_stderr: str = "", npm_stderr: str = ""):
        self.uv_missing = uv_missing
        self.uv_stderr = uv_stderr
        self.npm_stderr = npm_stderr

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
