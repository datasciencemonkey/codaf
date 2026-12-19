"""TDD tests for the loopback Databricks unified-auth metadata-service endpoint (#121).

Protocol (databricks-sdk-go config/auth_metadata_service.go, databricks-sdk-py
credentials_provider.MetadataServiceTokenSource): GET <DATABRICKS_METADATA_SERVICE_URL> with
`X-Databricks-Metadata-Version: 1` and `X-Databricks-Host: <cfg.host>`; the server MUST 4xx on a
missing/unsupported version or a host that doesn't match, and returns
`{"access_token", "token_type", "expires_on": <unix seconds>}`.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import socket
from datetime import datetime
from urllib.parse import urlparse

import httpx
import psutil
import pytest

from codaf.terminal.bearer_source import Bearer
from codaf.terminal.metadata_service import TerminalMetadataService

pytestmark = pytest.mark.terminal

WS = "https://dbc-unit-121.cloud.databricks.com"
FAKE = "fake-obo-token-121"
GOOD = {"X-Databricks-Metadata-Version": "1", "X-Databricks-Host": WS}
FAKE_BEARER = Bearer(token=FAKE, expires_on=1_900_000_600)


class _Source:
    def __init__(self, bearer: Bearer | None) -> None:
        self.bearer = bearer
        self.calls = 0

    async def __call__(self) -> Bearer | None:
        self.calls += 1
        return self.bearer


@contextlib.asynccontextmanager
async def _service(bearer: Bearer | None = FAKE_BEARER):
    source = _Source(bearer)
    svc = TerminalMetadataService(workspace_host=WS, bearer_source=source)
    await svc.start()
    try:
        yield svc, source
    finally:
        await svc.aclose()


async def _get(url: str, headers: dict[str, str], method: str = "GET") -> httpx.Response:
    async with httpx.AsyncClient(trust_env=False) as client:
        return await client.request(method, url, headers=headers)


async def test_binds_loopback_ephemeral_port_with_unguessable_per_boot_path() -> None:
    async with _service() as (svc, _src), _service() as (other, _src2):
        url = urlparse(svc.url or "")
        assert url.scheme == "http"
        assert url.hostname == "127.0.0.1"  # the Go SDK only accepts localhost / 127.0.0.1
        assert url.port and url.port > 0
        segment = url.path.strip("/")
        assert len(segment) >= 32 and "/" not in segment
        assert urlparse(other.url or "").path != url.path
        assert svc.bound_host == "127.0.0.1"


async def test_never_reachable_on_a_non_loopback_interface() -> None:
    candidates = [
        a.address
        for addrs in psutil.net_if_addrs().values()
        for a in addrs
        if a.family == socket.AF_INET and not ipaddress.ip_address(a.address).is_loopback
    ]
    if not candidates:
        pytest.skip("no non-loopback IPv4 interface")
    async with _service() as (svc, _src):
        port = urlparse(svc.url or "").port
        with pytest.raises(OSError):
            await asyncio.wait_for(asyncio.open_connection(candidates[0], port), timeout=2.0)


async def test_serves_sdk_shaped_token_json_with_no_store() -> None:
    async with _service() as (svc, src):
        resp = await _get(svc.url or "", GOOD)
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store"
        assert resp.headers["content-type"].startswith("application/json")
        body = resp.json()
        assert body == {
            "access_token": FAKE,
            "token_type": "Bearer",
            "expires_on": 1_900_000_600,
        }
        assert src.calls == 1


async def test_expires_on_is_a_json_integer_both_sdks_parse() -> None:
    async with _service() as (svc, _src):
        raw = (await _get(svc.url or "", GOOD)).text
    value = json.loads(raw)["expires_on"]
    # Go: msiToken.ExpiresOn is json.Number -> Int64(); must be an integer literal.
    assert type(value) is int
    assert int(str(value)) == 1_900_000_600
    assert '"expires_on": 1900000600' in raw or '"expires_on":1900000600' in raw
    # Python: datetime.fromtimestamp(json_resp["expires_on"]) needs a number, not a string.
    assert datetime.fromtimestamp(value).year >= 2030


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Databricks-Host": WS},
        {"X-Databricks-Metadata-Version": "2", "X-Databricks-Host": WS},
        {"X-Databricks-Metadata-Version": "", "X-Databricks-Host": WS},
    ],
)
async def test_rejects_missing_or_unsupported_version(headers: dict[str, str]) -> None:
    async with _service() as (svc, src):
        resp = await _get(svc.url or "", headers)
        assert resp.status_code == 400
        assert FAKE not in resp.text and "access_token" not in resp.text
        assert resp.headers["cache-control"] == "no-store"
        assert src.calls == 0


@pytest.mark.parametrize(
    "host",
    [
        "https://evil.example.com",
        "https://dbc-unit-121.cloud.databricks.com.evil.example",
        "http://dbc-unit-121.cloud.databricks.com",
        "https://dbc-unit-121.cloud.databricks.com:8443",
        "",
    ],
)
async def test_rejects_a_host_that_is_not_the_app_workspace(host: str) -> None:
    async with _service() as (svc, src):
        resp = await _get(
            svc.url or "", {"X-Databricks-Metadata-Version": "1", "X-Databricks-Host": host}
        )
        assert resp.status_code in {400, 403}
        assert FAKE not in resp.text
        assert src.calls == 0


@pytest.mark.parametrize(
    "host",
    [
        WS,
        WS + "/",
        "dbc-unit-121.cloud.databricks.com",
        "HTTPS://DBC-UNIT-121.cloud.databricks.com",
        "https://dbc-unit-121.cloud.databricks.com:443",
    ],
)
async def test_accepts_equivalent_spellings_of_the_workspace_host(host: str) -> None:
    async with _service() as (svc, _src):
        resp = await _get(
            svc.url or "", {"X-Databricks-Metadata-Version": "1", "X-Databricks-Host": host}
        )
        assert resp.status_code == 200


async def test_wrong_path_method_or_rebinding_host_header_gets_nothing() -> None:
    async with _service() as (svc, src):
        base = urlparse(svc.url or "")
        root = f"http://127.0.0.1:{base.port}"
        for path in ("/", base.path + "x", base.path + "/", "/" + "A" * 43, base.path + "?a=1"):
            resp = await _get(root + path, GOOD)
            assert resp.status_code == 404, path
            assert FAKE not in resp.text
        post = await _get(svc.url or "", GOOD, method="POST")
        assert post.status_code == 405
        # DNS rebinding: a browser page aimed at the port carries its own Host header.
        rebind = await _get(svc.url or "", {**GOOD, "Host": "attacker.example:80"})
        assert rebind.status_code == 403
        assert FAKE not in rebind.text
        assert src.calls == 0


async def test_no_bearer_is_a_503_without_token_material() -> None:
    async with _service(bearer=None) as (svc, src):
        resp = await _get(svc.url or "", GOOD)
        assert resp.status_code == 503
        assert resp.headers["cache-control"] == "no-store"
        body = resp.json()
        assert "access_token" not in body
        assert body["error"]
        assert src.calls == 1


async def test_malformed_and_oversized_requests_fail_closed() -> None:
    async with _service() as (svc, _src):
        port = urlparse(svc.url or "").port
        for payload in (
            b"garbage\r\n\r\n",
            b"GET / HTTP/1.1\r\nX-Big: " + b"a" * 20000 + b"\r\n\r\n",
        ):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(payload)
            await writer.drain()
            data = await asyncio.wait_for(reader.read(), timeout=5.0)
            writer.close()
            assert data.startswith(b"HTTP/1.1 4"), data[:40]
            assert FAKE.encode() not in data


async def test_never_logs_the_token_or_path_secret(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="codaf.terminal.metadata_service")
    async with _service() as (svc, _src):
        segment = urlparse(svc.url or "").path.strip("/")
        await _get(svc.url or "", GOOD)
        await _get(svc.url or "", {"X-Databricks-Metadata-Version": "9"})
    ours = [r for r in caplog.records if r.name == "codaf.terminal.metadata_service"]
    assert ours  # the endpoint does log (status codes only)
    text = "\n".join(r.getMessage() for r in ours)
    assert FAKE not in text
    assert segment not in text


async def test_aclose_stops_listening_and_clears_url() -> None:
    svc = TerminalMetadataService(workspace_host=WS, bearer_source=_Source(None))
    url = await svc.start()
    assert await svc.start() == url  # idempotent
    port = urlparse(url).port
    await svc.aclose()
    assert svc.url is None
    with pytest.raises(OSError):
        await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=2.0)


async def test_slow_bearer_source_times_out_to_503_and_aclose_never_hangs() -> None:
    class _Slow:
        async def __call__(self) -> Bearer | None:
            await asyncio.sleep(30)
            return FAKE_BEARER

    svc = TerminalMetadataService(
        workspace_host=WS, bearer_source=_Slow(), bearer_timeout_seconds=0.2
    )
    await svc.start()
    try:
        resp = await _get(svc.url or "", GOOD)
        assert resp.status_code == 503
        # an idle client connection must not hold shutdown open
        port = urlparse(svc.url or "").port
        _r, w = await asyncio.open_connection("127.0.0.1", port)
    finally:
        await asyncio.wait_for(svc.aclose(), timeout=3.0)
    w.close()


async def test_connection_cap_refuses_excess_idle_connections() -> None:
    svc = TerminalMetadataService(
        workspace_host=WS, bearer_source=_Source(FAKE_BEARER), max_connections=2
    )
    await svc.start()
    port = urlparse(svc.url or "").port
    held = [await asyncio.open_connection("127.0.0.1", port) for _ in range(2)]
    try:
        await asyncio.sleep(0.05)
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        data = await asyncio.wait_for(reader.read(), timeout=2.0)
        assert data.startswith(b"HTTP/1.1 503") or data == b""
        assert FAKE.encode() not in data
        writer.close()
    finally:
        for _r, w in held:
            w.close()
        await svc.aclose()
