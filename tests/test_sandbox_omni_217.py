"""TDD (#217, PR1b): ``SandboxTarget`` launches Omnigent-session workers (``CODAF_WORKER_MODE``).

Over ``InMemorySandboxClient`` and the #139 rigs: the omni branch runs ``ug upgrade`` before the
hardening, hands the wrapper ``--omni`` and its host, and reads the session id the wrapper writes
to the run folder, bound to that host. Headless stays the fallback.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.fake_sandbox import ExecCall, InMemorySandboxClient

from codaf.execution.sandbox import SandboxDispatcher, SandboxTarget
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.sandbox import ExecResult
from codaf.protocols import FakeCredentialBroker
from test_sandbox_dispatcher_139 import (
    BASE,
    FACTORY,
    FOLDER,
    HOST,
    OWNER,
    RUN,
    _bundle,
    _no_sleep,
    _Prepare,
    _RunFolder,
)

WSID = "7474645105283837"
SESSION = "2191518998662205"


class _OmniAgent:
    """The Sandbox side: ``ug upgrade`` finishes, the launcher 'runs' the wrapper, which writes
    ``omni_file(host_id)`` and then result.json. ``timeline`` orders the steps."""

    def __init__(self, client: InMemorySandboxClient, folder: _RunFolder, timeline: list[str],
                 omni_file: Any = None) -> None:
        self.client = client
        self.folder = folder
        self.timeline = timeline
        self.omni_file = omni_file
        self.launch: ExecCall | None = None

    def __call__(self, call: ExecCall) -> ExecResult | None:
        tag = next((a for a in call.argv if a.startswith("pf-")), "")
        if tag == "pf-ug":
            self.timeline.append("ug upgrade")
            return ExecResult(0, "", "")
        if tag == "pf-ug-poll":
            return ExecResult(0, "0\n", "")
        if tag == "pf-launch":
            self.timeline.append("launch")
            self.launch = call
            if self.omni_file is not None:
                host_id = json.loads(self.manifest(call))["omni"]["host_id"]
                self.folder.files[f"{FOLDER}/omni.json"] = self.omni_file(host_id)
            self.folder.files[f"{FOLDER}/result.json"] = b'{"status": "ok", "exit_code": 0}'
            self.folder.files[f"{FOLDER}/result.bundle"] = b"BUNDLE"
            return ExecResult(0, "4242\n", "")
        if call.argv[:2] == ("kill", "-0"):
            return ExecResult(1, "", "")
        return None

    def manifest(self, call: ExecCall) -> bytes:
        files = self.client._live(call.sandbox_id).files
        return files[call.argv[12]][0]


class _TimedPrepare(_Prepare):
    def __init__(self, timeline: list[str]) -> None:
        super().__init__()
        self.timeline = timeline

    async def __call__(self, client: Any, attempt: Any) -> Any:
        self.timeline.append("prepare_worker")
        return await super().__call__(client, attempt)


class _Verifier:
    """The owner-side check that a session belongs to this attempt's host."""

    def __init__(self, answer: bool | None = True) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, host_id: str, session_id: str) -> bool | None:
        self.calls.append((host_id, session_id))
        return self.answer


async def _attempt(
    tmp_path: Path, *, mode: str = "omni", workspace_id: str | None = WSID,
    harness: str = "claude", omni_file: Any = None, verifier: Any = None,
) -> tuple[SandboxTarget, _OmniAgent, list[str]]:
    provider = BrokerCredentialProvider(FakeCredentialBroker(token="tok-217"))
    client = InMemorySandboxClient(credential_provider=provider)
    folder = _RunFolder()
    timeline: list[str] = []
    agent = _OmniAgent(client, folder, timeline, omni_file)
    client.add_exec_handler(agent)
    dispatcher = SandboxDispatcher(
        client=client, credentials=provider, prepare_worker=_TimedPrepare(timeline),
        run_folder_reader=folder, workspace_host=HOST, owner_workspace_user=OWNER,
        poll_interval_seconds=0, sleep=_no_sleep, worker_mode=mode, workspace_id=workspace_id,
        omni_verifier=verifier or _Verifier(),
    )
    target = dispatcher("sandbox", {"config": {**FACTORY["config"], "harness": harness}})
    assert isinstance(target, SandboxTarget)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    await target.start(handle, run_bundle_dir=_bundle(tmp_path, harness=harness),
                       repo_bundle_path=None, run_folder=tmp_path / "r")
    return target, agent, timeline


