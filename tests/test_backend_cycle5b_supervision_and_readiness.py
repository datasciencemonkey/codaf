"""TDD tests for Issue #56: worker/Omnigent supervision, lease recovery, readiness & 15s SIGTERM."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.migrations import run_migrations
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.protocols import FakeCredentialBroker, FakeLeaderLease
from codaf.runtime import bootstrap_runtime
from codaf.server import DualListenerServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def test_worker_supervision_recovers_lost_lease_bumps_epoch_and_survives_standby(
    pg_dsn: str,
) -> None:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": "owner-42"})
    # Hold the worker advisory lock from an external competing lease -> worker starts in standby
    competing_lease = PostgresLeaderLease(pg_dsn)
    async with bootstrap_runtime(settings, dsn=pg_dsn, cred_key="v1:test-key") as rt:
        dev = rt.parts["developer"]
        ep1 = await competing_lease.acquire(WORKER_ADVISORY_LOCK_KEY, holder="other-pod")
        assert ep1 >= 1

        stop = asyncio.Event()
        worker_task = asyncio.create_task(
            dev.run_worker_loop(stop, tick_interval_seconds=0.05, retry_backoff_seconds=0.05)
        )
        try:
            await asyncio.sleep(0.15)
            # Worker MUST stay alive in standby without crashing!
            assert not worker_task.done()
            assert dev.worker.is_leader is False

            # Release competing lock -> worker automatically acquires leader and bumps epoch!
            await competing_lease.release()
            for _ in range(40):
                if dev.worker.is_leader:
                    break
                await asyncio.sleep(0.05)
            assert dev.worker.is_leader is True
            ep2 = dev.worker.fencing_epoch
            assert ep2 > ep1

            # Simulate lost advisory lease connection -> worker detects lease_lost & re-acquires!
            await dev.worker._lease.release()
            for _ in range(40):
                if dev.worker.is_leader and dev.worker.fencing_epoch > ep2:
                    break
                await asyncio.sleep(0.05)
            assert dev.worker.is_leader is True
            assert dev.worker.fencing_epoch > ep2
        finally:
            stop.set()
            await asyncio.wait_for(worker_task, timeout=3.0)
            await competing_lease.release()


async def test_omnigent_supervisor_start_is_idempotent_without_leaking_child() -> None:
    spawned: list[object] = []

    class _FakeProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.terminated = False

        def terminate(self) -> None:
            self.terminated = True
            self.returncode = 0

    def spawner(argv: list[str], env: dict[str, str] | None = None) -> _FakeProc:
        p = _FakeProc()
        spawned.append(p)
        return p

    sup = OmnigentHostSupervisor(
        enabled=True,
        server_url="https://ws.cloud.databricks.com/omnigent",
        lease=FakeLeaderLease(),
        broker=FakeCredentialBroker(),
        process_spawner=spawner,
    )
    st1 = await sup.start()
    st2 = await sup.start()
    assert st1["running"] is True and st2["running"] is True
    assert len(spawned) == 1, "Second start() must be idempotent and never leak a duplicate child"
    await sup.stop()


async def test_health_ready_returns_503_when_degraded_and_attention_flags_stale_heartbeat(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    # Seed a stale worker heartbeat (10 minutes old)
    await db_conn.execute(
        """
        INSERT INTO codaf.heartbeat (worker_id, fencing_epoch, at, auth_state)
        VALUES ('w-old', 1, NOW() - INTERVAL '10 minutes', 'RUNNING')
        """
    )

    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_BUILD_VARIANT": "dev",
            "CODAF_DEVELOPER_MODE": "true",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "reject_local",
        }
    )
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn

    # /api/health/ready is accessible from localhost probe and returns 200 when healthy
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
        base_url="https://codaf.cloud.databricksapps.com",
    ) as local_client:
        r_ok = await local_client.get("/api/health/ready")
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "ready"

        # Mark worker degraded -> /api/health/ready returns 503
        class _DegradedWorker:
            is_leader = False
            degraded_reason = "lease_lost"
            paused = False

        app.state.worker = _DegradedWorker()
        r_deg = await local_client.get("/api/health/ready")
        assert r_deg.status_code == 503
        assert r_deg.json()["status"] == "degraded"

    # /api/attention surfaces stale_heartbeat
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url="https://codaf.cloud.databricksapps.com",
    ) as ext_client:
        att = await ext_client.get("/api/attention", headers={"X-Forwarded-User": "owner-42"})
        assert att.status_code == 200
        kinds = [item["kind"] for item in att.json()["items"]]
        assert "stale_heartbeat" in kinds


async def test_dual_listener_sets_8s_graceful_shutdown_and_worker_crash_does_not_kill_asgi(
    tmp_path: Path,
) -> None:
    sock_path = tmp_path / "sock" / "path-a.sock"
    port = _free_port()
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_DEVELOPER_MODE": "true",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_PORT": str(port),
            "CODAF_PATH_A_SOCKET": str(sock_path),
        }
    )

    crashes = 0

    async def flaky_worker(stop: asyncio.Event) -> None:
        nonlocal crashes
        crashes += 1
        if crashes == 1:
            raise RuntimeError("simulated transient worker crash")
        await stop.wait()

    srv = DualListenerServer(
        settings=settings,
        broker=FakeCredentialBroker(),
        background={"codaf-worker": flaky_worker},
    )
    assert srv._tcp_server.config.timeout_graceful_shutdown == 8
    assert srv._uds_server.config.timeout_graceful_shutdown == 8

    task = asyncio.create_task(srv.serve())
    try:
        await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
        await asyncio.sleep(0.25)
        # ASGI server MUST still be alive after transient worker crash!
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=3.0) as c:
            h = await c.get("/api/health")
            assert h.status_code == 200
        assert crashes >= 1
    finally:
        srv.request_shutdown()
        await asyncio.wait_for(task, timeout=5.0)
