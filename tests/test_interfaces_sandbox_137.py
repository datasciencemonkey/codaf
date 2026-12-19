"""TDD (#137): SandboxClient contract (spec §7) and the in-memory fake honouring it."""

from __future__ import annotations

import pytest

from codaf.interfaces.credentials import (
    BrokerCredentialProvider,
    CredentialKind,
    CredentialUnavailableError,
)
from codaf.interfaces.fake_sandbox import ExecCall, InMemorySandboxClient
from codaf.interfaces.sandbox import (
    EXEC_SYNC_MAX_SECONDS,
    EXEC_SYNC_OUTPUT_LIMIT_BYTES,
    RUN_SANDBOX_PREFIX,
    SPIKE_SANDBOX_PREFIX,
    ExecEvent,
    ExecEventKind,
    ExecResult,
    SandboxClient,
    SandboxFileNotFoundError,
    SandboxFileTooLargeError,
    SandboxNotFoundError,
    SandboxNotRunningError,
    SandboxSpec,
    SandboxState,
    is_reapable_sandbox_name,
    run_sandbox_name,
    validate_argv,
    validate_remote_path,
)
from codaf.protocols import FakeCredentialBroker

# --- Pure contract helpers --------------------------------------------------------------------


def test_run_sandbox_name_uses_pf_run_prefix() -> None:
    assert RUN_SANDBOX_PREFIX == "pf-run-"
    assert SPIKE_SANDBOX_PREFIX == "pf-spike-"
    assert run_sandbox_name("abc-123") == "pf-run-abc-123"


# The id regex gates reaper-eligible names: a bad first character, a shell/path character in the
# body, and non-ASCII (each its own character class)
@pytest.mark.parametrize("bad", ["../x", "a;rm", "é"])
def test_run_sandbox_name_rejects_unsafe_run_ids(bad: str) -> None:
    with pytest.raises(ValueError):
        run_sandbox_name(bad)


def test_reaper_matches_pf_run_only() -> None:
    assert is_reapable_sandbox_name("pf-run-1")
    assert not is_reapable_sandbox_name("pf-spike-1")
    assert not is_reapable_sandbox_name("codaf-1")
    assert not is_reapable_sandbox_name("my-pf-run-1")


def test_spec_forces_persistence_off() -> None:
    spec = SandboxSpec(name="pf-run-1", idle_timeout_seconds=600)
    assert spec.persistence_enabled is False
    with pytest.raises(ValueError):
        SandboxSpec(name="pf-run-1", idle_timeout_seconds=600, persistence_enabled=True)


@pytest.mark.parametrize("name", ["codaf-1", "pf-run-"])  # no PartyFact prefix; empty id
def test_spec_rejects_names_outside_the_partyfact_prefixes(name: str) -> None:
    with pytest.raises(ValueError):
        SandboxSpec(name=name, idle_timeout_seconds=600)


@pytest.mark.parametrize("idle", [0, 24 * 3600 + 1])
def test_spec_rejects_out_of_range_idle_timeout(idle: int) -> None:
    with pytest.raises(ValueError):
        SandboxSpec(name="pf-run-1", idle_timeout_seconds=idle)


@pytest.mark.parametrize("path", ["relative/x", "/a/\x00b", "/a/../etc/passwd", "/a/./b"])
def test_remote_paths_must_be_absolute_and_normalized(path: str) -> None:
    with pytest.raises(ValueError):
        validate_remote_path(path)


def test_remote_path_accepts_absolute_normalized_paths() -> None:
    assert validate_remote_path("/opt/partyfact/bootstrap.sh") == "/opt/partyfact/bootstrap.sh"


@pytest.mark.parametrize("argv", [(), ("",), ("ls", "a\x00b")])
def test_argv_must_be_non_empty_strings_without_nul(argv: tuple[str, ...]) -> None:
    with pytest.raises(ValueError):
        validate_argv(argv)


def test_argv_rejects_a_bare_string() -> None:
    with pytest.raises(TypeError):
        validate_argv("ls -la")  # type: ignore[arg-type]


# --- The fake honours the contract ------------------------------------------------------------


def test_fake_is_a_sandbox_client() -> None:
    assert isinstance(InMemorySandboxClient(), SandboxClient)


async def test_create_returns_running_sandbox_and_get_finds_it() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=900))
    assert info.name == "pf-run-r1"
    assert info.state is SandboxState.RUNNING
    assert info.idle_timeout_seconds == 900
    assert info.sandbox_id
    assert await client.get(info.sandbox_id) == info
    assert await client.get("missing") is None


async def test_list_requires_prefix_and_filters_by_it() -> None:
    client = InMemorySandboxClient()
    run = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    await client.create(SandboxSpec(name="pf-spike-s1", idle_timeout_seconds=60))
    assert [s.sandbox_id for s in await client.list_sandboxes(name_prefix="pf-run-")] == [
        run.sandbox_id
    ]
    with pytest.raises(ValueError):
        await client.list_sandboxes(name_prefix="")


async def test_delete_is_idempotent_and_hides_the_sandbox() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    await client.delete(info.sandbox_id)
    await client.delete(info.sandbox_id)
    await client.delete("never-existed")
    assert await client.get(info.sandbox_id) is None
    assert await client.list_sandboxes(name_prefix="pf-run-") == []
    with pytest.raises(SandboxNotFoundError):
        await client.exec(info.sandbox_id, ["true"])


async def test_exec_defaults_to_success_and_records_calls() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    res = await client.exec(info.sandbox_id, ["id", "-Gn"], cwd="/tmp")
    assert res == ExecResult(exit_code=0, stdout="", stderr="")
    assert client.exec_calls == [ExecCall(info.sandbox_id, ("id", "-Gn"), "/tmp", False)]