def _session_file(session: str = SESSION, host: str | None = None) -> Any:
    return lambda host_id: json.dumps({"host_id": host or host_id, "session_id": session}).encode()


async def test_omni_upgrades_ug_before_the_hardening_and_hands_the_wrapper_its_host(
    tmp_path: Path,
) -> None:
    target, agent, timeline = await _attempt(tmp_path, omni_file=_session_file())
    assert timeline == ["ug upgrade", "prepare_worker", "launch"]
    assert agent.launch is not None
    assert agent.launch.argv[-3:] == ("", "", "omni")  # no wip.bundle, then the mode
    manifest = json.loads(agent.manifest(agent.launch))
    record = target.attempt
    assert record is not None and record.omni_host_id is not None
    assert manifest["omni"] == {
        "workspace_host": HOST, "workspace_id": WSID, "host_id": record.omni_host_id,
        "host_name": record.sandbox_id, "title": f"PartyFact run {RUN}",
    }
    assert len(record.omni_host_id) == 32 and int(record.omni_host_id, 16) >= 0


@pytest.mark.parametrize(
    ("omni_file", "verified", "expected"),
    [
        (_session_file(), True, SESSION),
        (_session_file(host="0" * 32), True, None),  # the file names another host
        (_session_file(session="../c/1"), True, None),
        (_session_file(session=f"{SESSION}\n"), True, None),  # passes `$`, fails the DB CHECK
        # The agent knows the host id and can rewrite the file: the owner's Omnigent API has the
        # last word on whose session it is
        (_session_file(), False, None),
    ],
)
async def test_the_session_id_comes_from_the_run_folder_only_for_this_attempts_host(
    tmp_path: Path, omni_file: Any, verified: bool, expected: str | None
) -> None:
    target, _, _ = await _attempt(tmp_path, omni_file=omni_file, verifier=_Verifier(verified))
    assert target.attempt is not None and target.attempt.omni_session_id == expected


@pytest.mark.parametrize(
    "overrides", [{"harness": "codex"}, {"workspace_id": None}, {"mode": "headless"}]
)
async def test_headless_is_the_fallback(tmp_path: Path, overrides: dict[str, Any]) -> None:
    target, agent, timeline = await _attempt(tmp_path, **overrides)
    assert timeline == ["prepare_worker", "launch"]
    assert agent.launch is not None and "omni" not in agent.launch.argv
    assert "omni" not in json.loads(agent.manifest(agent.launch))
    assert target.attempt is not None and target.attempt.omni_host_id is None


