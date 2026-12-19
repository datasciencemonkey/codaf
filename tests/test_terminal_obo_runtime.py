"""TDD: bootstrap_runtime starts/stops the metadata-service with the bearer sidecar (#121)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import httpx
import psycopg
import pytest

from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.runtime import bootstrap_runtime

pytestmark = pytest.mark.terminal

WS = "https://ws-121.cloud.databricks.com"


def _settings(tmp_path: Path, *, terminal: bool) -> object:
    return load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "owner-121",
            "CODAF_APP_HOST": "127.0.0.1:1",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
            "CODAF_ENABLE_TERMINAL": "true" if terminal else "false",
        }
    )


async def _fresh_schema(pg_dsn: str) -> None:
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")


async def test_runtime_serves_cli_bearer_through_the_same_seam_as_ug(
    pg_dsn: str, tmp_path: Path
) -> None:
    await _fresh_schema(pg_dsn)
    broker = FakeCredentialBroker(state="UNAUTHENTICATED")
    async with bootstrap_runtime(
        _settings(tmp_path, terminal=True),  # type: ignore[arg-type]
        dsn=pg_dsn,
        workspace_host=WS,
        cred_key="v1:test-key-121",
        broker_override=broker,
    ) as rt:
        assert rt.metadata_service is not None and rt.terminal_bearer_source is not None
        assert rt.bearer_sidecar is not None
        assert rt.bearer_sidecar.bearer_source is rt.terminal_bearer_source
        url = rt.metadata_service.url or ""
        assert urlparse(url).hostname == "127.0.0.1"
        assert rt.ug_provisioner is not None
        env = rt.ug_provisioner.build_pty_env()
        assert env["DATABRICKS_METADATA_SERVICE_URL"] == url
        assert env["DATABRICKS_AUTH_TYPE"] == "metadata-service"

        headers = {"X-Databricks-Metadata-Version": "1", "X-Databricks-Host": WS}
        async with httpx.AsyncClient(trust_env=False) as client:
            assert (await client.get(url, headers=headers)).status_code == 503
            assert rt.obo_token_cache is not None
            rt.obo_token_cache.update("runtime-obo-121")
            resp = await client.get(url, headers=headers)
            assert resp.status_code == 200
            assert resp.json()["access_token"] == "runtime-obo-121"
            assert await rt.bearer_sidecar.resolve_bearer() == "runtime-obo-121"
    assert rt.metadata_service.url is None


async def test_terminal_off_means_no_metadata_service(pg_dsn: str, tmp_path: Path) -> None:
    await _fresh_schema(pg_dsn)
    async with bootstrap_runtime(
        _settings(tmp_path, terminal=False),  # type: ignore[arg-type]
        dsn=pg_dsn,
        workspace_host=WS,
        cred_key="v1:test-key-121",
        broker_override=FakeCredentialBroker(),
    ) as rt:
        assert rt.metadata_service is None
        assert rt.bearer_sidecar is None


async def test_failed_terminal_setup_never_leaks_the_sidecar_socket(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codaf.terminal import bearer_sidecar as sidecar_mod
    from codaf.terminal.metadata_service import TerminalMetadataService

    started: list[Path] = []
    real_start = sidecar_mod.TerminalBearerSidecar.start

    async def _tracking_start(self: sidecar_mod.TerminalBearerSidecar) -> Path:
        path = await real_start(self)
        started.append(path)
        return path

    async def _boom(self: TerminalMetadataService) -> str:
        raise OSError("no IPv4 loopback")

    monkeypatch.setattr(sidecar_mod.TerminalBearerSidecar, "start", _tracking_start)
    monkeypatch.setattr(TerminalMetadataService, "start", _boom)
    await _fresh_schema(pg_dsn)
    with pytest.raises(OSError):
        async with bootstrap_runtime(
            _settings(tmp_path, terminal=True),  # type: ignore[arg-type]
            dsn=pg_dsn,
            workspace_host=WS,
            cred_key="v1:test-key-121",
            broker_override=FakeCredentialBroker(),
        ):
            pass
    assert started and not started[0].exists()
