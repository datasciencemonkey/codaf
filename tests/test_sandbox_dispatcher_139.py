"""TDD (#139): SDK Sandbox dispatcher, run-folder results and reaper over the fakes.

Everything runs against ``InMemorySandboxClient`` and an in-memory run folder: no live
Sandboxes. The "agent" is an exec handler that writes the run folder when the launcher starts.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.fake_sandbox import ExecCall, InMemorySandboxClient

from codaf.db.repos import FactoryConfig
from codaf.execution import codaf_wrapper
from codaf.execution.base import ExecutionTarget
from codaf.execution.sandbox import (
    LAUNCH_SCRIPT,
    RESULT_JSON_MAX_BYTES,
    WORK_ROOT,
    AttemptState,
    SandboxDispatcher,
    SandboxRunError,
    SandboxTarget,
    SecureCodeSignInRequiredError,
    agent_argv,
    public_clone_url,
    resume_argv,
)
from codaf.interfaces.credentials import (
    BrokerCredentialProvider,
    CredentialKind,
    CredentialUnavailableError,
    policy_for,
)
from codaf.interfaces.sandbox import (
    ExecResult,
    SandboxClientError,
    SandboxFileTooLargeError,
    SandboxState,
)
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    REQUIRED_PREFLIGHT_CHECKS,
    AgentHarness,
    HardeningFailedError,
    PreflightCheck,
    PreparedWorker,
    WorkerAttempt,
    WorkerHardeningUnavailableError,
)
from codaf.protocols import FakeCredentialBroker
from codaf.skills.partner import Track

HOST = "https://ws-139.cloud.databricks.com"
OWNER = "owner@example.com"
BASE = "a" * 40
RUN = "run_abc123"
FOLDER = f"/Workspace/Users/{OWNER}/.partyfact/runs/{RUN}"


class _RunFolder:
    """In-memory ``RunFolderReader``: path -> bytes; ``dirs`` are non-file entries."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.reads: list[str] = []
        self.fail_reads = 0

    async def read_file(self, path: str, *, max_bytes: int) -> bytes | None:
        self.reads.append(path)
        if self.fail_reads:
            self.fail_reads -= 1
            raise SandboxClientError("transient")
        if path in self.dirs:
            raise SandboxClientError(f"{path} is not a regular workspace file")
        data = self.files.get(path)
        if data is not None and len(data) > max_bytes:
            raise SandboxFileTooLargeError(f"{path} exceeds {max_bytes}")
        return data