def test_the_launcher_runs_the_wrapper_with_omni_after_an_empty_wip(tmp_path: Path) -> None:
    import subprocess
    import sys

    from codaf.execution.sandbox import LAUNCH_SCRIPT
    from test_sandbox_dispatcher_139 import _git

    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "a.txt").write_text("1", encoding="utf-8")
    _git(origin, "add", ".")
    _git(origin, "commit", "-q", "-m", "init")
    base = _git(origin, "rev-parse", "HEAD")
    (tmp_path / "launch.sh").write_bytes(LAUNCH_SCRIPT)
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        "import json, os, sys\n"
        "open(os.path.join(os.environ['CODAF_RUN_FOLDER'], 'argv.json'), 'w')"
        ".write(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    run_folder = tmp_path / "run"
    subprocess.run(  # noqa: S603
        ["/bin/sh", str(tmp_path / "launch.sh"), str(origin), base, "codaf/7-run_x",
         str(run_folder), str(tmp_path / "work"), "m.json", str(wrapper), "", "", "omni"],
        cwd=tmp_path, check=True, capture_output=True,
        env={"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path)},
    )
    argv = json.loads((run_folder / "argv.json").read_text())
    assert argv == ["--omni", "--manifest", "m.json", "--work-dir", str(tmp_path / "work")]


def test_codaf_worker_mode_defaults_to_headless_and_refuses_unknown_modes() -> None:
    from codaf.config import ConfigurationError, load_settings

    base = {"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"}
    assert load_settings(base).worker_mode == "headless"
    assert load_settings({**base, "CODAF_WORKER_MODE": " Omni "}).worker_mode == "omni"
    with pytest.raises(ConfigurationError, match="CODAF_WORKER_MODE"):
        load_settings({**base, "CODAF_WORKER_MODE": "tmux"})


async def test_the_database_keeps_only_plain_omni_ids(db_conn: Any) -> None:
    import psycopg

    insert = """
        INSERT INTO codaf.sandbox_attempts
          (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id,
           omni_host_id, omni_session_id)
        VALUES (%s, 'pf-run-r1', 'r1', 'a1', 't', 'u', 'f', %s, %s)
    """
    await db_conn.execute(insert, ("sbx-1", "a" * 32, SESSION))
    for host_id, session_id in (("A" * 32, None), ("a" * 32, "x/../1")):
        with pytest.raises(psycopg.errors.CheckViolation):
            async with db_conn.transaction():
                await db_conn.execute(insert, ("sbx-2", host_id, session_id))


async def test_the_worker_records_the_attempts_omni_ids_while_it_runs(
    pg_dsn: str, db_conn: Any, tmp_path: Path
) -> None:
    from test_worker_sandbox_dispatch_139 import _no_sleep as _yield  # yields to the worker
    from test_worker_sandbox_dispatch_139 import _Rig, _seed, _worker

    await _seed(db_conn)
    rig = _Rig()
    rig.dispatcher = SandboxDispatcher(
        client=rig.client, credentials=rig.provider, prepare_worker=rig.prepare,
        run_folder_reader=rig.folder, workspace_host=HOST, owner_workspace_user=OWNER,
        poll_interval_seconds=0, sleep=_yield, worker_mode="omni", workspace_id=WSID,
        omni_verifier=_Verifier(),
    )

    def sandbox(call: ExecCall) -> ExecResult | None:
        tag = next((a for a in call.argv if a.startswith("pf-")), "")
        if tag == "pf-ug-poll":
            return ExecResult(0, "0\n", "")
        if tag == "pf-launch":
            manifest = json.loads(rig.client._live(call.sandbox_id).files[call.argv[12]][0])
            host_id = manifest["omni"]["host_id"]
            rig.folder.files[f"{call.argv[10]}/omni.json"] = json.dumps(
                {"host_id": host_id, "session_id": SESSION}).encode()
            return ExecResult(0, "99\n", "")
        return None  # kill -0: the wrapper is still running

    rig.client.add_exec_handler(sandbox)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        for _ in range(50):  # the target polls; the next tick records what it learned
            await worker.tick()
            cur = await db_conn.execute(
                "SELECT omni_host_id, omni_session_id FROM codaf.sandbox_attempts"
            )
            host_id, session_id = (await cur.fetchone()) or (None, None)
            if session_id is not None:
                break
        assert host_id is not None and len(host_id) == 32
        assert session_id == SESSION
    finally:
        await worker.stop()


async def test_the_floor_links_each_runs_omni_session_built_from_its_ids(db_conn: Any) -> None:
    from dataclasses import replace

    from test_floorplan_views_198 import (
        _app,
        _attempt,
        _by_id,
        _factory,
        _json,
        _run,
        _secure_code_broker,
    )

    await _factory(db_conn)
    for run_id, issue, attempt in (
        ("run-live", 1, {}), ("run-starting", 2, {}), ("run-over", 3, {"result": True}),
    ):
        await _run(db_conn, run_id, issue_number=issue)
        await _attempt(db_conn, run_id, **attempt)
    await db_conn.execute(
        "UPDATE codaf.sandbox_attempts SET omni_host_id = %s, omni_session_id = "
        "CASE WHEN run_id = 'run-starting' THEN NULL ELSE %s END, "
        "ended_at = CASE WHEN run_id = 'run-over' THEN NOW() END",
        ("a" * 32, SESSION),
    )
    app = _app(db_conn, _secure_code_broker("RUNNING"))
    app.state.settings = replace(app.state.settings, workspace_id=WSID)

    runs = _by_id(await _json(app, "/api/floor"))

    url = f"https://ws.example/omnigent/c/{SESSION}?o={WSID}"  # a template and ids, never stored
    assert runs["run-live"]["omni_session"] == {"state": "live", "url": url, "ended_at": None}
    assert runs["run-starting"]["omni_session"] == {
        "state": "starting", "url": None, "ended_at": None,
    }
    over = runs["run-over"]["omni_session"]
    assert (over["state"], over["url"]) == ("ended", url)  # the link outlives the Sandbox
    assert over["ended_at"] is not None


@pytest.mark.parametrize(
    ("ug_poll", "left", "reason"),
    [
        (ExecResult(0, "PENDING\n", ""), "", "ug_upgrade_timeout"),
        (None, "", "ug_upgrade_failed"),
        # A ug or ucode process still alive would keep sudo's groups past the hardening
        (ExecResult(0, "0\n", ""), "4711 /usr/local/bin/ucode daemon\n", "ug_upgrade_lingering"),
    ],
)
async def test_an_unfinished_or_broken_ug_upgrade_fails_the_attempt_before_hardening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ug_poll: ExecResult | None, left: str,
    reason: str,
) -> None:
    from codaf.execution import sandbox as sandbox_mod
    from codaf.interfaces.sandbox import SandboxClientError

    monkeypatch.setattr(sandbox_mod, "UG_UPGRADE_TIMEOUT_SECONDS", 0.0)
    provider = BrokerCredentialProvider(FakeCredentialBroker(token="tok-217"))
    client = InMemorySandboxClient(credential_provider=provider)

    def ug(call: ExecCall) -> ExecResult | None:
        if "pf-ug-poll" in call.argv:
            if ug_poll is None:
                raise SandboxClientError("exec failed")
            return ug_poll
        if "pf-ug-left" in call.argv:
            return ExecResult(0 if left else 1, left, "")
        return None

    client.add_exec_handler(ug)
    prepare = _Prepare()
    dispatcher = SandboxDispatcher(
        client=client, credentials=provider, prepare_worker=prepare, run_folder_reader=_RunFolder(),
        workspace_host=HOST, owner_workspace_user=OWNER, poll_interval_seconds=0,
        sleep=_no_sleep, worker_mode="omni", workspace_id=WSID, omni_verifier=_Verifier(),
    )
    target = dispatcher("sandbox", FACTORY)
    assert isinstance(target, SandboxTarget)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    with pytest.raises(Exception, match="ug upgrade"):
        await target.start(handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None,
                           run_folder=tmp_path / "r")
    assert target.attempt is not None and target.attempt.failure_reason == reason
    assert prepare.calls == [] and client.list_all() == []


