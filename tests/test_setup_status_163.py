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
from databricks.sdk.errors import NotFound, PermissionDenied

from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.execution.sandbox_sdk import SdkSandboxClient
from codaf.execution.worker_bootstrap import SandboxWorkerPreparer, WorkerGuardSettings
from codaf.interfaces.credentials import BrokerCredentialProvider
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
        raise NotFound(f"{name} not found")


def _client(api: _Api, *, state: str = "RUNNING") -> SdkSandboxClient:
    broker = FakeCredentialBroker(token=TOKEN, state=state)
    return SdkSandboxClient(
        workspace_host=HOST,
        credential_provider=BrokerCredentialProvider(broker),
        api_factory=lambda token: api,
    )


async def test_signed_out_reports_needs_sign_in_without_calling_the_sdk() -> None:
    api = _Api()
    client = _client(api, state="SIGNED_OUT")
    status = await client.reachability()
    assert status.state == "needs_sign_in"
    assert api.lists == []


async def test_the_last_sdk_call_is_reused_and_a_stale_one_probes_once() -> None:
    api = _Api()
    client = _client(api)
    # A Sandbox the platform says is gone is still an answer from the Sandboxes API
    assert await client.get("gone") is None
    cached = await client.reachability()
    assert cached.state == "reachable"
    assert api.lists == []

    probed = await asyncio.gather(*(client.reachability(max_age_seconds=0) for _ in range(3)))
    assert {s.state for s in probed} == {"reachable"}
    # One page of one Sandbox, once, however many page loads ask at the same time
    assert api.lists == [1]
    assert probed[0].checked_at is not None and probed[0].checked_at >= cached.checked_at


@pytest.mark.parametrize(
    ("api", "error"),
    [
        (_Api(error=PermissionDenied(f"no sandbox access for Bearer {TOKEN}")), "PermissionDenied"),
        (_Api(stall=0.5), "TimeoutError"),
    ],
)
async def test_a_failed_probe_is_reported_by_error_type_only(api: _Api, error: str) -> None:
    client = _client(api)
    status = await client.reachability(max_age_seconds=0, timeout_seconds=0.05)
    assert status.state == "unreachable"
    assert status.error == error
    assert TOKEN not in repr(status)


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
