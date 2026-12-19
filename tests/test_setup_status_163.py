"""TDD (#163): cheap, cached install status for the Launch readout (``/api/setup/status``).

No network: the SDK surface is a tiny in-memory double that raises the real SDK error types.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from databricks.sdk.errors import BadRequest, NotFound, PermissionDenied

from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.execution.sandbox_sdk import SdkSandboxClient
from codaf.execution.worker_bootstrap import SandboxWorkerPreparer, WorkerGuardSettings
from codaf.interfaces.credentials import (
    BrokerCredentialProvider,
    CredentialKind,
    CredentialUnavailableError,
)
from codaf.interfaces.sandbox import SandboxClientError
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore

HOST = "https://ws-163.cloud.databricks.com"
TOKEN = "tok-163-short-lived"  # noqa: S105


class _Api:
    """``w.sandbox`` double: records each list page size; optionally fails or stalls."""

    def __init__(self, *, error: Exception | None = None, stall: float = 0.0) -> None:
        self.lists: list[int | None] = []
        self.error = error
        self.stall = stall

    def list_sandboxes(self, *, page_size: int | None = None) -> Iterator[Any]:
        self.lists.append(page_size)
        if self.stall:
            time.sleep(self.stall)
        if self.error is not None:
            raise self.error
        yield from ()

    def get_sandbox(self, name: str) -> Any:
        if self.error is not None:
            raise self.error
        raise NotFound(f"{name} not found")


def _client(api: _Api, *, broker: Any = None) -> SdkSandboxClient:
    return SdkSandboxClient(
        workspace_host=HOST,
        credential_provider=BrokerCredentialProvider(broker or FakeCredentialBroker(token=TOKEN)),
        api_factory=lambda token: api,
    )


async def test_signed_out_reports_needs_sign_in_without_calling_the_sdk() -> None:
    api = _Api()
    broker = FakeCredentialBroker(token=TOKEN)
    client = _client(api, broker=broker)
    assert await client.get("gone") is None  # a fresh answer, from before the sign-out
    broker._state = "SIGNED_OUT"
    assert (await client.reachability()).state == "needs_sign_in"
    assert api.lists == []


async def test_the_last_sdk_call_is_reused_and_a_stale_one_probes_once() -> None:
    api = _Api()
    client = _client(api)
    # A Sandbox the platform says is gone is still an answer from the Sandboxes API
    assert await client.get("gone") is None
    cached = await client.reachability()
    assert cached.state == "reachable"
    assert api.lists == []

    # Stale: page loads get the last answer at once while one probe refreshes it
    stale = await asyncio.gather(*(client.reachability(max_age_seconds=0) for _ in range(3)))
    assert stale == [cached] * 3
    await asyncio.sleep(0.05)
    # One page of one Sandbox, once, however many page loads asked
    assert api.lists == [1]
    fresh = await client.reachability()
    assert fresh.state == "reachable" and fresh.checked_at > cached.checked_at


async def test_only_failures_that_say_the_api_is_out_of_reach_mark_it_unreachable() -> None:
    api = _Api()
    client = _client(api)
    assert await client.get("gone") is None
    # The API answered a bad request: still reachable
    api.error = BadRequest("sandbox is stopping")
    with pytest.raises(SandboxClientError):
        await client.get("stopping")
    assert (await client.reachability()).state == "reachable"
    api.error = PermissionDenied("no access")
    with pytest.raises(SandboxClientError):
        await client.get("x")
    status = await client.reachability()
    assert (status.state, status.error) == ("unreachable", "PermissionDenied")


@pytest.mark.parametrize(
    ("api", "error"),
    [
        (_Api(error=PermissionDenied(f"no sandbox access for Bearer {TOKEN}")), "PermissionDenied"),
        (_Api(stall=0.5), "TimeoutError"),
    ],
)
async def test_a_failed_probe_is_reported_by_error_type_only(api: _Api, error: str) -> None:
    client = _client(api)
    status = await client.reachability(timeout_seconds=0.05)
    assert status.state == "unreachable"
    assert status.error == error
    assert TOKEN not in repr(status)


class _SlowProvider:
    """A secure-code provider whose token fetch (a single-use refresh) outlasts the probe."""

    kind = CredentialKind.SECURE_CODE

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.completed = 0
        self.cancelled = 0

    async def is_available(self) -> bool:
        return True

    async def access_token(self) -> str:
        try:
            await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        self.completed += 1
        if self.fail:
            raise CredentialUnavailableError(self.kind, "REFRESH_FAILED")
        return TOKEN


async def test_the_probe_deadline_never_cancels_a_token_refresh() -> None:
    api = _Api()
    provider = _SlowProvider()
    client = SdkSandboxClient(
        workspace_host=HOST, credential_provider=provider, api_factory=lambda token: api
    )
    status = await client.reachability(timeout_seconds=0.05)
    assert (status.state, status.error) == ("unreachable", "TimeoutError")
    await asyncio.sleep(0.3)
    assert (provider.completed, provider.cancelled) == (1, 0)
    # The probe finished on its own and its answer is the cached one
    assert api.lists == [1]
    assert (await client.reachability()).state == "reachable"


async def test_a_token_that_fails_while_signed_in_is_not_reported_as_signed_out() -> None:
    client = SdkSandboxClient(
        workspace_host=HOST,
        credential_provider=_SlowProvider(fail=True),
        api_factory=lambda token: _Api(),
    )
    status = await client.reachability()
    assert (status.state, status.error) == ("unreachable", "CredentialUnavailableError")


async def _status(app: Any) -> dict[str, Any]:
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as http:
        r = await http.get("/api/setup/status", headers={"X-Forwarded-User": "owner-163"})
    assert r.status_code == 200
    return r.json()


def _app() -> Any:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-163"})
    return create_main_app(
        settings=settings, webauthn_store=InMemoryWebAuthnStore(), broker=FakeCredentialBroker()
    )


async def test_setup_status_reports_sandboxes_judge_and_tracing() -> None:
    app = _app()
    app.state.sandbox_client = _client(_Api())
    app.state.prepare_worker = SandboxWorkerPreparer(WorkerGuardSettings())
    body = await _status(app)
    assert body["sandboxes"]["state"] == "reachable"
    assert isinstance(body["sandboxes"]["checked_at"], float)
    # No warehouse configured: the worker discovers one inside the Sandbox (spec §9.2)
    assert body["injection_judge"] == {
        "warehouse_id": None,
        "block_threshold": 0.9,
        "flag_threshold": 0.8,
    }
    # PartyFact has no cheap way to read the workspace's unified tracing setting
    assert body["unified_tracing"] == {"state": "unknown"}

    app.state.prepare_worker = SandboxWorkerPreparer(WorkerGuardSettings(warehouse_id="abc123"))
    assert (await _status(app))["injection_judge"]["warehouse_id"] == "abc123"

    # A build without a Sandbox client or a worker preparer reports neither
    bare = await _status(_app())
    assert bare["sandboxes"] is None
    assert bare["injection_judge"] is None
