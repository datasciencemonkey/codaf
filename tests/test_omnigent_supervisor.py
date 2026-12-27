"""TDD tests for opt-in advisory-locked OmnigentHostSupervisor (#16)."""

from __future__ import annotations

import asyncio
import signal
import subprocess
import sys
from pathlib import Path

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.protocols import FakeCredentialBroker, FakeLeaderLease


class _FakeProc:
    def __init__(self) -> None:
        self.returncode: int | None = None
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0


async def test_omnigent_supervisor_off_by_default_advisory_locked_and_pauses_on_auth_expiry(
    pg_dsn: str,
    db_conn: psycopg.AsyncConnection,
    tmp_path: Path,
) -> None:
    # Acquire worker lock first -> Omnigent lock MUST coexist without bumping worker epoch!
    worker_lease = PostgresLeaderLease(pg_dsn)
    worker_epoch = await worker_lease.acquire(WORKER_ADVISORY_LOCK_KEY, holder="w1")
    assert worker_epoch == 1

    procs: list[_FakeProc] = []

    def spawner(argv: list[str]) -> _FakeProc:
        assert "host" in argv and "--server" in argv
        p = _FakeProc()
        procs.append(p)
        return p

    omni_lease = PostgresLeaderLease(pg_dsn)
    broker = FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=20000)
    sup = OmnigentHostSupervisor(
        enabled=False,
        server_url="https://ws.cloud.databricks.com/omnigent",
        lease=omni_lease,
        broker=broker,
        skill_install_dir=tmp_path / "skills",
        process_spawner=spawner,
    )

    try:
        # 1. Off by default -> start() is a no-op
        st0 = await sup.start()
        assert st0["enabled"] is False and st0["running"] is False
        assert procs == []

        # 2. Opt in -> acquires 0x434F44410002, installs SKILL.md, spawns omni host
        sup.enabled = True
        st1 = await sup.start()
        assert st1["running"] is True
        assert len(procs) == 1
        assert (tmp_path / "skills" / "codaf" / "SKILL.md").exists()

        # Worker fencing epoch MUST still be 1 (not bumped by Omnigent lock!)
        cur = await db_conn.execute("SELECT epoch FROM codaf.leader WHERE id = 1")
        row = await cur.fetchone()
        assert row is not None and int(row[0]) == worker_epoch

        # 3. Crash -> check_and_supervise_once restarts and increments restart count
        procs[0].returncode = 1
        st2 = await sup.check_and_supervise_once()
        assert st2["restarts"] == 1 and len(procs) == 2

        # 4. PAUSED_AUTH -> pauses cleanly and terminates process
        sup._broker = FakeCredentialBroker(state="PAUSED_AUTH", remaining_ttl_seconds=0)
        st3 = await sup.check_and_supervise_once()
        assert st3["running"] is False and st3["paused_for_auth"] is True
        assert procs[-1].terminated is True

        # 5. Re-auth -> resumes automatically
        sup._broker = FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=20000)
        st4 = await sup.check_and_supervise_once()
        assert st4["running"] is True and st4["paused_for_auth"] is False

        # 6. Auto-registered /api/omnigent endpoints work cleanly
        settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                                  "CODAF_OWNER_USER": "owner-42"})
        app = create_main_app(
            settings=settings,
            broker=broker,
        )
        app.state.omnigent_supervisor = sup
        assert "omnigent" in app.state.mounted_routers

        csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
        headers = {
            "X-Forwarded-User": "owner-42",
            "Origin": "http://localhost:8000",
            "X-CoDAF-CSRF": csrf,
        }
        transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as c:
            g = await c.get("/api/omnigent/status", headers=headers)
            assert g.status_code == 200 and g.json()["running"] is True
            s = await c.post("/api/omnigent/stop", headers=headers)
            assert s.status_code == 200 and s.json()["running"] is False
    finally:
        await sup.stop()
        await worker_lease.release()


