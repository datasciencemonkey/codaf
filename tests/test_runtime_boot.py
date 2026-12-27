"""TDD tests for production bootstrap_runtime & live DB-backed Path A Unix socket (#32)."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path

import httpx
import psycopg

from codaf.cli import run_cli
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.protocols import FakeCredentialBroker
from codaf.runtime import bootstrap_runtime, resolve_pg_dsn
from codaf.server import DualListenerServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_resolve_pg_dsn_supports_url_and_pg_env_vars() -> None:
    assert (
        resolve_pg_dsn({"DATABASE_URL": "postgresql://u:p@h:5432/db"})
        == "postgresql://u:p@h:5432/db"
    )
    dsn = resolve_pg_dsn(
        {
            "PGHOST": "lakebase.local",
            "PGUSER": "sp",
            "PGDATABASE": "codaf",
            "PGPASSWORD": "p@ss:w#rd/100%",
        }
    )
    assert dsn is not None
    parsed = psycopg.conninfo.conninfo_to_dict(dsn)
    assert parsed["host"] == "lakebase.local"
    assert parsed["user"] == "sp"
    assert parsed["dbname"] == "codaf"
    assert parsed["password"] == "p@ss:w#rd/100%"
    assert resolve_pg_dsn({}) is None


async def test_bootstrap_runtime_boots_full_dual_listener_and_live_path_a_postgres(
    pg_dsn: str,
    tmp_path: Path,
) -> None:
    # Start from a clean schema
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")

    port = _free_port()
    sock_path = tmp_path / "run" / "path-a.sock"
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_BUILD_VARIANT": "dev",
            "CODAF_DEVELOPER_MODE": "true",
            "CODAF_OWNER_USER": "owner-prod-1",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            "CODAF_PORT": str(port),
            "CODAF_PATH_A_SOCKET": str(sock_path),
        }
    )

    broker = FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=20000)
    async with bootstrap_runtime(
        settings,
        dsn=pg_dsn,
        workspace_host="https://ws.cloud.databricks.com",
        cred_key="prod-secret-key-for-runtime-boot-test",
        broker_override=broker,
    ) as rt:
        server = DualListenerServer(
            settings=settings,
            broker=rt.broker,
            background={
                "codaf-worker": lambda stop: rt.parts["developer"].run_worker_loop(
                    stop, tick_interval_seconds=0.1
                )
            },
        )
        rt.attach_to(server.main_app, server.path_a_app)

        # The app's own token cache keeps the 55-minute lifetime
        cache = server.main_app.state.obo_token_cache
        cache.update("browser-token")
        assert 3290 < cache.remaining_seconds() <= 3300
        cache.clear()

        # Seed a real factory in Postgres
        async with rt.pool.connection() as seed_conn:
            await FactoryRepo(seed_conn).upsert_factory(
                factory_id="live-prod-fac",
                team_id="t1",
                launched_by="owner-prod-1",
                owner="owner-prod-1",
                name="Live Prod Factory",
                config=FactoryConfig(intent="End-to-end boot", repo="o/r"),
            )

        serve_task = asyncio.create_task(server.serve())
        try:
            await asyncio.wait_for(server.ready.wait(), timeout=5.0)

            # 1. TCP app serves live Postgres factories with zero manual test wiring
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as tcp:
                r = await tcp.get(
                    "/api/factories",
                    headers={"X-Forwarded-User": "owner-prod-1"},
                )
                assert r.status_code == 200
                assert len(r.json()["factories"]) == 1

                # Concurrent pool stress: 15 parallel requests + parallel worker ticks +
                # parallel DB transactions must NEVER collide on a shared connection!
                async def _parallel_tx(idx: int) -> None:
                    async with rt.pool.connection() as c, c.transaction():
                        await c.execute("SELECT %s::int", (idx,))

                results = await asyncio.gather(
                    *[
                        tcp.get("/api/factories", headers={"X-Forwarded-User": "owner-prod-1"})
                        for _ in range(10)
                    ],
                    *[
                        tcp.get("/api/attention", headers={"X-Forwarded-User": "owner-prod-1"})
                        for _ in range(5)
                    ],
                    *[_parallel_tx(i) for i in range(10)],
                )
                for resp in results[:15]:
                    assert resp.status_code == 200

            # 2. Path A Unix-socket CLI returns the EXACT live Postgres factory!
            path_a = await run_cli(["--socket", str(sock_path), "factories", "list"])
            assert path_a["principal"] == "loopback_cli"
            assert len(path_a["factories"]) == 1
            assert path_a["factories"][0]["factory_id"] == "live-prod-fac"
        finally:
            server.request_shutdown()
            await asyncio.wait_for(serve_task, timeout=5.0)


# --- #195 / PartyFact §11: a Marketplace listing boots from app.yaml alone ----------------------

APP_SP = "0b1c2d3e-app-sp"
WS = "1234567890123456"


def _app_yaml_env(monkeypatch, tmp_path: Path, port: int) -> None:
    """The process env of a listing: app.yaml's env plus what the Apps runtime injects."""
    import os

    import yaml

    for name in list(os.environ):
        if name.startswith(("CODAF_", "DATABRICKS_", "PG", "DATABASE_URL", "LAKEBASE_")):
            monkeypatch.delenv(name)
    app_yaml = yaml.safe_load((Path(__file__).resolve().parents[1] / "app.yaml").read_text())
    for item in app_yaml["env"]:
        assert "value" in item, f"app.yaml env {item['name']} needs a bound resource"
        monkeypatch.setenv(item["name"], str(item["value"]))
    runtime_env = {
        "DATABRICKS_APP_NAME": "codaf",
        "DATABRICKS_APP_PORT": str(port),
        "DATABRICKS_APP_URL": f"https://codaf-{WS}.aws.databricksapps.com",
        "DATABRICKS_HOST": "https://ws.cloud.databricks.com",
        "DATABRICKS_WORKSPACE_ID": WS,
        # The runtime also sets DATABRICKS_CLIENT_SECRET; left out so the Lakebase password
        # stays the test DSN's (no OAuth call).
        "DATABRICKS_CLIENT_ID": APP_SP,
        # Test isolation only: parallel tests must not share the default /tmp socket.
        "CODAF_PATH_A_SOCKET": str(tmp_path / "s" / "a.sock"),
    }
    for name, value in runtime_env.items():
        monkeypatch.setenv(name, value)