async def test_exec_handler_scripts_results_first_match_wins() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    client.add_exec_handler(
        lambda call: ExecResult(1, "", "sudo: a password is required")
        if call.argv[:2] == ("sudo", "-n")
        else None
    )
    client.add_exec_handler(lambda call: ExecResult(0, "never", ""))
    res = await client.exec(info.sandbox_id, ["sudo", "-n", "true"])
    assert res.exit_code == 1
    assert (await client.exec(info.sandbox_id, ["echo"])).stdout == "never"


async def test_exec_rejects_timeouts_above_the_sync_cap() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    assert EXEC_SYNC_MAX_SECONDS == 45
    with pytest.raises(ValueError):
        await client.exec(info.sandbox_id, ["sleep", "100"], timeout_seconds=46)
    with pytest.raises(ValueError):
        await client.exec(info.sandbox_id, ["true"], timeout_seconds=0)


async def test_exec_truncates_output_at_the_sync_limit() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    big = "x" * (EXEC_SYNC_OUTPUT_LIMIT_BYTES + 10)
    client.add_exec_handler(lambda call: ExecResult(0, big, ""))
    res = await client.exec(info.sandbox_id, ["cat"])
    assert res.truncated is True
    assert len(res.stdout.encode()) == EXEC_SYNC_OUTPUT_LIMIT_BYTES


async def test_stream_yields_output_lines_then_exactly_one_exit_event() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    client.add_exec_handler(lambda call: ExecResult(3, "a\nb\n", "warn\n"))
    events = [e async for e in client.exec_stream(info.sandbox_id, ["agent"])]
    assert events == [
        ExecEvent(ExecEventKind.STDOUT, "a"),
        ExecEvent(ExecEventKind.STDOUT, "b"),
        ExecEvent(ExecEventKind.STDERR, "warn"),
        ExecEvent(ExecEventKind.EXIT, exit_code=3),
    ]
    assert client.exec_calls[-1].streamed is True


async def test_stream_on_missing_sandbox_raises() -> None:
    client = InMemorySandboxClient()
    with pytest.raises(SandboxNotFoundError):
        [e async for e in client.exec_stream("missing", ["true"])]


async def test_upload_then_download_round_trips_bytes_and_mode() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    await client.upload(info.sandbox_id, "/opt/partyfact/bootstrap.sh", b"#!/bin/sh\n", mode=0o755)
    assert client.file_mode(info.sandbox_id, "/opt/partyfact/bootstrap.sh") == 0o755
    data = await client.download(info.sandbox_id, "/opt/partyfact/bootstrap.sh", max_bytes=64)
    assert data == b"#!/bin/sh\n"


async def test_download_enforces_max_bytes_and_missing_files() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    await client.upload(info.sandbox_id, "/tmp/big", b"0123456789")
    with pytest.raises(SandboxFileTooLargeError):
        await client.download(info.sandbox_id, "/tmp/big", max_bytes=9)
    with pytest.raises(SandboxFileNotFoundError):
        await client.download(info.sandbox_id, "/tmp/none", max_bytes=9)
    with pytest.raises(ValueError):
        await client.download(info.sandbox_id, "/tmp/big", max_bytes=0)


async def test_file_ops_validate_remote_paths() -> None:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    with pytest.raises(ValueError):
        await client.upload(info.sandbox_id, "../etc/passwd", b"")


async def test_fake_asks_the_credential_provider_on_every_call() -> None:
    provider = BrokerCredentialProvider(FakeCredentialBroker())
    client = InMemorySandboxClient(credential_provider=provider)
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    assert info.created_with is CredentialKind.SECURE_CODE
    await client.exec(info.sandbox_id, ["true"])
    await client.delete(info.sandbox_id)
    assert client.token_requests == 3


async def test_fake_refuses_to_create_when_signed_out() -> None:
    provider = BrokerCredentialProvider(FakeCredentialBroker(state="UNAUTHENTICATED"))
    client = InMemorySandboxClient(credential_provider=provider)
    with pytest.raises(CredentialUnavailableError):
        await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    assert client.list_all() == []


async def test_non_running_sandboxes_refuse_exec_stream_and_file_ops() -> None:
    state = SandboxState.STOPPED  # the fake refuses every state but RUNNING alike
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=60))
    await client.upload(info.sandbox_id, "/tmp/f", b"x")
    client.set_state(info.sandbox_id, state)
    with pytest.raises(SandboxNotRunningError):
        await client.exec(info.sandbox_id, ["true"])
    with pytest.raises(SandboxNotRunningError):
        [e async for e in client.exec_stream(info.sandbox_id, ["true"])]
    with pytest.raises(SandboxNotRunningError):
        await client.upload(info.sandbox_id, "/tmp/g", b"x")
    with pytest.raises(SandboxNotRunningError):
        await client.download(info.sandbox_id, "/tmp/f", max_bytes=8)
    assert (await client.get(info.sandbox_id)).state is state  # type: ignore[union-attr]
    await client.delete(info.sandbox_id)  # delete still works on a stopped Sandbox


@pytest.mark.parametrize("idle", [60.5, True])
def test_spec_requires_an_int_idle_timeout(idle: object) -> None:
    with pytest.raises(TypeError):
        SandboxSpec(name="pf-run-1", idle_timeout_seconds=idle)  # type: ignore[arg-type]


async def test_fake_aclose_is_idempotent() -> None:
    client = InMemorySandboxClient()
    await client.aclose()
    await client.aclose()