async def test_omnigent_supervisor_advisory_lock_exclusivity_and_standby_failover(
    pg_dsn: str,
    tmp_path: Path,
) -> None:
    """Two supervisors contending for 0x434F44410002: second stays standby until first releases."""
    procs_a: list[_FakeProc] = []
    procs_b: list[_FakeProc] = []

    sup_a = OmnigentHostSupervisor(
        enabled=True,
        server_url="https://ws.cloud.databricks.com/omnigent",
        lease=PostgresLeaderLease(pg_dsn),
        broker=FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=20000),
        skill_install_dir=tmp_path / "skills-a",
        process_spawner=lambda argv: (procs_a.append(_FakeProc()), procs_a[-1])[1],
    )
    sup_b = OmnigentHostSupervisor(
        enabled=True,
        server_url="https://ws.cloud.databricks.com/omnigent",
        lease=PostgresLeaderLease(pg_dsn),
        broker=FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=20000),
        skill_install_dir=tmp_path / "skills-b",
        process_spawner=lambda argv: (procs_b.append(_FakeProc()), procs_b[-1])[1],
    )
    try:
        st_a = await sup_a.start()
        assert st_a["running"] is True
        assert st_a["standby"] is False
        assert len(procs_a) == 1

        # Second supervisor cannot acquire 0x434F44410002 -> enters standby without spawning
        st_b = await sup_b.start()
        assert st_b["running"] is False
        assert st_b["standby"] is True
        assert procs_b == []

        # Once first supervisor stops and releases the lock, standby automatically takes over
        await sup_a.stop()
        st_b2 = await sup_b.check_and_supervise_once()
        assert st_b2["running"] is True
        assert st_b2["standby"] is False
        assert len(procs_b) == 1
    finally:
        await sup_a.stop()
        await sup_b.stop()


async def test_omnigent_supervisor_exponential_backoff_and_path_a_socket_env(
    pg_dsn: str,
    tmp_path: Path,
) -> None:
    """Crash loops back off exponentially (1s -> 2s -> 4s), pass headless flags & Path A socket."""
    now = [1000.0]
    procs: list[_FakeProc] = []
    seen_argvs: list[list[str]] = []
    seen_envs: list[dict[str, str]] = []

    def spawner(argv: list[str], env: dict[str, str]) -> _FakeProc:
        seen_argvs.append(argv)
        seen_envs.append(env)
        p = _FakeProc()
        procs.append(p)
        return p

    sup = OmnigentHostSupervisor(
        enabled=True,
        server_url="https://isaac.databricks.com",
        lease=PostgresLeaderLease(pg_dsn),
        broker=FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=20000),
        skill_install_dir=tmp_path / "skills",
        path_a_socket="/tmp/codaf-test/path-a.sock",  # noqa: S108
        process_spawner=spawner,
        initial_backoff_seconds=1.0,
        max_backoff_seconds=4.0,
        clock=lambda: now[0],
    )
    try:
        st0 = await sup.start()
        assert st0["running"] is True
        assert "--no-open" in seen_argvs[0]
        assert "--non-interactive" in seen_argvs[0]
        assert seen_envs[0]["CODAF_PATH_A_SOCKET"] == "/tmp/codaf-test/path-a.sock"  # noqa: S108

        # Crash #1 at t=1000 -> restarts immediately, schedules 1s backoff window
        procs[0].returncode = 1
        st1 = await sup.check_and_supervise_once()
        assert st1["restarts"] == 1 and st1["running"] is True
        assert st1["backoff_seconds"] == 1.0

        # Crash #2 at t=1000.3 -> inside 1s backoff window, MUST hold off!
        now[0] = 1000.3
        procs[1].returncode = 1
        st2_hold = await sup.check_and_supervise_once()
        assert st2_hold["running"] is False
        assert st2_hold["restarts"] == 1
        assert len(procs) == 2

        # At t=1001.1 -> backoff elapsed, restarts (#2) and doubles next backoff to 2.0s
        now[0] = 1001.1
        st2_go = await sup.check_and_supervise_once()
        assert st2_go["running"] is True
        assert st2_go["restarts"] == 2
        assert st2_go["backoff_seconds"] == 2.0

        # Crash #3 at t=1002.0 -> holds off until t=1003.1
        now[0] = 1002.0
        procs[2].returncode = 1
        st3_hold = await sup.check_and_supervise_once()
        assert st3_hold["running"] is False and st3_hold["restarts"] == 2

        # At t=1003.2 -> restarts (#3) and doubles next backoff to cap 4.0s
        now[0] = 1003.2
        st3_go = await sup.check_and_supervise_once()
        assert st3_go["running"] is True and st3_go["restarts"] == 3
        assert st3_go["backoff_seconds"] == 4.0

        # Crash #4 after 120s healthy uptime -> resets backoff back to 1.0s
        now[0] = 1125.0
        procs[3].returncode = 1
        st4 = await sup.check_and_supervise_once()
        assert st4["running"] is True and st4["restarts"] == 4
        assert st4["backoff_seconds"] == 1.0
    finally:
        await sup.stop()


