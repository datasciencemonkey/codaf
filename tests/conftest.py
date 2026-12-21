"""Shared pytest fixtures including session-scoped real embedded Postgres (pgserver==0.1.4)."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import tempfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pgserver
import psycopg
import pytest
import pytest_asyncio

REPO = Path(__file__).resolve().parent.parent
REQUIRE_CHROME = os.environ.get("CODAF_REQUIRE_CHROME") == "1"


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Give the run a short tmp root so AF_UNIX socket paths under ``tmp_path`` stay < 108 bytes.

    The default root is ``/tmp/pytest-of-<user>/pytest-<N>``, and pytest-xdist adds
    ``popen-gw<N>/`` on top; with a long user name, sockets under ``tmp_path`` overflow
    ``sun_path``. xdist derives each worker's basetemp from this controller's, so setting it
    once here covers every worker. An explicit ``--basetemp`` wins.
    """
    if config.option.basetemp or hasattr(config, "workerinput"):
        return
    # /tmp, not $TMPDIR: macOS's /var/folders/.../T/ is long enough to overflow again
    root = tempfile.mkdtemp(prefix="cpt-", dir="/tmp" if os.path.isdir("/tmp") else None)
    config.option.basetemp = root
    config.add_cleanup(lambda: shutil.rmtree(root, ignore_errors=True))


def _is_chrome_module(path: Path) -> bool:
    return path.name.startswith("test_e2e_")


def _is_terminal_module(path: Path) -> bool:
    return path.name.startswith(("test_terminal", "test_e2e_terminal_"))


def pytest_itemcollected(item: pytest.Item) -> None:
    """Safety net for a file that forgot its ``pytestmark``.

    A ``test_e2e_*.py`` file is still a chrome CUJ, and a ``test_terminal*.py`` or
    ``test_e2e_terminal_*.py`` file is still a terminal test.
    """
    if _is_chrome_module(item.path) and item.get_closest_marker("chrome") is None:
        item.add_marker(pytest.mark.chrome)
    if _is_terminal_module(item.path) and item.get_closest_marker("terminal") is None:
        item.add_marker(pytest.mark.terminal)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Terminal tests run only when the ``-m`` expression names ``terminal``.

    So ``-m chrome`` leaves out the terminal Chrome CUJs, which the ``-m terminal`` run (the
    CI ``terminal`` job) owns: a test that is both runs once, not in two jobs.
    """
    if re.search(r"\bterminal\b", config.option.markexpr or ""):
        return
    dropped = [i for i in items if i.get_closest_marker("terminal") is not None]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = [i for i in items if i.get_closest_marker("terminal") is None]


@pytest.hookimpl(hookwrapper=True)
def pytest_collectreport(report: pytest.CollectReport) -> Iterator[None]:
    """Under ``CODAF_REQUIRE_CHROME=1`` a module-level skip of a chrome CUJ file is a failure.

    A wrapper, so the report is rewritten before any plugin (session counters, xdist) sees it.
    """
    if REQUIRE_CHROME and report.skipped and _is_chrome_module(Path(report.nodeid.split("::")[0])):
        report.outcome = "failed"
        report.longrepr = f"chrome CUJ module skipped (CODAF_REQUIRE_CHROME=1): {report.longrepr}"
    yield


def _chrome_missing() -> list[str]:
    """What a real-Chrome CUJ needs that this environment lacks ([] = ready)."""
    chrome = shutil.which("google-chrome") or "/usr/bin/google-chrome"
    missing = []
    if not Path(chrome).exists():
        missing.append(f"google-chrome ({chrome})")
    if importlib.util.find_spec("playwright") is None:
        missing.append("the playwright Python package")
    if not (REPO / "frontend" / "dist" / "index.html").exists():
        missing.append("a built frontend/dist (cd frontend && npm ci && npm run build)")
    return missing


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """``@pytest.mark.chrome`` tests skip without their prerequisites, or fail if required."""
    if item.get_closest_marker("chrome") is None:
        return
    missing = _chrome_missing()
    if not missing:
        return
    reason = "real-Chrome CUJ prerequisites missing: " + "; ".join(missing)
    if REQUIRE_CHROME:
        pytest.fail(f"{reason} (CODAF_REQUIRE_CHROME=1)", pytrace=False)
    pytest.skip(reason)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Iterator[None]:
    """Under ``CODAF_REQUIRE_CHROME=1`` a skipped chrome test is a failure, whatever skipped it."""
    outcome = yield
    report = outcome.get_result()
    if (
        REQUIRE_CHROME
        and report.skipped
        and not hasattr(report, "wasxfail")
        and item.get_closest_marker("chrome") is not None
    ):
        report.outcome = "failed"
        report.longrepr = f"chrome test skipped under CODAF_REQUIRE_CHROME=1: {report.longrepr}"


@pytest.fixture(scope="session")
def pg_dsn() -> Iterator[str]:
    """Start one real embedded PostgreSQL 16.2 server per test session via pgserver."""
    # Keep socket path short (< 107 bytes on Linux) by creating pgdata under /tmp
    data_dir = Path(tempfile.mkdtemp(prefix="codaf_pg_"))
    server = pgserver.get_server(str(data_dir), cleanup_mode="stop")
    try:
        uri = server.get_uri()
        yield uri
    finally:
        server.cleanup()
        shutil.rmtree(data_dir, ignore_errors=True)


@pytest.fixture(autouse=True)
def _new_install_for_pg_dsn_tests(request: pytest.FixtureRequest) -> None:
    """A test on ``pg_dsn`` without ``db_conn`` starts from no ``codaf`` schema (#240).

    The server is shared by every test on an xdist worker, so such a test used to inherit
    whatever ran before it there: ``codaf.cred_key_checks`` rows that lock a runtime boot with
    another ``v1:`` key (``CredKeyUnavailableError``, #195), and tables that hid a missing
    migration. ``db_conn`` already gives a fresh, migrated schema. Only ``codaf`` is reset (not
    ``agentbricks`` or roles), and a module- or class-scoped fixture on ``pg_dsn`` would lose its
    schema before every test: use ``db_conn`` instead.
    """
    if "pg_dsn" not in request.fixturenames or "db_conn" in request.fixturenames:
        return
    with psycopg.connect(request.getfixturevalue("pg_dsn"), autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")


@pytest_asyncio.fixture
async def db_conn(pg_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    """Yield an async psycopg connection with a fresh, migrated codaf schema per test."""
    from codaf.db.migrations import run_migrations

    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
        await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
        await run_migrations(conn)
        yield conn
