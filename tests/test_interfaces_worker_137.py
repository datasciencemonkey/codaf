"""TDD (#137): prepare_worker bootstrap + preflight contract (spec §9.0). Issue 6 implements."""

from __future__ import annotations

import hashlib

import pytest

from codaf.interfaces.fake_sandbox import InMemorySandboxClient
from codaf.interfaces.sandbox import ExecResult, SandboxClient, SandboxSpec
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    BOOTSTRAP_SCRIPT_PATH,
    BOOTSTRAP_SENTINEL_PATH,
    CLAUDE_MANAGED_SETTINGS_DROPIN,
    CODEX_REQUIREMENTS_PATH,
    REQUIRED_PREFLIGHT_CHECKS,
    WORKER_USER,
    AgentHarness,
    HardeningFailedError,
    PreflightCheck,
    PreflightCheckName,
    PreparedWorker,
    PrepareWorker,
    WorkerAttempt,
    WorkerHardeningUnavailableError,
    ensure_preflight_passed,
    require_prepare_worker,
    run_folder_path,
)


def _attempt(**overrides: object) -> WorkerAttempt:
    base: dict[str, object] = {
        "run_id": "r1",
        "attempt_id": "a1",
        "sandbox_id": "sbx-1",
        "harness": AgentHarness.CLAUDE,
        "workspace_host": "https://example.cloud.databricks.com",
        "run_folder": run_folder_path("owner@example.com", "r1"),
    }
    base.update(overrides)
    return WorkerAttempt(**base)  # type: ignore[arg-type]


def _all_passed() -> tuple[PreflightCheck, ...]:
    return tuple(PreflightCheck(name, passed=True) for name in PreflightCheckName)


def test_fixed_paths_match_spec_9_0() -> None:
    assert BOOTSTRAP_SCRIPT_PATH == "/opt/partyfact/bootstrap.sh"
    assert BOOTSTRAP_SENTINEL_PATH == "/opt/partyfact/bootstrap.done"
    assert CLAUDE_MANAGED_SETTINGS_DROPIN == "/etc/claude-code/managed-settings.d/50-partyfact.json"
    assert CODEX_REQUIREMENTS_PATH == "/etc/codex/requirements.toml"
    assert WORKER_USER == "sandbox-agent"


def test_raw_agent_binaries_match_spec_7_3() -> None:
    assert AGENT_BINARIES == {
        AgentHarness.CLAUDE: "/usr/local/libexec/claude",
        AgentHarness.CODEX: "/usr/local/libexec/codex-package/bin/codex",
    }


def test_required_preflight_checks_cover_every_spec_bullet() -> None:
    assert REQUIRED_PREFLIGHT_CHECKS == frozenset(
        {
            PreflightCheckName.SUDO_DENIED,
            PreflightCheckName.NO_ROOT_OR_DOCKER_GROUP,
            PreflightCheckName.DOCKER_SOCKET_INACCESSIBLE,
            PreflightCheckName.CLAUDE_DROPIN_NOT_WRITABLE,
            PreflightCheckName.CODEX_REQUIREMENTS_NOT_WRITABLE,
        }
    )


def test_run_folder_path_is_the_partyfact_results_path() -> None:
    assert run_folder_path("u@x.com", "r1") == "/Workspace/Users/u@x.com/.partyfact/runs/r1"
    with pytest.raises(ValueError):
        run_folder_path("../evil", "r1")
    with pytest.raises(ValueError):
        run_folder_path("u@x.com", "r/1")


def test_attempt_accepts_only_sha256_hex_approved_hashes() -> None:
    good = hashlib.sha256(b"DROP SCHEMA x").hexdigest()
    assert _attempt(approved_command_hashes=frozenset({good})).approved_command_hashes == {good}
    with pytest.raises(ValueError):
        _attempt(approved_command_hashes=frozenset({"not-a-hash"}))
    with pytest.raises(ValueError):
        _attempt(approved_command_hashes=frozenset({good.upper()}))


def test_attempt_defaults_to_no_approvals_in_v1() -> None:
    assert _attempt().approved_command_hashes == frozenset()


