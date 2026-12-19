"""TDD (#191): approve-and-resume through the real worker loop (spec §9.5, §6.4, §20 items 2, 7).

Real embedded Postgres + ``InMemorySandboxClient``, the real API for the owner's decision, and
pf-guard itself for the final check. One attempt is denied and pauses (exit 42), the owner
approves in the API, and the next attempt allows exactly that hash. The negative cases: a
forged hash, a self-protection command, a signed-out (OBO) owner, and an approval replayed on a
later attempt.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from pathlib import Path
from typing import Any

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.execution.sandbox import SandboxDispatcher
from codaf.execution.worker_bootstrap import files
from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.fake_sandbox import ExecCall, InMemorySandboxClient
from codaf.interfaces.sandbox import ExecResult
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    APPROVED_COMMANDS_PATH,
    REQUIRED_PREFLIGHT_CHECKS,
    PreflightCheck,
    PreparedWorker,
    WorkerAttempt,
)
from codaf.protocols import FakeCredentialBroker
from codaf.worker.loop import FactoryWorker
from pf_hooks_support import guard_config, load_hook, write_config

HOST = "https://ws-191.cloud.databricks.com"
OWNER = "owner@example.com"
BASE = "b" * 40
BASE_URL = "http://localhost:8000"
SID = "3f2b8c1e-0a4d-4e6f-9b7a-1c2d3e4f5a6b"
CMD = "databricks jobs delete 123"
NEVER = "databricks apps deploy partyfact --source-code-path /tmp/evil"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class _Folder:
    """The Workspace run folder the dispatcher reads (and the fake agent writes)."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def read_file(self, path: str, *, max_bytes: int) -> bytes | None:
        return self.files.get(path)


class _Prepare:
    def __init__(self) -> None:
        self.attempts: list[WorkerAttempt] = []

    async def __call__(self, client: Any, attempt: WorkerAttempt) -> PreparedWorker:
        self.attempts.append(attempt)
        checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
        return PreparedWorker(attempt, checks, AGENT_BINARIES[attempt.harness])


class _Rig:
    """One fake agent per launch: ``denials[i]`` are the calls pf-guard denied in attempt i."""

    def __init__(self, denials: list[list[str]], *, signed_in: bool = True) -> None:
        self.broker = FakeCredentialBroker(
            state="RUNNING" if signed_in else "UNAUTHENTICATED", remaining_ttl_seconds=50_000
        )
        provider = BrokerCredentialProvider(self.broker)
        self.client = InMemorySandboxClient(credential_provider=provider)
        self.folder = _Folder()
        self.prepare = _Prepare()
        self.uploads: dict[str, bytes] = {}
        self.denials = denials
        self.launches = 0
        upload = self.client.upload

        async def _record(sandbox_id: str, path: str, data: bytes, *, mode: int = 0o644) -> None:
            self.uploads[path] = data
            await upload(sandbox_id, path, data, mode=mode)

        self.client.upload = _record  # type: ignore[method-assign]
        self.client.add_exec_handler(self._agent)
        self.dispatcher = SandboxDispatcher(
            client=self.client,
            credentials=provider,
            prepare_worker=self.prepare,
            run_folder_reader=self.folder,
            workspace_host=HOST,
            owner_workspace_user=OWNER,
            poll_interval_seconds=0,
            sleep=_no_sleep,
        )

    def _agent(self, call: ExecCall) -> ExecResult | None:
        if "pf-launch" in call.argv:
            run_folder = call.argv[10]
            denied = self.denials[self.launches] if self.launches < len(self.denials) else []
            self.launches += 1
            files_ = self.folder.files
            if denied:
                lines = [
                    {"tool": "Bash", "command": c, "sha256": "f" * 64, "approvable": True}
                    for c in denied
                ]
                files_[f"{run_folder}/approval_requests.jsonl"] = "".join(
                    json.dumps(x) + "\n" for x in lines
                ).encode()
                files_[f"{run_folder}/session.jsonl"] = b'{"type":"user"}\n'
                files_[f"{run_folder}/session.json"] = json.dumps(
                    {"harness": "claude", "session_id": SID, "relative_path": f"-x/{SID}.jsonl"}
                ).encode()
                files_[f"{run_folder}/wip.bundle"] = b"# v2 git bundle\n"
                result = {
                    "status": "awaiting_input",
                    "exit_code": 42,
                    "session_id": SID,
                    "question": "PartyFact's guard blocked a call",
                    "approval_requests": len(denied),
                }
            else:
                result = {"status": "failed", "exit_code": 1}
            files_[f"{run_folder}/result.json"] = json.dumps(result).encode()
            return ExecResult(exit_code=0, stdout="99\n", stderr="")
        if call.argv[:2] == ("kill", "-0"):
            return ExecResult(exit_code=1, stdout="", stderr="")
        return None


async def _no_sleep(_s: float) -> None:
    await asyncio.sleep(0)