class _Prepare:
    """``prepare_worker`` double recording calls; ``fail`` raises HardeningFailedError."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[Any, WorkerAttempt]] = []

    async def __call__(self, client: Any, attempt: WorkerAttempt) -> PreparedWorker:
        self.calls.append((client, attempt))
        if self.fail:
            raise HardeningFailedError(attempt.attempt_id, (), "sudo still allowed")
        checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
        return PreparedWorker(
            attempt=attempt, preflight=checks, agent_binary=AGENT_BINARIES[attempt.harness]
        )


class _Agent:
    """Exec handler: the launcher 'runs' and writes the run folder; ``kill -0`` reports liveness.

    ``alive=None`` (default): the worker is alive until result.json exists, as with the wrapper.
    """

    def __init__(
        self, folder: _RunFolder, *, result: dict[str, Any] | None, alive: bool | None = None
    ):
        self.folder = folder
        self.result = result
        self.alive = alive
        self.launches: list[ExecCall] = []

    def __call__(self, call: ExecCall) -> ExecResult | None:
        if call.argv[:2] == ("sh", "-c") and "pf-launch" in call.argv:
            self.launches.append(call)
            run_folder = call.argv[10]
            if self.result is not None:
                self.folder.files[f"{run_folder}/result.json"] = json.dumps(self.result).encode()
                self.folder.files[f"{run_folder}/result.bundle"] = b"BUNDLE"
                self.folder.files[f"{run_folder}/events.jsonl"] = b'{"type":"x"}\n'
            return ExecResult(exit_code=0, stdout="4242\n", stderr="")
        if call.argv[:2] == ("kill", "-0"):
            alive = self.alive
            if alive is None:
                alive = not any(k.endswith("/result.json") for k in self.folder.files)
            return ExecResult(exit_code=0 if alive else 1, stdout="", stderr="")
        return None


def _mkdir(path: Path) -> Path:
    path.mkdir(parents=True)
    return path


async def _no_sleep(_s: float) -> None:
    return None


def _bundle(tmp_path: Path, *, harness: str = "claude") -> Path:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": RUN,
                "branch": f"codaf/7-{RUN}",
                "base_sha": BASE,
                "harness": harness,
                "instructions_file": "instructions.md",
            }
        ),
        encoding="utf-8",
    )
    (bundle / "instructions.md").write_text("Do the ticket.", encoding="utf-8")
    return bundle


def _dispatcher(
    *,
    client: InMemorySandboxClient | None = None,
    broker: FakeCredentialBroker | None = None,
    prepare: Any = None,
    folder: _RunFolder | None = None,
) -> tuple[SandboxDispatcher, InMemorySandboxClient, _RunFolder]:
    broker = broker or FakeCredentialBroker(token="tok-139")
    provider = BrokerCredentialProvider(broker)
    client = client or InMemorySandboxClient(credential_provider=provider)
    folder = folder or _RunFolder()
    dispatcher = SandboxDispatcher(
        client=client,
        credentials=provider,
        prepare_worker=_Prepare() if prepare is None else prepare,
        run_folder_reader=folder,
        workspace_host=HOST,
        owner_workspace_user=OWNER,
        poll_interval_seconds=0,
        sleep=_no_sleep,
    )
    return dispatcher, client, folder


FACTORY = {
    "config": {"repo": "acme/connector", "harness": "claude", "wall_clock_limit_minutes": 30}
}


def _target(dispatcher: SandboxDispatcher, factory: dict[str, Any] | None = None) -> SandboxTarget:
    target = dispatcher("sandbox", factory or FACTORY)
    assert isinstance(target, SandboxTarget)
    return target


# --- resolver ------------------------------------------------------------------------------------


def test_resolver_builds_sandbox_targets_only() -> None:
    dispatcher, _, _ = _dispatcher()
    target = _target(dispatcher)
    assert isinstance(target, ExecutionTarget)
    assert dispatcher("in_app", FACTORY) is None
    assert dispatcher("other", FACTORY) is None
    assert target.idle_timeout_seconds == 30 * 60 + 600


@pytest.mark.parametrize(
    ("track", "expected"), [("delta_sharing", Track.DELTA_SHARING), (None, None), ("bogus", None)]
)
def test_resolver_gives_the_target_the_factory_track(track: str | None, expected: Track) -> None:
    dispatcher, _, _ = _dispatcher()
    target = _target(dispatcher, {"config": {**FACTORY["config"], "track": track}})
    assert target.track is expected


def test_public_clone_url_accepts_slugs_and_plain_github_https_only() -> None:
    assert public_clone_url("acme/connector") == "https://github.com/acme/connector.git"
    assert public_clone_url("https://github.com/acme/c.git") == "https://github.com/acme/c.git"
    for bad in (
        "",
        "https://user:pw@github.com/acme/c",
        "https://evil.example/acme/c",
        "http://github.com/acme/c",
        "git@github.com:acme/c.git",
        "acme/../c",
        "acme/..",
        "https://github.com/acme/..",
        "--upload-pack=x/y",
        "https://github.com/acme/c?x=1",
    ):
        with pytest.raises(SandboxRunError):
            public_clone_url(bad)


@pytest.mark.parametrize("repo", ["acme/.git", "https://github.com/acme/.git", "acme/.git.git"])
def test_a_saved_repo_with_no_name_is_refused_at_launch(repo: str) -> None:
    """The factory keeps what it was given, so the launch must be the one to refuse it."""
    with pytest.raises(SandboxRunError) as refused:
        public_clone_url(FactoryConfig(intent="x", repo=repo).repo)
    assert refused.value.failure_reason == "unsupported_repo"


def test_agent_argv_starts_with_the_raw_binary() -> None:
    attempt = WorkerAttempt(
        run_id=RUN,
        attempt_id="att-1",
        sandbox_id="s",
        harness=AgentHarness.CODEX,
        workspace_host=HOST,
        run_folder=FOLDER,
    )
    checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
    codex = PreparedWorker(attempt, checks, AGENT_BINARIES[AgentHarness.CODEX])
    argv = agent_argv(codex, "prompt; rm -rf /")
    # #145: without -s, codex exec runs read-only and cannot edit or commit (verified live, #140).
    assert argv == [
        "/usr/local/libexec/codex-package/bin/codex",
        "exec",
        "--json",
        "--skip-git-repo-check",
        "-s",
        "danger-full-access",
        "-m",
        "system.ai.gpt-5-6-sol",
        "-c",
        'approval_policy="never"',
        "prompt; rm -rf /",
    ]
    claude_attempt = WorkerAttempt(
        run_id=RUN,
        attempt_id="att-1",
        sandbox_id="s",
        harness="claude",
        workspace_host=HOST,
        run_folder=FOLDER,
    )
    claude = PreparedWorker(claude_attempt, checks, AGENT_BINARIES[AgentHarness.CLAUDE])
    argv = agent_argv(claude, "p")
    # The wrapper's own default (its flags are asserted in test_codaf_wrapper_raw_binaries_140)
    assert argv == codaf_wrapper.build_harness_argv({"harness": "claude"}, "p")

    # #191, verified live on 9cefok (Claude 2.1.348, Codex 0.178): resume by explicit id. Codex
    # takes its flags before `resume` (it rejects -s after it); never `--last` (cwd-scoped, it
    # silently starts a new thread).
    sid = "3f2b8c1e-0a4d-4e6f-9b7a-1c2d3e4f5a6b"
    assert resume_argv(claude, sid, "go on") == [
        "/usr/local/libexec/claude", "-p", "go on", "--resume", sid, *argv[3:]
    ]
    assert resume_argv(codex, sid, "go on") == [
        *agent_argv(codex, "x")[:-1], "resume", sid, "go on"
    ]
    assert resume_argv(codex, "not-a-session", "go on") is None


# --- create: secure code required, hardening slot required, then pf-run-* -------------------


async def test_create_requires_the_secure_code_sign_in() -> None:
    broker = FakeCredentialBroker(state="UNAUTHENTICATED")
    dispatcher, client, _ = _dispatcher(broker=broker)
    with pytest.raises(SecureCodeSignInRequiredError, match="Sign in with secure code"):
        await _target(dispatcher).create(run_id=RUN, factory_id="f", base_sha=BASE)
    assert client.list_all() == []


async def test_create_refuses_a_non_secure_code_credential() -> None:
    class _Obo:
        kind = CredentialKind.OBO
        policy = policy_for(CredentialKind.OBO)

        async def is_available(self) -> bool:
            return True

        async def access_token(self) -> str:
            return "obo"

        async def remaining_ttl_seconds(self) -> int:
            return 3600

    client = InMemorySandboxClient()
    dispatcher = SandboxDispatcher(
        client=client,
        credentials=_Obo(),
        prepare_worker=_Prepare(),
        run_folder_reader=_RunFolder(),
        workspace_host=HOST,
        owner_workspace_user=OWNER,
    )
    with pytest.raises(SecureCodeSignInRequiredError):
        await _target(dispatcher).create(run_id=RUN, factory_id="f", base_sha=BASE)
    assert client.list_all() == []


async def test_create_fails_closed_without_prepare_worker_before_any_sandbox() -> None:
    broker = FakeCredentialBroker()
    provider = BrokerCredentialProvider(broker)
    client = InMemorySandboxClient(credential_provider=provider)
    dispatcher = SandboxDispatcher(
        client=client,
        credentials=provider,
        prepare_worker=None,
        run_folder_reader=_RunFolder(),
        workspace_host=HOST,
        owner_workspace_user=OWNER,
    )
    # The reason names the slot; the worker writes it into the failed run's summary (the
    # signed-out launch test in test_worker_sandbox_dispatch_139 drives that path)
    with pytest.raises(WorkerHardeningUnavailableError, match="prepare_worker"):
        await _target(dispatcher).create(run_id=RUN, factory_id="f", base_sha=BASE)
    assert client.list_all() == []


async def test_create_rejects_private_or_odd_repos_and_bad_shas_before_any_sandbox() -> None:
    dispatcher, client, _ = _dispatcher()
    bad_repo = _target(dispatcher, {"config": {"repo": "git@github.com:acme/c.git"}})
    with pytest.raises(SandboxRunError) as info:
        await bad_repo.create(run_id=RUN, factory_id="f", base_sha=BASE)
    assert info.value.failure_reason == "unsupported_repo"
    with pytest.raises(SandboxRunError):
        await _target(dispatcher).create(run_id=RUN, factory_id="f", base_sha="main; rm")
    assert client.list_all() == []


async def test_create_makes_a_pf_run_sandbox_and_records_the_attempt() -> None:
    dispatcher, client, _ = _dispatcher()
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    [info] = client.list_all()
    assert info.name == f"pf-run-{RUN}" and handle.sandbox_name == info.name
    assert info.idle_timeout_seconds == 30 * 60 + 600
    assert info.created_with is CredentialKind.SECURE_CODE
    assert handle.sandbox_id == info.sandbox_id
    rec = target.attempt
    assert rec is not None and rec.sandbox_id == info.sandbox_id and rec.run_id == RUN
    assert rec.state is AttemptState.CREATED and rec.created_with == "secure_code"
    assert rec.attempt_id.startswith("att-")


# --- start: prepare -> launch -> poll ---------------------------------------------------------


async def test_full_attempt_prepares_launches_polls_and_downloads(tmp_path: Path) -> None:
    prepare = _Prepare()
    dispatcher, client, folder = _dispatcher(prepare=prepare)
    agent = _Agent(folder, result={"status": "ok", "exit_code": 0, "bundle_sha256": "x"})
    client.add_exec_handler(agent)
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    done = await target.start(
        handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path / "r"
    )
    assert done.command_id == "4242"

    # prepare_worker called exactly once with this attempt
    [(called_client, attempt)] = prepare.calls
    assert called_client is client
    assert attempt.sandbox_id == handle.sandbox_id and attempt.run_folder == FOLDER
    assert attempt.attempt_id == target.attempt.attempt_id  # type: ignore[union-attr]
    assert attempt.harness is AgentHarness.CLAUDE and attempt.workspace_host == HOST
    assert attempt.track is None  # FACTORY has no track

    # launcher: nohup through sh -c with positional args only
    [launch] = agent.launches
    work = f"{WORK_ROOT}/{RUN}"
    assert launch.argv[2] == 'log=$1; shift; nohup "$@" >"$log" 2>&1 </dev/null & echo $!'
    assert launch.argv[3:] == (
        "pf-launch",
        f"{work}/launch.log",
        "sh",
        f"{work}/launch.sh",
        "https://github.com/acme/connector.git",
        BASE,
        f"codaf/7-{RUN}",
        FOLDER,
        f"{work}/repo",
        f"{work}/bundle/manifest.json",
        f"{work}/codaf_wrapper.py",
    )
    sid = handle.sandbox_id
    assert sid is not None
    assert client.file_mode(sid, f"{work}/launch.sh") == 0o755
    uploaded = json.loads(
        await client.download(sid, f"{work}/bundle/manifest.json", max_bytes=1 << 20)
    )
    assert uploaded["harness_argv"][0] == "/usr/local/libexec/claude"
    assert uploaded["harness_argv"][2] == "Do the ticket."
    assert await client.download(sid, f"{work}/launch.sh", max_bytes=1 << 20) == LAUNCH_SCRIPT
    wrapper = await client.download(sid, f"{work}/codaf_wrapper.py", max_bytes=1 << 20)
    assert b"def run_manifest" in wrapper

    rec = target.attempt
    assert rec is not None and rec.state is AttemptState.RESULT_READY
    assert rec.prepared_at and rec.launched_at and rec.result_at
    assert rec.prepared_at <= rec.launched_at <= rec.result_at

    arts = await target.download_artifacts(handle, tmp_path / "artifacts")
    assert arts.result_json_path is not None
    assert json.loads(arts.result_json_path.read_text())["status"] == "ok"
    assert arts.bundle_path is not None and arts.bundle_path.read_bytes() == b"BUNDLE"
    assert arts.events_path is not None
    assert oct(arts.result_json_path.stat().st_mode & 0o777) == "0o600"

    await target.cleanup(handle)
    assert client.list_all() == []
    assert rec.deleted_at is not None


async def test_hardening_failure_marks_the_attempt_and_deletes_the_sandbox(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher(prepare=_Prepare(fail=True))
    agent = _Agent(folder, result={"status": "ok"})
    client.add_exec_handler(agent)
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(HardeningFailedError) as info:
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert info.value.failure_reason == "hardening_failed"
    assert client.list_all() == []
    assert agent.launches == []  # never launched
    rec = target.attempt
    assert rec is not None and rec.state is AttemptState.HARDENING_FAILED
    assert rec.failure_reason == "hardening_failed" and rec.deleted_at is not None


async def test_prepare_worker_must_return_this_attempt(tmp_path: Path) -> None:
    class _Wrong(_Prepare):
        async def __call__(self, client: Any, attempt: WorkerAttempt) -> PreparedWorker:
            other = WorkerAttempt(
                run_id=attempt.run_id,
                attempt_id="att-other",
                sandbox_id=attempt.sandbox_id,
                harness=attempt.harness,
                workspace_host=attempt.workspace_host,
                run_folder=attempt.run_folder,
            )
            return await super().__call__(client, other)

    dispatcher, client, _ = _dispatcher(prepare=_Wrong())
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(HardeningFailedError):
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert client.list_all() == []


async def test_worker_exit_without_result_is_lost(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()
    client.add_exec_handler(_Agent(folder, result=None, alive=False))
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(SandboxRunError) as info:
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert info.value.failure_reason == "exited_without_result"
    assert target.attempt is not None and target.attempt.state is AttemptState.LOST


async def test_stopped_sandbox_is_lost(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()
    agent = _Agent(folder, result=None, alive=True)
    client.add_exec_handler(agent)
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    assert handle.sandbox_id is not None
    original = client.exec

    async def exec_then_stop(sandbox_id: str, argv: Any, **kw: Any) -> ExecResult:
        res = await original(sandbox_id, argv, **kw)
        if "pf-launch" in argv:
            client.set_state(sandbox_id, SandboxState.STOPPED)
        return res

    client.exec = exec_then_stop  # type: ignore[method-assign]
    with pytest.raises(SandboxRunError, match="without writing result.json"):
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )


async def test_wall_clock_limit_times_out(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()
    client.add_exec_handler(_Agent(folder, result=None, alive=True))
    target = _target(dispatcher)
    ticks = iter(range(0, 10**9, 10_000))
    target._monotonic = lambda: float(next(ticks))  # noqa: SLF001 - drive the clock
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(SandboxRunError) as info:
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert info.value.failure_reason == "timed_out"
    assert target.attempt is not None and target.attempt.state is AttemptState.TIMED_OUT


async def test_transient_poll_errors_are_tolerated_but_not_forever(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()
    client.add_exec_handler(_Agent(folder, result={"status": "ok"}))
    folder.fail_reads = 3
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    await target.start(
        handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
    )
    assert target.attempt is not None and target.attempt.state is AttemptState.RESULT_READY

    dispatcher2, client2, folder2 = _dispatcher()
    client2.add_exec_handler(_Agent(folder2, result={"status": "ok"}))
    folder2.fail_reads = 100
    target2 = _target(dispatcher2)
    handle2 = await target2.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(SandboxRunError) as info:
        await target2.start(
            handle2,
            run_bundle_dir=_bundle(_mkdir(tmp_path / "b")),
            repo_bundle_path=None,
            run_folder=tmp_path,
        )
    assert info.value.failure_reason == "poll_failed"


async def test_signed_out_mid_run_keeps_waiting(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()
    client.add_exec_handler(_Agent(folder, result=None))
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    calls = {"n": 0}
    original = folder.read_file

    async def flaky(path: str, *, max_bytes: int) -> bytes | None:
        calls["n"] += 1
        if calls["n"] <= 8:
            raise CredentialUnavailableError(CredentialKind.SECURE_CODE, "SESSION_EXPIRED")
        folder.files[f"{FOLDER}/result.json"] = b'{"status":"ok"}'
        return await original(path, max_bytes=max_bytes)

    folder.read_file = flaky  # type: ignore[method-assign]
    await target.start(
        handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
    )
    assert target.attempt is not None and target.attempt.state is AttemptState.RESULT_READY


# --- download: hostile run folder -----------------------------------------------------------


async def _ready(tmp_path: Path, result: Any = None) -> tuple[SandboxTarget, Any, _RunFolder]:
    dispatcher, client, folder = _dispatcher()
    client.add_exec_handler(_Agent(folder, result=result or {"status": "ok"}))
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    await target.start(
        handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
    )
    return target, handle, folder


async def test_oversize_required_files_reject_the_result(tmp_path: Path) -> None:
    target, handle, folder = await _ready(tmp_path)
    folder.files[f"{FOLDER}/result.bundle"] = b"x" * (10 * 1024 * 1024 + 1)
    with pytest.raises(SandboxRunError) as info:
        await target.download_artifacts(handle, tmp_path / "a")
    assert info.value.failure_reason == "result_rejected"


async def test_bad_optional_files_are_skipped(tmp_path: Path) -> None:
    target, handle, folder = await _ready(tmp_path)
    folder.dirs.add(f"{FOLDER}/events.jsonl")
    folder.files[f"{FOLDER}/report.json"] = b"x" * (64 * 1024)
    arts = await target.download_artifacts(handle, tmp_path / "a")
    assert arts.result_json_path is not None
    assert arts.events_path is None and arts.report_json_path is None


async def test_download_refuses_a_symlinked_destination(tmp_path: Path) -> None:
    target, handle, _ = await _ready(tmp_path)
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    os.symlink(real, link)
    with pytest.raises(SandboxRunError):
        await target.download_artifacts(handle, link)
    assert list(real.iterdir()) == []


async def test_oversize_result_json_fails_the_poll(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()

    def huge(call: ExecCall) -> ExecResult | None:
        if "pf-launch" in call.argv:
            folder.files[f"{FOLDER}/result.json"] = b" " * (RESULT_JSON_MAX_BYTES + 1)
            return ExecResult(exit_code=0, stdout="7\n", stderr="")
        return None

    client.add_exec_handler(huge)
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(SandboxRunError) as info:
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert info.value.failure_reason == "result_too_large"


async def test_launcher_that_does_not_report_a_pid_fails_the_launch(tmp_path: Path) -> None:
    dispatcher, client, _ = _dispatcher()
    client.add_exec_handler(
        lambda call: (
            ExecResult(exit_code=0, stdout="oops; 1\n", stderr="")
            if "pf-launch" in call.argv
            else None
        )
    )
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(SandboxRunError) as info:
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert info.value.failure_reason == "launch_failed"
    assert target.attempt is not None and target.attempt.state is AttemptState.FAILED


async def test_cancel_marks_cancelled_and_deletes(tmp_path: Path) -> None:
    dispatcher, client, _ = _dispatcher()
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    await target.cancel(handle)
    await target.cancel(handle)  # idempotent
    assert client.list_all() == []
    assert target.attempt is not None and target.attempt.state is AttemptState.CANCELLED


# --- reaper -------------------------------------------------------------------------------------


async def test_reaper_deletes_only_recorded_pf_run_sandboxes() -> None:
    dispatcher, client, _ = _dispatcher()
    from codaf.interfaces.sandbox import SandboxSpec

    ours = await client.create(SandboxSpec(name="pf-run-orphan", idle_timeout_seconds=600))
    spike = await client.create(SandboxSpec(name="pf-spike-dev", idle_timeout_seconds=600))
    unrecorded = await client.create(SandboxSpec(name="pf-run-other", idle_timeout_seconds=600))
    result = await dispatcher.reap([ours.sandbox_id, spike.sandbox_id, "already-gone", ""])
    assert result.deleted == (ours.sandbox_id,)
    assert result.gone == ("already-gone",)
    assert result.skipped == ((spike.sandbox_id, "not_a_run_sandbox"),)
    remaining = {s.sandbox_id for s in client.list_all()}
    assert remaining == {spike.sandbox_id, unrecorded.sandbox_id}


async def test_reaper_does_nothing_while_signed_out() -> None:
    broker = FakeCredentialBroker(state="UNAUTHENTICATED")
    dispatcher, _, _ = _dispatcher(broker=broker)
    result = await dispatcher.reap(["sbx-1"])
    assert result.deleted == () and result.skipped == (("sbx-1", "credential_unavailable"),)


async def test_reaper_survives_a_failing_delete() -> None:
    dispatcher, client, _ = _dispatcher()
    from codaf.interfaces.sandbox import SandboxSpec

    a = await client.create(SandboxSpec(name="pf-run-a", idle_timeout_seconds=600))
    b = await client.create(SandboxSpec(name="pf-run-b", idle_timeout_seconds=600))
    original = client.delete

    async def flaky(sandbox_id: str) -> None:
        if sandbox_id == a.sandbox_id:
            raise SandboxClientError("boom")
        await original(sandbox_id)

    client.delete = flaky  # type: ignore[method-assign]
    result = await dispatcher.reap([a.sandbox_id, b.sandbox_id])
    assert result.deleted == (b.sandbox_id,)
    assert result.skipped == ((a.sandbox_id, "SandboxClientError"),)


def _git(cwd: Path, *args: str) -> str:
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(cwd),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    res = subprocess.run(  # noqa: S603
        [shutil.which("git") or "/usr/bin/git", *args],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _run_launcher(tmp_path: Path, url: str, base: str, *wip: str) -> tuple[int, Path]:
    script = tmp_path / "launch.sh"
    script.write_bytes(LAUNCH_SCRIPT)
    wrapper = tmp_path / "wrapper.py"
    # Stub wrapper: proves the launcher branched at base and passed the args through.
    wrapper.write_text(
        "import json, os, subprocess, sys\n"
        "work = sys.argv[sys.argv.index('--work-dir') + 1]\n"
        "head = subprocess.run(['git', '-C', work, 'rev-parse', 'HEAD', '--abbrev-ref', 'HEAD'],"
        " capture_output=True, text=True).stdout.split()\n"
        "folder = os.environ['CODAF_RUN_FOLDER']\n"
        "open(os.path.join(folder, 'result.json'), 'w').write(json.dumps({'head': head}))\n",
        encoding="utf-8",
    )
    run_folder = tmp_path / "run folder; $(touch pwned)"
    proc = subprocess.run(  # noqa: S603
        [
            "/bin/sh",
            str(script),
            url,
            base,
            "codaf/7-run_x",
            str(run_folder),
            str(tmp_path / "work"),
            str(tmp_path / "manifest.json"),
            str(wrapper),
            *wip,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path)},
    )
    return proc.returncode, run_folder


def test_launch_script_clones_branches_and_runs_the_wrapper(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "a.txt").write_text("1", encoding="utf-8")
    _git(origin, "add", ".")
    _git(origin, "commit", "-q", "-m", "init")
    base = _git(origin, "rev-parse", "HEAD")
    code, run_folder = _run_launcher(tmp_path, str(origin), base)
    assert code == 0
    result = json.loads((run_folder / "result.json").read_text())
    assert result["head"] == [base, "codaf/7-run_x"]
    assert not (tmp_path / "pwned").exists()


def test_launch_script_starts_a_resumed_attempt_from_the_previous_wip_bundle(
    tmp_path: Path,
) -> None:
    # #191: attempt 2 branches from attempt 1's work, not from base.
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "a.txt").write_text("1", encoding="utf-8")
    _git(origin, "add", ".")
    _git(origin, "commit", "-q", "-m", "init")
    base = _git(origin, "rev-parse", "HEAD")
    _git(origin, "checkout", "-q", "-b", "codaf/7-run_prev")
    (origin / "a.txt").write_text("2", encoding="utf-8")
    _git(origin, "commit", "-qam", "wip")
    wip_head = _git(origin, "rev-parse", "HEAD")
    bundle = tmp_path / "wip.bundle"
    _git(origin, "bundle", "create", str(bundle), f"{base}..codaf/7-run_prev")
    _git(origin, "checkout", "-q", "main")
    code, run_folder = _run_launcher(tmp_path, str(origin), base, str(bundle), "codaf/7-run_prev")
    assert code == 0
    assert json.loads((run_folder / "result.json").read_text())["head"] == [
        wip_head,
        "codaf/7-run_x",
    ]


def test_launch_script_writes_a_failed_result_when_clone_fails(tmp_path: Path) -> None:
    code, run_folder = _run_launcher(tmp_path, str(tmp_path / "missing"), BASE)
    assert code == 3
    assert json.loads((run_folder / "result.json").read_text()) == {
        "status": "failed",
        "exit_code": 3,
        "reason": "clone_failed",
    }


# --- review fixes: lifecycle races, completion, deadlines --------------------------------------


async def test_poll_stays_alive_until_start_has_returned(tmp_path: Path) -> None:
    import asyncio

    dispatcher, client, _ = _dispatcher(prepare=_Prepare(fail=True))
    gate = asyncio.Event()
    original = client.delete

    async def slow_delete(sandbox_id: str) -> None:
        await gate.wait()
        await original(sandbox_id)

    client.delete = slow_delete  # type: ignore[method-assign]
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    task = asyncio.create_task(
        target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert target.attempt is not None and target.attempt.state is AttemptState.HARDENING_FAILED
    assert (await target.poll(handle)).alive is True  # delete still in flight
    gate.set()
    with pytest.raises(HardeningFailedError):
        await task
    assert (await target.poll(handle)).alive is False


async def test_a_failing_delete_does_not_mask_the_hardening_error(tmp_path: Path) -> None:
    dispatcher, client, _ = _dispatcher(prepare=_Prepare(fail=True))

    async def broken_delete(sandbox_id: str) -> None:
        raise SandboxClientError("delete failed")

    client.delete = broken_delete  # type: ignore[method-assign]
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(HardeningFailedError):
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )


async def test_result_json_counts_only_once_the_worker_has_exited(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()
    agent = _Agent(folder, result={"status": "ok"}, alive=True)
    kills = {"n": 0}

    def liveness(call: ExecCall) -> ExecResult | None:
        if call.argv[:2] == ("kill", "-0"):
            kills["n"] += 1
            return ExecResult(exit_code=0 if kills["n"] < 4 else 1, stdout="", stderr="")
        return None

    client.add_exec_handler(liveness)
    client.add_exec_handler(agent)
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    await target.start(
        handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
    )
    assert kills["n"] == 4  # kept polling while the worker was alive
    assert target.attempt is not None and target.attempt.state is AttemptState.RESULT_READY


async def test_early_result_with_a_worker_that_never_exits_times_out(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()
    client.add_exec_handler(_Agent(folder, result={"status": "ok"}, alive=True))
    target = _target(dispatcher)
    ticks = iter(range(0, 10**9, 10_000))
    target._monotonic = lambda: float(next(ticks))  # noqa: SLF001
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(SandboxRunError) as info:
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert info.value.failure_reason == "timed_out"


async def test_a_hung_prepare_worker_is_bounded_by_the_attempt_deadline(tmp_path: Path) -> None:
    import asyncio

    class _Hang(_Prepare):
        async def __call__(self, client: Any, attempt: WorkerAttempt) -> PreparedWorker:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    dispatcher, client, _ = _dispatcher(prepare=_Hang())
    target = _target(dispatcher)
    clock = {"t": 0.0}
    target._monotonic = lambda: clock["t"]  # noqa: SLF001
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    clock["t"] = 30 * 60 + 600 - 0.05  # 50 ms of the attempt budget left
    with pytest.raises(SandboxRunError) as info:
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert info.value.failure_reason == "timed_out"
    assert target.attempt is not None and target.attempt.state is AttemptState.TIMED_OUT
    assert client.list_all() == []


async def test_an_oversize_prompt_fails_the_launch_cleanly(tmp_path: Path) -> None:
    dispatcher, client, folder = _dispatcher()
    client.add_exec_handler(_Agent(folder, result={"status": "ok"}))
    bundle = _bundle(tmp_path)
    (bundle / "instructions.md").write_text("x" * (200 * 1024), encoding="utf-8")
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(SandboxRunError) as info:
        await target.start(
            handle, run_bundle_dir=bundle, repo_bundle_path=None, run_folder=tmp_path
        )
    assert info.value.failure_reason == "launch_failed"
    assert "too large" in str(info.value)


async def test_a_timeout_raised_by_prepare_worker_itself_is_not_the_budget(tmp_path: Path) -> None:
    class _Raises(_Prepare):
        async def __call__(self, client: Any, attempt: WorkerAttempt) -> PreparedWorker:
            raise TimeoutError("bootstrap sentinel never appeared")

    dispatcher, client, _ = _dispatcher(prepare=_Raises())
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(TimeoutError):
        await target.start(
            handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None, run_folder=tmp_path
        )
    assert target.attempt is not None and target.attempt.failure_reason == "prepare_worker_error"
    assert client.list_all() == []