async def _fake_jwks(token: str) -> dict[str, str] | None:
    return {"sub": token.removeprefix("tok:")} if token.startswith("tok:") else None


async def _serve_until(app_coro, server_box: list, port: int):
    task = asyncio.create_task(app_coro)
    for _ in range(200):
        if server_box and server_box[0].ready.is_set():
            break
        if task.done():
            task.result()
        await asyncio.sleep(0.05)
    assert server_box and server_box[0].ready.is_set()
    return task


async def test_app_yaml_alone_boots_to_the_claim_screen(
    pg_dsn: str, tmp_path: Path, monkeypatch
) -> None:
    """No DAB variable, no CODAF_CRED_KEY: the SP makes its key and the creator can claim."""
    from tests.cred_key_support import SCOPE, FakeSecrets

    from codaf.server import serve_app

    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
        await prep.execute(
            f"DO $$ BEGIN CREATE ROLE \"{APP_SP}\"; EXCEPTION WHEN duplicate_object THEN NULL; "
            "END $$"
        )
    port = _free_port()
    _app_yaml_env(monkeypatch, tmp_path, port)
    secrets_api = FakeSecrets()

    async def creator() -> str:
        return "owner@example.com"

    box: list = []
    task = await _serve_until(
        serve_app(
            load_settings(),
            pg_dsn,
            creator_lookup=creator,
            secrets_backend=secrets_api,
            jwks_verifier=_fake_jwks,
            on_server=box.append,
        ),
        box,
        port,
    )
    try:
        assert box[0].settings.enable_terminal is False
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            page = await http.get("/")
            assert page.status_code == 403 and "/claim/claim.js" in page.text
            status = await http.get(
                "/api/install/status",
                headers={
                    "X-Forwarded-User": f"77@{WS}",
                    "X-Forwarded-Access-Token": "tok:owner@example.com",
                },
            )
            assert status.json()["state"] == "claimable", status.json()
        key_hex = secrets_api.store[SCOPE]["cred-key"].hex()
        async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as db:
            tables = await (
                await db.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='codaf'"
                )
            ).fetchall()
            for (table,) in tables:
                rows = await (
                    await db.execute(f'SELECT t::text FROM codaf."{table}" t')  # noqa: S608
                ).fetchall()
                assert not any(key_hex in r[0] for r in rows), table  # never in Lakebase
            cur = await db.execute("SELECT key_id FROM codaf.cred_key_checks")
            checked = await cur.fetchall()
            assert checked == [("pf1",)]  # its check value is recorded, so a swap would lock
    finally:
        box[0].request_shutdown()
        await asyncio.wait_for(task, 15)