async def _seed(db: psycopg.AsyncConnection) -> None:
    await FactoryRepo(db).upsert_factory(
        factory_id="f-191",
        team_id="t1",
        launched_by=OWNER,
        owner=OWNER,
        name="Approvals factory",
        config=FactoryConfig(
            intent="validate", repo="acme/connector", execution_target="sandbox",
            wall_clock_limit_minutes=30,
        ),
    )
    await db.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash, paths, depends_on,
           est_usd, approved_by, approved_at, approved_body_hash, approved_paths,
           approved_depends_on, gate_state)
        VALUES ('f-191', 7, 't1', %s, 'Do it', 'h', ARRAY['**'], '{}', 1.0, %s, NOW(), 'h',
                ARRAY['**'], '{}', 'approved')
        """,
        (OWNER, OWNER),
    )
    await RunEventRepo(db).create_run(
        run_id="run_a", team_id="t1", launched_by=OWNER, factory_id="f-191", issue_number=7,
        target="sandbox", base_sha=BASE,
    )


async def _worker(pg_dsn: str, db: psycopg.AsyncConnection, rig: _Rig, tmp: Path) -> FactoryWorker:
    worker = FactoryWorker(
        conn=db,
        lease=PostgresLeaderLease(pg_dsn),
        broker=rig.broker,
        runs_root=tmp / "runs",
        target_resolver=rig.dispatcher,
        workspace_host=HOST,
    )
    await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
    return worker


async def _cycle(worker: FactoryWorker) -> None:
    """Dispatch, let the attempt finish, reconcile."""
    await worker.tick()
    tasks = {a.task for a in worker._active.values()}
    if tasks:
        await asyncio.wait(tasks, timeout=5)
    await worker.tick()


async def _api(
    db: psycopg.AsyncConnection, rig: _Rig, method: str, path: str, body: Any = None
) -> httpx.Response:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": OWNER})
    app = create_main_app(
        settings=settings, webauthn_store=PostgresWebAuthnStore(db), broker=rig.broker
    )
    app.state.db_conn = db
    hdrs = {
        "X-Forwarded-User": OWNER,
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": issue_csrf_token(settings.csrf_secret, OWNER),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)), base_url=BASE_URL
    ) as client:
        return await client.request(method, path, json=body, headers=hdrs)


async def _card(db: psycopg.AsyncConnection, rig: _Rig, run_id: str) -> dict[str, Any]:
    resp = await _api(db, rig, "GET", "/api/attention")
    assert resp.status_code == 200
    [card] = [i for i in resp.json()["items"] if i.get("run_id") == run_id]
    return card


async def _decide(
    db: psycopg.AsyncConnection, rig: _Rig, run_id: str, request: dict[str, Any], verb: str,
    **body: Any,
) -> httpx.Response:
    path = f"/api/runs/{run_id}/approvals/{request['request_id']}/{verb}"
    return await _api(db, rig, "POST", path, body)


async def _children(db: psycopg.AsyncConnection, parent: str) -> list[tuple[str, int, str]]:
    cur = await db.execute(
        "SELECT run_id, attempt, state FROM codaf.runs WHERE parent_run_id = %s", (parent,)
    )
    return [(str(r[0]), int(r[1]), str(r[2])) for r in await cur.fetchall()]


def _guard_allows(tmp: Path, attempt: WorkerAttempt, command: str) -> bool:
    """Run the real pf-guard against the approved.json this attempt's bootstrap installs."""
    guard = load_hook("pf_guard")
    rendered = {f.path: f for f in files.render_fixed_files(attempt, WorkerGuardSettings(), "w1")}
    approved = tmp / "approved.json"
    approved.write_bytes(rendered[APPROVED_COMMANDS_PATH].content)
    cfg = write_config(tmp, guard_config(tmp, attempt_id=attempt.attempt_id))
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": command}, "cwd": "/home/sandbox-agent"}
    out = io.StringIO()
    guard.run(io.StringIO(json.dumps(payload)), out, config_path=str(cfg),
              approved_path=str(approved), judge=lambda tool, subject: (False, "deny all"))
    return out.getvalue() == ""