async def test_the_owner_side_check_asks_omnigent_whose_session_it_is() -> None:
    import httpx

    from codaf.execution.omni import OmniSessionVerifier

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        owner = "a" * 32 if request.url.path.endswith(f"/{SESSION}") else "b" * 32
        return httpx.Response(200, json={"id": SESSION, "host_id": owner})

    provider = BrokerCredentialProvider(FakeCredentialBroker(token="tok-217"))
    verify = OmniSessionVerifier(HOST, WSID, provider, transport=httpx.MockTransport(handler))
    assert await verify("a" * 32, SESSION) is True
    assert await verify("c" * 32, SESSION) is False
    request = seen[0]
    assert str(request.url) == f"{HOST}/api/2.0/omnigent/v1/sessions/{SESSION}"
    assert request.headers["authorization"] == "Bearer tok-217"
    assert request.headers["x-databricks-org-id"] == WSID
    assert request.headers["x-databricks-omnigent-slice-key"] == "a" * 32


async def test_a_result_that_lands_just_after_the_worker_exits_still_counts(
    tmp_path: Path,
) -> None:
    # The Workspace API can show result.json a poll after the wrapper exited (FUSE): one
    # "dead and no result" read is not yet a lost attempt
    from test_sandbox_dispatcher_139 import _Agent, _dispatcher, _target

    dispatcher, client, folder = _dispatcher()
    client.add_exec_handler(_Agent(folder, result=None, alive=False))
    reads = {"n": 0}
    original = folder.read_file

    async def late(path: str, *, max_bytes: int) -> bytes | None:
        if path.endswith("/result.json"):
            reads["n"] += 1
            if reads["n"] == 2:
                folder.files[path] = b'{"status": "ok", "exit_code": 0}'
        return await original(path, max_bytes=max_bytes)

    folder.read_file = late  # type: ignore[method-assign]
    target = _target(dispatcher)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    await target.start(handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None,
                       run_folder=tmp_path)
    assert target.attempt is not None and target.attempt.state.value == "result_ready"
