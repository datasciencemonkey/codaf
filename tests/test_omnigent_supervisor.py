"""TDD tests for opt-in advisory-locked OmnigentHostSupervisor (#16)."""

from __future__ import annotations

from pathlib import Path

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.protocols import FakeCredentialBroker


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
        settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
        app = create_main_app(
            settings=settings,
            webauthn_store=PostgresWebAuthnStore(db_conn),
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