async def test_deny_pause_approve_then_the_next_attempt_allows_exactly_that_hash(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn)
    rig = _Rig([[CMD]])
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _cycle(worker)
        card = await _card(db_conn, rig, "run_a")
        assert card["kind"] == "awaiting_input"
        [request] = card["approvals"]
        # The card's hash is the app's own sha256 of the text shown, never the record's "f"*64.
        assert (request["command"], request["command_sha256"]) == (CMD, _sha(CMD))
        assert request["approvable"] is True and request["status"] == "pending"

        resp = await _decide(
            db_conn, rig, "run_a", request, "approve", expected_command_sha256=_sha(CMD)
        )
        assert resp.status_code == 200, resp.text
        await _cycle(worker)  # the decision queues attempt 2; it is dispatched next tick
        await _cycle(worker)
        [(child, attempt_no, _)] = await _children(db_conn, "run_a")
        assert attempt_no == 2
        second = rig.prepare.attempts[-1]
        assert second.run_id == child
        assert second.approved_command_hashes == {_sha(CMD)}
        assert _guard_allows(tmp_path, second, CMD)
        assert not _guard_allows(tmp_path, second, CMD + " ")
        assert not _guard_allows(tmp_path, second, CMD.replace("123", "1234"))
        # The new Sandbox gets the work and the session, and Claude resumes the session.
        work = f"/home/sandbox-agent/.partyfact/{child}"
        assert rig.uploads[f"{work}/resume/wip.bundle"] == b"# v2 git bundle\n"
        manifest = json.loads(rig.uploads[f"{work}/bundle/manifest.json"])
        argv = manifest["harness_argv"]
        assert argv[argv.index("--resume") + 1] == SID
        assert CMD in argv[argv.index("-p") + 1]
    finally:
        await worker.stop()


async def test_a_forged_or_stale_hash_and_a_self_protection_command_are_refused(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn)
    rig = _Rig([[CMD, NEVER]])
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _cycle(worker)
        card = await _card(db_conn, rig, "run_a")
        ok, never = sorted(card["approvals"], key=lambda r: r["approvable"], reverse=True)
        assert never["approvable"] is False
        assert never["not_approvable_reason"].startswith("Never approvable")
        for expected in ("f" * 64, _sha(CMD + " ")):  # the record's hash; another text's hash
            resp = await _decide(
                db_conn, rig, "run_a", ok, "approve", expected_command_sha256=expected
            )
            assert resp.status_code == 409
        resp = await _decide(
            db_conn, rig, "run_a", never, "approve", expected_command_sha256=_sha(NEVER)
        )
        assert resp.status_code == 409
        # A free-text answer cannot stand in for the decisions either.
        resp = await _api(db_conn, rig, "POST", "/api/runs/run_a/input", {"answer": "approve all"})
        assert resp.status_code == 409
        card = await _card(db_conn, rig, "run_a")
        assert {r["status"] for r in card["approvals"]} == {"pending"}
        assert await _children(db_conn, "run_a") == []
    finally:
        await worker.stop()


async def test_a_signed_out_owner_gets_no_new_attempt_until_secure_code_sign_in(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn)
    rig = _Rig([[CMD]])
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _cycle(worker)
        [request] = (await _card(db_conn, rig, "run_a"))["approvals"]
        rig.broker._state = "UNAUTHENTICATED"  # only the OBO token is left (spec §6.4)
        resp = await _decide(
            db_conn, rig, "run_a", request, "approve", expected_command_sha256=_sha(CMD)
        )
        assert resp.status_code == 200
        await _cycle(worker)
        assert await _children(db_conn, "run_a") == []
        card = await _card(db_conn, rig, "run_a")
        assert card["kind"] == "awaiting_input" and card["sign_in_required"] is True
        assert len(rig.prepare.attempts) == 1  # no Sandbox was prepared for a new attempt
        rig.broker._state = "RUNNING"
        await _cycle(worker)
        assert [c[1] for c in await _children(db_conn, "run_a")] == [2]
    finally:
        await worker.stop()


async def test_an_approval_reaches_the_next_attempt_only(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn)
    other = "databricks jobs delete 456"
    rig = _Rig([[CMD], [other]])
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _cycle(worker)
        [request] = (await _card(db_conn, rig, "run_a"))["approvals"]
        await _decide(db_conn, rig, "run_a", request, "approve", expected_command_sha256=_sha(CMD))
        await _cycle(worker)
        await _cycle(worker)
        [(second, _, _)] = await _children(db_conn, "run_a")
        [request2] = (await _card(db_conn, rig, second))["approvals"]
        resp = await _decide(db_conn, rig, second, request2, "reject", note="Not this one.")
        assert resp.status_code == 200
        await _cycle(worker)
        await _cycle(worker)
        [(third, attempt_no, _)] = await _children(db_conn, second)
        assert attempt_no == 3
        last = rig.prepare.attempts[-1]
        assert last.run_id == third and last.approved_command_hashes == frozenset()
        assert not _guard_allows(tmp_path, last, CMD)
        manifest = json.loads(
            rig.uploads[f"/home/sandbox-agent/.partyfact/{third}/bundle/manifest.json"]
        )
        prompt = manifest["harness_argv"][manifest["harness_argv"].index("-p") + 1]
        assert "Not this one." in prompt and other in prompt
        # A later decision on the first run is refused: it is no longer awaiting input.
        resp = await _decide(
            db_conn, rig, "run_a", request, "approve", expected_command_sha256=_sha(CMD)
        )
        assert resp.status_code in {404, 409}
    finally:
        await worker.stop()
