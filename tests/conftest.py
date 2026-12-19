"""Shared pytest fixtures including session-scoped real embedded Postgres (pgserver==0.1.4)."""

from __future__ import annotations

import importlib.util
import os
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
    root = tempfile.mkdtemp(prefix="cpt-")
    config.option.basetemp = root
    config.add_cleanup(lambda: shutil.rmtree(root, ignore_errors=True))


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


@pytest_asyncio.fixture
async def db_conn(pg_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    """Yield an async psycopg connection with a fresh, migrated codaf schema per test."""
    from codaf.db.migrations import run_migrations

    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
        await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
        await run_migrations(conn)
        yield conn
