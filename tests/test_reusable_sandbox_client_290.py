"""TDD (#290): the Sandbox client side of reusable Sandboxes.

A reusable Sandbox (``pf-box-<hex>``) persists (its home survives a stop), is created under the
id PartyFact recorded first, and can be stopped and started. ``delete`` refuses one, whichever
caller asks: only ``delete_reusable``, which the owner's delete route alone calls, removes it.
"""

from __future__ import annotations

import pytest
from databricks.sdk.service import sandbox as sdk
from tests.fake_sandbox import InMemorySandboxClient
from tests.test_sandbox_sdk_client_139 import _client, _FakeSdkSandbox

from codaf.execution.reusable import REUSABLE_IDLE_TIMEOUT_SECONDS
from codaf.interfaces.sandbox import (
    SandboxClientError,
    SandboxProtectedError,
    SandboxSpec,
    SandboxState,
    new_reusable_sandbox_name,
)

BOX = "pf-box-0a1b2c3d4e"


def _box_spec(name: str = BOX) -> SandboxSpec:
    return SandboxSpec(
        name=name, idle_timeout_seconds=REUSABLE_IDLE_TIMEOUT_SECONDS, persistence_enabled=True,
        sandbox_id=name,
    )


def test_only_reusable_names_persist_and_they_always_do() -> None:
    assert new_reusable_sandbox_name().startswith("pf-box-")
    with pytest.raises(ValueError, match="persistence"):
        SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60, persistence_enabled=True)
    with pytest.raises(ValueError, match="persistence"):
        SandboxSpec(name=BOX, idle_timeout_seconds=60)
    with pytest.raises(ValueError, match="sandbox_id"):
        SandboxSpec(name=BOX, idle_timeout_seconds=60, persistence_enabled=True,
                    sandbox_id="Bad_ID")
    # The id is the name, so delete() can refuse it by id alone; no other Sandbox takes one
    with pytest.raises(ValueError, match="sandbox_id is its name"):
        SandboxSpec(name=BOX, idle_timeout_seconds=60, persistence_enabled=True,
                    sandbox_id="pf-box-ffffffffff")
    with pytest.raises(ValueError, match="only a reusable"):
        SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60, sandbox_id=BOX)
    # 0 turns the platform's idle stop off, for a persistent Sandbox only
    with pytest.raises(ValueError, match="idle_timeout_seconds"):
        SandboxSpec(name="pf-run-r1", idle_timeout_seconds=0)
    # A live spike may make a persistent Sandbox too (deleted in its finally)
    SandboxSpec(name="pf-spike-290-x", idle_timeout_seconds=60, persistence_enabled=True)


async def test_a_reusable_sandbox_is_created_persistent_under_the_recorded_id() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    info = await client.create(_box_spec())
    sandbox_id, body = api.created[0]
    assert sandbox_id == BOX == info.sandbox_id
    assert body.spec is not None and body.spec.storage is not None
    assert body.spec.storage.persistence_enabled is True
    # Owner decision: never idle-stop (0 disables it, verified live); the 24 h cap still applies
    assert REUSABLE_IDLE_TIMEOUT_SECONDS == 0
    assert body.spec.compute is not None and body.spec.compute.inactivity_timeout is not None
    assert body.spec.compute.inactivity_timeout.seconds == 0


async def test_a_reusable_create_that_never_runs_is_kept_for_the_owner_to_delete() -> None:
    api = _FakeSdkSandbox(fail_provision=True)
    client, _ = _client(api)
    with pytest.raises(SandboxClientError, match="did not reach RUNNING"):
        await client.create(_box_spec())
    assert api.deleted == [] and f"sandboxes/{BOX}" in api.boxes


@pytest.mark.parametrize("kind", ["sdk", "fake"])
async def test_delete_refuses_a_reusable_sandbox_only_delete_reusable_removes_it(
    kind: str,
) -> None:
    if kind == "sdk":
        api = _FakeSdkSandbox()
        client, _ = _client(api)
    else:
        client = InMemorySandboxClient()
    await client.create(_box_spec())
    with pytest.raises(SandboxProtectedError):
        await client.delete(BOX)
    assert await client.get(BOX) is not None
    with pytest.raises(ValueError, match="reusable"):
        await client.delete_reusable("pf-run-run-1-abcdef0123")
    await client.delete_reusable(BOX)
    await client.delete_reusable(BOX)  # idempotent
    assert await client.get(BOX) is None


class _StartStopSdk(_FakeSdkSandbox):
    def __init__(self) -> None:
        super().__init__()
        self.stops: list[str] = []
        self.starts: list[str] = []
        self.start_polls = 0

    def stop_sandbox(self, name: str) -> sdk.Sandbox:
        self.stops.append(name)
        self.boxes[name].status = sdk.SandboxStatus(state=sdk.SandboxState.SANDBOX_STATE_STOPPING)
        return self.boxes[name]

    def start_sandbox(self, name: str) -> sdk.Sandbox:
        self.starts.append(name)
        self.boxes[name].status = sdk.SandboxStatus(state=sdk.SandboxState.SANDBOX_STATE_PENDING)
        self._polls[name] = 0
        return self.boxes[name]


async def test_stop_is_a_request_and_start_waits_for_running() -> None:
    api = _StartStopSdk()
    client, _ = _client(api)
    await client.create(_box_spec())
    await client.stop(BOX)
    info = await client.get(BOX)
    assert api.stops == [f"sandboxes/{BOX}"] and info is not None
    assert info.state is SandboxState.STOPPING
    api.boxes[f"sandboxes/{BOX}"].status = sdk.SandboxStatus(
        state=sdk.SandboxState.SANDBOX_STATE_STOPPED
    )
    started = await client.start(BOX)
    assert api.starts == [f"sandboxes/{BOX}"] and started.state is SandboxState.RUNNING
