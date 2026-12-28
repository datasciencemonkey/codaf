"""#448: a second install on a used database, and an upgrade that cannot start."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from tests.cred_key_support import FakeSecrets
from tests.test_runtime_boot import WS, _app_yaml_env, _fake_jwks, _free_port, _serve_until

import codaf.db.migrations as migrations
from codaf.auth import setup_help
from codaf.config import load_settings
from codaf.db.migrations import MIGRATION_ADVISORY_LOCK_KEY, SchemaOfAnotherInstallError
from codaf.server import DualListenerServer, serve_app

OWNER = {"X-Forwarded-User": f"77@{WS}", "X-Forwarded-Access-Token": "tok:owner@example.com"}


@dataclass
class Database:
    """A new database, and two roles that may connect and create in it (Can connect and create)."""

    admin: str
    name: str
    roles: tuple[str, str]
    secrets: dict[str, FakeSecrets] = field(default_factory=dict)

    def dsn(self, role: str | None = None) -> str:
        return make_conninfo(self.admin, dbname=self.name, **({"user": role} if role else {}))

    def contents(self) -> dict[str, Any]:
        """Every row, owner and permission in the database, read as its superuser."""
        with psycopg.connect(self.dsn(), autocommit=True) as conn:
            own = "nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema'"
            found: dict[str, Any] = {
                "schemas": conn.execute(
                    "SELECT nspname, nspowner::regrole::text, nspacl::text "  # noqa: S608
                    f"FROM pg_namespace WHERE {own} ORDER BY 1"
                ).fetchall(),
                "relations": conn.execute(
                    "SELECT nspname, relname, relowner::regrole::text, relacl::text "  # noqa: S608
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = relnamespace "
                    f"WHERE {own} ORDER BY 1, 2"
                ).fetchall(),
                "members": conn.execute("SELECT * FROM pg_auth_members ORDER BY 1").fetchall(),
            }
            for schema, table in conn.execute(
                "SELECT schemaname, tablename FROM pg_tables WHERE schemaname NOT IN "
                "('pg_catalog', 'information_schema') ORDER BY 1, 2"
            ).fetchall():
                found[f"{schema}.{table}"] = conn.execute(
                    f'SELECT t::text FROM "{schema}"."{table}" t ORDER BY 1'  # noqa: S608
                ).fetchall()
            return found


@pytest.fixture
def database(pg_dsn: str) -> Iterator[Database]:
    tag = uuid.uuid4().hex[:8]
    db = Database(pg_dsn, f"installs_{tag}", (f"first-{tag}", f"second-{tag}"))
    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{db.name}"')
        for role in db.roles:
            conn.execute(f'CREATE ROLE "{role}" LOGIN NOSUPERUSER')
            conn.execute(f'GRANT CONNECT, CREATE ON DATABASE "{db.name}" TO "{role}"')
    try:
        yield db
    finally:
        with psycopg.connect(pg_dsn, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE "{db.name}" WITH (FORCE)')
            for role in db.roles:
                conn.execute(f'DROP ROLE "{role}"')


async def _creator() -> str:
    return "owner@example.com"


def _boot(
    db: Database, role: str, box: list[DualListenerServer], monkeypatch: Any, tmp_path: Path
) -> tuple[Any, int]:
    """The app from app.yaml alone, with ``role`` as its service principal."""
    port = _free_port()
    _app_yaml_env(monkeypatch, tmp_path, port)
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", role)
    app = serve_app(
        load_settings(),
        db.dsn(role),
        creator_lookup=_creator,
        secrets_backend=db.secrets.setdefault(role, FakeSecrets()),
        jwks_verifier=_fake_jwks,
        on_server=box.append,
    )
    return app, port


@contextlib.asynccontextmanager
async def _running(
    db: Database, role: str, monkeypatch: Any, tmp_path: Path
) -> AsyncIterator[httpx.AsyncClient]:
    box: list[DualListenerServer] = []
    app, port = _boot(db, role, box, monkeypatch, tmp_path)
    task = await _serve_until(app, box, port)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            yield http
    finally:
        box[0].request_shutdown()
        await asyncio.wait_for(task, 15)


async def _claim(http: httpx.AsyncClient) -> None:
    status = (await http.get("/api/install/status", headers=OWNER)).json()
    done = await http.post(
        "/api/install/claim",
        headers={
            **OWNER,
            "Origin": f"https://codaf-{WS}.aws.databricksapps.com",
            "X-CoDAF-CSRF": status["csrf_token"],
        },
    )
    assert done.status_code == 200, done.text


async def _answer(port: int) -> int | None:
    """The status of the platform's health check, or None when nothing listens."""
    async with httpx.AsyncClient() as http:
        try:
            return (await http.get(f"http://127.0.0.1:{port}/api/health")).status_code
        except httpx.TransportError:
            return None