@pytest.mark.parametrize(
    "field,value",
    [
        ("attempt_id", "a 1"),
        ("run_id", ""),
        ("workspace_host", "http://insecure.example.com"),
        ("run_folder", "/tmp/r1"),
        ("run_folder", run_folder_path("owner@example.com", "other-run")),
    ],
)
def test_attempt_rejects_bad_fields(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        _attempt(**{field: value})


def test_prepared_worker_requires_every_check_passed() -> None:
    worker = PreparedWorker(
        attempt=_attempt(), preflight=_all_passed(), agent_binary="/usr/local/libexec/claude"
    )
    assert worker.run_as_user == WORKER_USER

    missing = _all_passed()[1:]
    with pytest.raises(ValueError):
        PreparedWorker(attempt=_attempt(), preflight=missing, agent_binary=AGENT_BINARIES["claude"])

    failed = (PreflightCheck(PreflightCheckName.SUDO_DENIED, passed=False), *_all_passed()[1:])
    with pytest.raises(ValueError):
        PreparedWorker(attempt=_attempt(), preflight=failed, agent_binary=AGENT_BINARIES["claude"])


def test_prepared_worker_binary_must_match_the_harness() -> None:
    with pytest.raises(ValueError):
        PreparedWorker(attempt=_attempt(), preflight=_all_passed(), agent_binary="claude")
    with pytest.raises(ValueError):
        PreparedWorker(
            attempt=_attempt(harness=AgentHarness.CODEX),
            preflight=_all_passed(),
            agent_binary=AGENT_BINARIES[AgentHarness.CLAUDE],
        )


def test_ensure_preflight_passed_raises_hardening_failed_with_the_checks() -> None:
    attempt = _attempt()
    assert ensure_preflight_passed(attempt, _all_passed()) == _all_passed()
    codex_failed = PreflightCheck(
        PreflightCheckName.CODEX_REQUIREMENTS_NOT_WRITABLE, passed=False, detail="write succeeded"
    )
    bad = (*_all_passed()[:-1], codex_failed)
    with pytest.raises(HardeningFailedError) as exc:
        ensure_preflight_passed(attempt, bad)
    assert exc.value.failure_reason == "hardening_failed"
    assert exc.value.attempt_id == "a1"
    assert exc.value.failed == (PreflightCheckName.CODEX_REQUIREMENTS_NOT_WRITABLE,)
    with pytest.raises(HardeningFailedError):
        ensure_preflight_passed(attempt, _all_passed()[1:])


async def test_a_conforming_prepare_worker_runs_against_the_fake_client() -> None:
    async def prepare(sandbox_client: SandboxClient, attempt: WorkerAttempt) -> PreparedWorker:
        await sandbox_client.upload(attempt.sandbox_id, BOOTSTRAP_SCRIPT_PATH, b"#!/bin/sh\n")
        res = await sandbox_client.exec(attempt.sandbox_id, ["sudo", "-n", "true"])
        checks = tuple(
            PreflightCheck(n, passed=(res.exit_code != 0) if n == "sudo_denied" else True)
            for n in PreflightCheckName
        )
        return PreparedWorker(
            attempt=attempt,
            preflight=ensure_preflight_passed(attempt, checks),
            agent_binary=AGENT_BINARIES[attempt.harness],
        )

    fn: PrepareWorker = prepare
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=600))
    with pytest.raises(HardeningFailedError):  # fake sudo succeeds by default → not hardened
        await fn(client, _attempt(sandbox_id=info.sandbox_id))
    client.add_exec_handler(lambda c: ExecResult(1, "", "password required"))
    worker = await fn(client, _attempt(sandbox_id=info.sandbox_id))
    assert worker.agent_binary == "/usr/local/libexec/claude"


@pytest.mark.parametrize(
    "folder",
    [
        "/Workspace/Users/a;$(id)/.partyfact/runs/r1",
        "/Workspace/Users/a b/.partyfact/runs/r1",
        "/Workspace/Users/a/x/y/.partyfact/runs/r1",
        "/Workspace/Users//.partyfact/runs/r1",
    ],
)
def test_attempt_run_folder_must_be_exactly_run_folder_path(folder: str) -> None:
    with pytest.raises(ValueError):
        _attempt(run_folder=folder)


def test_attempt_and_prepared_worker_freeze_collections() -> None:
    good = hashlib.sha256(b"x").hexdigest()
    attempt = _attempt(approved_command_hashes=[good])
    assert attempt.approved_command_hashes == frozenset({good})
    hash(attempt)
    worker = PreparedWorker(
        attempt=attempt, preflight=list(_all_passed()), agent_binary=AGENT_BINARIES["claude"]
    )
    assert isinstance(worker.preflight, tuple)


def test_require_prepare_worker_fails_closed_when_the_slot_is_empty() -> None:
    with pytest.raises(WorkerHardeningUnavailableError):
        require_prepare_worker(None)

    async def prepare(sandbox_client: SandboxClient, attempt: WorkerAttempt) -> PreparedWorker:
        raise AssertionError

    assert require_prepare_worker(prepare) is prepare