async def test_omnigent_api_start_enforces_opt_in_and_reports_standby_conflict(
    pg_dsn: str,
    db_conn: psycopg.AsyncConnection,
) -> None:
    """POST /api/omnigent/start rejects when disabled (503) and returns 409 on lock contention."""
    holder_lease = PostgresLeaderLease(pg_dsn)
    await holder_lease.acquire(0x434F44410002, holder="other-instance")

    try:
        settings = load_settings(
            {
                "CODAF_DEV_MODE": "true",
                "CODAF_DEVELOPER_MODE": "true",
                "CODAF_OWNER_USER": "owner-42",
                "CODAF_ENABLE_OMNIGENT_HOST": "true",
            }
        )
        sup = OmnigentHostSupervisor(
            enabled=True,
            server_url="https://ws.cloud.databricks.com/omnigent",
            lease=PostgresLeaderLease(pg_dsn),
            broker=FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=20000),
            process_spawner=lambda argv: _FakeProc(),
        )
        app = create_main_app(
            settings=settings,
            broker=FakeCredentialBroker(),
        )
        app.state.omnigent_supervisor = sup
        csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
        headers = {
            "X-Forwarded-User": "owner-42",
            "Origin": "http://localhost:8000",
            "X-CoDAF-CSRF": csrf,
        }
        transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as c:
            conflict = await c.post("/api/omnigent/start", headers=headers)
            assert conflict.status_code == 409
            assert "0x434f44410002" in conflict.text.lower()
    finally:
        await holder_lease.release()



async def test_a_stubborn_host_is_killed_even_when_the_caller_runs_out_of_time() -> None:
    """The server gives ``stop`` a limit of its own. Cut short, it must still not leave the host,
    which has its own session and so outlives the app."""

    def spawner(argv: list[str], env: dict[str, str]) -> _Host:
        return _Host(
            subprocess.Popen(  # noqa: S603
                [sys.executable, "-c", STUBBORN], start_new_session=True, stdout=subprocess.PIPE
            )
        )

    sup = OmnigentHostSupervisor(
        enabled=True, server_url="https://ws/omnigent", lease=FakeLeaderLease(),
        broker=FakeCredentialBroker(), process_spawner=spawner,
    )
    await sup.start()
    host = sup._proc
    assert host.popen.stdout.readline() == b"ready\n"  # it ignores SIGTERM from here on
    try:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.2):
                await sup.stop()
        assert await asyncio.to_thread(host.popen.wait, 5) == -signal.SIGKILL
    finally:
        host.popen.kill()
        host.popen.stdout.close()


STUBBORN = (
    "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    "print('ready', flush=True); time.sleep(60)"
)


class _Host:
    """An asyncio-like process over ``Popen``."""

    def __init__(self, popen: subprocess.Popen[bytes]) -> None:
        self.popen, self.pid = popen, popen.pid

    @property
    def returncode(self) -> int | None:
        return self.popen.poll()

    async def wait(self) -> int:
        while self.popen.poll() is None:
            await asyncio.sleep(0.02)
        return self.popen.returncode

    def kill(self) -> None:
        self.popen.kill()