async def test_no_key_boots_locked_with_the_admin_prerequisite_even_with_an_owner(
    pg_dsn: str, tmp_path: Path, monkeypatch
) -> None:
    """Without a key nothing opens, not even for a configured owner; the claim screen says why."""
    from tests.cred_key_support import FakeSecrets

    from codaf.server import serve_app

    port = _free_port()
    _app_yaml_env(monkeypatch, tmp_path, port)
    monkeypatch.setenv("CODAF_OWNER_USER", "77")
    box: list = []
    task = await _serve_until(
        serve_app(
            load_settings(),
            pg_dsn,
            secrets_backend=FakeSecrets(can_create=False),
            jwks_verifier=_fake_jwks,
            on_server=box.append,
        ),
        box,
        port,
    )
    owner = {"X-Forwarded-User": f"77@{WS}", "X-Forwarded-Access-Token": "tok:77"}
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            status = (await http.get("/api/install/status", headers=owner)).json()
            assert status["state"] == "unavailable"
            assert "codaf-cred-key" in status["reason"] and "partyfact-codaf" in status["reason"]
            assert (await http.get("/api/me", headers=owner)).status_code == 403
            assert (await http.get("/api/health")).status_code == 200
    finally:
        box[0].request_shutdown()
        await asyncio.wait_for(task, 15)


# --- #336: the CSRF secret outlives a restart ------------------------------------------------


async def test_a_page_csrf_token_still_works_after_an_app_restart(
    pg_dsn: str, tmp_path: Path, monkeypatch, caplog
) -> None:
    """A page keeps the token /api/me gave it; a redeploy must not turn its next write into a 403.

    The secret comes from the persisted credential key, so a second boot on the same secret
    store (a restart or redeploy) issues and accepts the same token. It is never logged.
    """
    import logging

    from tests.cred_key_support import FakeSecrets

    from codaf.server import serve_app

    caplog.set_level(logging.DEBUG)
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute(
            f"DO $$ BEGIN CREATE ROLE \"{APP_SP}\"; EXCEPTION WHEN duplicate_object THEN NULL; "
            "END $$"
        )
    _app_yaml_env(monkeypatch, tmp_path, _free_port())
    monkeypatch.setenv("CODAF_OWNER_USER", "77")
    monkeypatch.setenv("CODAF_JWKS_SUBJECT", "owner@example.com")
    owner = {"X-Forwarded-User": f"77@{WS}", "X-Forwarded-Access-Token": "tok:owner@example.com"}
    secret_store: dict[str, dict[str, bytes]] = {}  # the app's secret scope, kept across boots

    async def boot(call):
        port = _free_port()
        monkeypatch.setenv("DATABRICKS_APP_PORT", str(port))
        box: list = []
        task = await _serve_until(
            serve_app(
                load_settings(),
                pg_dsn,
                secrets_backend=FakeSecrets(secret_store),
                jwks_verifier=_fake_jwks,
                on_server=box.append,
            ),
            box,
            port,
        )
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
                return box[0].settings.csrf_secret, await call(http)
        finally:
            box[0].request_shutdown()
            await asyncio.wait_for(task, 15)

    async def read_token(http: httpx.AsyncClient) -> str:
        return (await http.get("/api/me", headers=owner)).json()["csrf_token"]

    async def write(http: httpx.AsyncClient) -> httpx.Response:
        return await http.put(
            "/api/agent/builtin-skills",
            json={"enabled": True},
            headers={
                **owner,
                "Origin": f"https://codaf-{WS}.aws.databricksapps.com",
                "X-CoDAF-CSRF": token,
            },
        )

    first_secret, token = await boot(read_token)
    second_secret, response = await boot(write)  # the restart: a new process, same secret scope

    assert response.status_code == 200, response.text
    assert second_secret == first_secret
    assert first_secret not in caplog.text


async def test_codaf_csrf_secret_still_pins_the_csrf_secret(pg_dsn: str, tmp_path: Path) -> None:
    """The env override wins over the secret derived from the credential key (#336)."""
    settings = load_settings(
        {
            "CODAF_OWNER_USER": "owner-prod-1",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "s" / "a.sock"),
            "CODAF_CSRF_SECRET": "pinned-csrf-secret-for-the-336-test",
        }
    )
    async with bootstrap_runtime(
        settings,
        dsn=pg_dsn,
        workspace_host="https://ws.cloud.databricks.com",
        cred_key="prod-secret-key-for-runtime-boot-test",
        broker_override=FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=20000),
    ) as rt:
        assert rt.settings.csrf_secret == "pinned-csrf-secret-for-the-336-test"