async def test_a_second_install_on_a_used_database_starts_locked_and_changes_nothing(
    database: Database, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    first, second = database.roles
    async with _running(database, first, monkeypatch, tmp_path) as http:
        await _claim(http)
    before = database.contents()
    assert before["codaf.install_owner"]
    # A reinstall under the old name also finds the old app's key, which it may not read. The
    # database comes first: no key opens another install's record
    secrets = database.secrets[second] = FakeSecrets(read_error=PermissionError("403"))

    async with _running(database, second, monkeypatch, tmp_path) as http:
        status = (await http.get("/api/install/status", headers=OWNER)).json()
        assert status["state"] == "unavailable"
        assert status["help"] == setup_help.DATABASE_OF_ANOTHER_INSTALL.view(developer_mode=False)
        assert first not in str(status) and second not in str(status)
        page = await http.get("/")
        assert page.status_code == 403 and "/claim/claim.js" in page.text
        # Closed to the very person who owns the first install
        assert (await http.get("/api/me", headers=OWNER)).status_code == 403
        assert (await http.get("/api/health")).status_code == 200
    assert database.contents() == before
    assert secrets.store == {}  # and no key was made for an install that cannot run

    async with _running(database, first, monkeypatch, tmp_path) as http:
        assert (await http.get("/api/me", headers=OWNER)).status_code == 200


async def test_the_second_install_stays_locked_even_with_access_to_the_schema(
    database: Database,
) -> None:
    """Grants do not make it this install's own: two apps would share one record."""
    first, second = database.roles
    async with await psycopg.AsyncConnection.connect(database.dsn(first), autocommit=True) as conn:
        await migrations.run_migrations(conn)
        await conn.execute(f'GRANT ALL ON SCHEMA codaf TO "{second}"')
        await conn.execute(f'GRANT ALL ON ALL TABLES IN SCHEMA codaf TO "{second}"')
    async with await psycopg.AsyncConnection.connect(
        database.dsn(second), autocommit=True
    ) as conn:
        with pytest.raises(SchemaOfAnotherInstallError):
            await migrations.run_migrations(conn, app_sp_role=second)
        # The lock is given back, so the first install can still start
        async with await psycopg.AsyncConnection.connect(
            database.dsn(first), autocommit=True
        ) as own:
            await own.execute("SET lock_timeout = '2s'")
            await migrations.run_migrations(own)


def _as_admin(db: Database, *statements: str) -> None:
    with psycopg.connect(db.dsn(), autocommit=True) as conn:
        for statement in statements:
            conn.execute(statement)


async def _refused(db: Database, role: str) -> bool:
    """Whether the migrations stop because the schema belongs to another install."""
    async with await psycopg.AsyncConnection.connect(db.dsn(role), autocommit=True) as conn:
        try:
            await migrations.run_migrations(conn, app_sp_role=role)
        except SchemaOfAnotherInstallError:
            return True
    return False


async def test_a_schema_an_admin_made_for_the_app_is_not_another_install(
    database: Database, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    role = database.roles[0]
    _as_admin(
        database, "CREATE SCHEMA codaf", f'GRANT USAGE, CREATE ON SCHEMA codaf TO "{role}"'
    )
    async with _running(database, role, monkeypatch, tmp_path) as http:
        await _claim(http)
    async with _running(database, role, monkeypatch, tmp_path) as http:
        assert (await http.get("/api/me", headers=OWNER)).status_code == 200
    upgrade = (4481, "more", ("ALTER TABLE codaf.runs ADD COLUMN more_448 INT",))
    monkeypatch.setattr(
        migrations, "VERSIONED_MIGRATIONS", (*migrations.VERSIONED_MIGRATIONS, upgrade)
    )
    async with _running(database, role, monkeypatch, tmp_path) as http:
        assert (await http.get("/api/me", headers=OWNER)).status_code == 200


@pytest.mark.parametrize(
    ("grant", "refused"), [("USAGE, CREATE", False), ("USAGE", True), ("CREATE", True)]
)
async def test_an_empty_schema_of_someone_else_is_used_only_if_the_app_may_create_in_it(
    database: Database, grant: str, refused: bool
) -> None:
    role = database.roles[0]
    _as_admin(database, "CREATE SCHEMA codaf", f'GRANT {grant} ON SCHEMA codaf TO "{role}"')
    assert await _refused(database, role) is refused


@pytest.mark.parametrize(
    "made",
    [
        "CREATE TABLE codaf.x (id INT)",
        "CREATE SEQUENCE codaf.x",
        "CREATE VIEW codaf.x AS SELECT 1 AS one",
        "CREATE FUNCTION codaf.x() RETURNS INT LANGUAGE sql AS 'SELECT 1'",
        "CREATE TYPE codaf.x AS ENUM ('a')",
    ],
)
async def test_one_thing_of_someone_else_among_ours_locks(database: Database, made: str) -> None:
    role = database.roles[0]
    assert not await _refused(database, role)
    _as_admin(database, made)
    assert await _refused(database, role)


@pytest.mark.parametrize("inherit", [True, False])
async def test_a_member_of_the_owning_role_counts_as_the_owner_only_if_it_inherits(
    database: Database, inherit: bool
) -> None:
    first, second = database.roles
    assert not await _refused(database, first)
    _as_admin(database, f'GRANT "{first}" TO "{second}" WITH INHERIT {inherit}')
    assert await _refused(database, second) is not inherit


async def test_the_way_back_for_the_real_owner_of_an_old_record(
    database: Database, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """As docs/INSTALL.md says: every object changes owner, and the app can read the old key."""
    first, second = database.roles
    async with _running(database, first, monkeypatch, tmp_path) as http:
        await _claim(http)
    database.secrets[second] = database.secrets[first]

    # Half done: the schema is ours, the tables are not
    _as_admin(database, f'ALTER SCHEMA codaf OWNER TO "{second}"')
    async with _running(database, second, monkeypatch, tmp_path) as http:
        status = (await http.get("/api/install/status", headers=OWNER)).json()
        assert status["help"] == setup_help.DATABASE_OF_ANOTHER_INSTALL.view(developer_mode=False)
        assert "REASSIGN OWNED BY" in status["reason"]

    _as_admin(database, f'REASSIGN OWNED BY "{first}" TO "{second}"')
    async with _running(database, second, monkeypatch, tmp_path) as http:
        assert (await http.get("/api/me", headers=OWNER)).status_code == 200


async def test_a_database_that_lets_the_app_create_nothing_is_not_another_install(
    database: Database, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: Any
) -> None:
    second = database.roles[1]
    with psycopg.connect(database.admin, autocommit=True) as conn:
        conn.execute(f'REVOKE CREATE ON DATABASE "{database.name}" FROM "{second}"')
    box: list[DualListenerServer] = []
    app, port = _boot(database, second, box, monkeypatch, tmp_path)
    with (
        caplog.at_level(logging.ERROR, logger="codaf.server"),
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        await app
    assert box == [] and await _answer(port) is None
    assert setup_help.DATABASE_UNREACHABLE_LOG in caplog.text


async def test_an_upgrade_with_a_failing_migration_never_answers_the_health_check(
    database: Database, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """So Databricks keeps the old version, which still works on the same database."""
    first = database.roles[0]
    async with _running(database, first, monkeypatch, tmp_path) as old:
        await _claim(old)
        bad = (*migrations.VERSIONED_MIGRATIONS, (4481, "bad", ("SELECT 1 / 0",)))
        monkeypatch.setattr(migrations, "VERSIONED_MIGRATIONS", bad)
        box: list[DualListenerServer] = []
        app, port = _boot(database, first, box, monkeypatch, tmp_path / "new")
        with pytest.raises(psycopg.errors.DivisionByZero):
            await app
        assert box == [] and await _answer(port) is None
        assert (await old.get("/api/health")).status_code == 200
        assert (await old.get("/api/me", headers=OWNER)).status_code == 200


async def test_the_health_check_gets_no_answer_until_the_migrations_are_done(
    database: Database, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    box: list[DualListenerServer] = []
    app, port = _boot(database, database.roles[0], box, monkeypatch, tmp_path)
    async with await psycopg.AsyncConnection.connect(database.dsn(), autocommit=True) as holder:
        await holder.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_ADVISORY_LOCK_KEY,))
        task = asyncio.create_task(app)
        async with asyncio.timeout(20):
            while True:  # until the boot waits for its turn to migrate
                cur = await holder.execute(
                    "SELECT count(*) FROM pg_locks l JOIN pg_database d ON d.oid = l.database "
                    "WHERE locktype = 'advisory' AND NOT granted AND datname = current_database()"
                )
                if (await cur.fetchone() or (0,))[0]:
                    break
                assert not task.done()
                await asyncio.sleep(0.02)
        assert await _answer(port) is None
        await holder.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_ADVISORY_LOCK_KEY,))
    try:
        async with asyncio.timeout(20):
            while not (box and box[0].ready.is_set()):
                assert not task.done()
                await asyncio.sleep(0.02)
        assert await _answer(port) == 200
    finally:
        if box:
            box[0].request_shutdown()
        await asyncio.wait_for(task, 15)


def test_the_words_name_the_cause_and_the_way_out() -> None:
    words = setup_help.DATABASE_OF_ANOTHER_INSTALL
    assert "belongs to another PartyFact install" in words.problem
    assert "new, empty" in " ".join(words.steps)
    assert "another PartyFact install" not in setup_help.DATABASE_UNREACHABLE_LOG
    guide = (Path(__file__).resolve().parents[1] / "docs" / "INSTALL.md").read_text()
    assert re.search(r"new,\s+empty\s+database\s+for\s+each\s+install", guide, re.I)


def test_a_stuck_partner_learns_who_the_contact_usually_is() -> None:
    assert "your Databricks partner contact, often your partner engineer." in " ".join(
        setup_help.UNKNOWN.steps
    )
