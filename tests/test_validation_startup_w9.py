"""The runner inside the app (#377): an upload over HTTP is checked and read by itself."""

from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.runtime import bootstrap_runtime
from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.validation import handlers, record
from codaf.validation.startup import ValidationRuntime
from test_validation_file_checks_w7 import mp4, png
from test_validation_file_routes_w7 import (  # noqa: F401 - files_api and pool are fixtures
    OUTBOX,
    OWNER,
    PRIVATE,
    TOKEN,
    FilesApi,
    Owner,
    _app,
    files_api,
    pool,
)


@pytest.fixture
def runtime(
    pool: Any, pg_dsn: str, files_api: FilesApi, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> ValidationRuntime:
    async def points(*_: Any, **given: Any) -> Any:
        assert given["host"] == "https://workspace.example.com" and given["token"] == TOKEN
        return [{"start_s": 1, "what": "Writes a table", "evidence": "orders"}], {}

    monkeypatch.setattr(handlers.demo, "read_points", points)
    bearer = OboTokenCache()
    made = ValidationRuntime(SimpleNamespace(
        # As the Apps runtime names the workspace: without a scheme
        context=SimpleNamespace(pool=pool, workspace_host="workspace.example.com"),
        lease_dsn=pg_dsn, bearer=bearer))
    made.build()
    return made


async def _until(check: Any) -> Any:
    async with asyncio.timeout(20):
        while not (found := await check()):
            await asyncio.sleep(0.02)
    return found


async def test_an_upload_is_checked_and_read_and_check_starts_the_rest(
    runtime: ValidationRuntime, pool: Any, files_api: FilesApi,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _app(pool)
    runtime._core.bearer.update(TOKEN)
    runtime.attach(app, None)
    stop = asyncio.Event()
    running = asyncio.create_task(runtime.run(stop))
    owner = Owner(app, pool, files_api)
    await record.put_settings(pool, private_volume=PRIVATE, outbox_volume=OUTBOX,
                              warehouse_id=None, updated_by=OWNER)
    owner.vid = await record.create_validation(
        pool, partner_name="Acme", product_name="Sync", launched_by=OWNER)
    await owner.ok("PUT", "/expectations", {"text": "It syncs data"})
    # Together, as a partner drops both files at once
    sent = await asyncio.gather(*(
        owner.call("POST", f"/files?kind={kind}&name={name}", content=content)
        for kind, name, content in (("demo", "d.mp4", mp4()), ("diagram", "a.png", png()))))
    assert [r.status_code for r in sent] == [201, 201]

    async def read() -> Any:
        view = await owner.ok("GET", "")
        done = {f["state"] for f in view["files"]} == {"checked"}
        # The points are stored a moment before their row is done
        busy = any(w["state"] in ("ready", "running") for w in view["work"])
        return view if view["points"] and done and not busy else None

    view = await _until(read)
    assert view["next_step"]["code"] == "confirm_points"

    seen: list[str] = []

    async def match(*_: Any, **__: Any) -> Any:
        seen.append("match")
        return "supports", {"moments": []}

    async def diagram(*_: Any, **__: Any) -> Any:
        return "supports", {"labels": ["Acme"], "page": None}

    monkeypatch.setattr(handlers.demo, "match", match)
    monkeypatch.setattr(handlers.diagram, "read_diagram", diagram)
    point = view["points"][0]["point_id"]
    await owner.ok("PUT", f"/points/{point}", {"state": "confirmed"})
    await owner.ok("PUT", "/track", {"track": "connected_isv"})

    async def proven() -> Any:
        view = await owner.ok("GET", "")
        busy = any(w["state"] in ("ready", "running") for w in view["work"])
        return view if view["score"] and not busy else None

    view = await _until(proven)
    assert seen and view["items_verified"] > 0
    stop.set()
    await asyncio.wait_for(running, 8)  # what the app gives it
    await runtime.stop()  # called again when the app closes
    await owner.client.aclose()


@pytest.mark.parametrize("how", ["told to stop", "cancelled"])
async def test_the_runner_ends_with_run_itself(runtime: ValidationRuntime, how: str) -> None:
    stop = asyncio.Event()
    running = asyncio.create_task(runtime.run(stop))
    assert runtime.runner is not None
    while runtime.runner._main is None:
        await asyncio.sleep(0)
    if how == "cancelled":
        running.cancel()
    stop.set()
    await asyncio.wait({running}, timeout=8)
    assert running.done() and runtime.runner._main.done()  # without the later ``stop()``


async def test_a_runner_that_died_is_reported_and_works_after_a_restart(
    runtime: ValidationRuntime, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runner, stop, passes = runtime.runner, asyncio.Event(), []
    assert runner is not None

    async def settle() -> None:
        runner._wake.clear()  # as the real one does first
        passes.append(1)
        if len(passes) == 1:
            raise KeyError("a bug")

    monkeypatch.setattr(runner, "_settle", settle)
    with pytest.raises(RuntimeError, match="ended by itself"):
        await asyncio.wait_for(runtime.run(stop), 5)
    assert "the runner ended (KeyError)" in caplog.text and "a bug" not in caplog.text
    # The server runs it again
    running = asyncio.create_task(runtime.run(stop))

    async def more(than: int) -> bool:
        return len(passes) > than

    await _until(lambda: more(1))
    before = len(passes)
    runtime._core.bearer.update(TOKEN)  # it still hears a sign-in, and once
    await _until(lambda: more(before))
    await asyncio.sleep(0.05)
    assert len(passes) == before + 1 and len(runtime._core.bearer._listeners) == 1
    stop.set()
    await asyncio.wait_for(running, 8)


async def test_a_boot_that_failed_can_still_stop_it(runtime: ValidationRuntime) -> None:
    await runtime.stop()
    await ValidationRuntime(SimpleNamespace()).stop()


async def test_a_sign_in_wakes_work_that_waited_for_it(
    runtime: ValidationRuntime, pool: Any, files_api: FilesApi,  # noqa: F811
    db_conn: psycopg.AsyncConnection,
) -> None:
    app = _app(pool)
    app.state.obo_token_cache = runtime._core.bearer  # what the request boundary fills
    runtime.attach(app, None)
    stop = asyncio.Event()
    running = asyncio.create_task(runtime.run(stop))
    owner = Owner(app, pool, files_api)
    await record.put_settings(pool, private_volume=PRIVATE, outbox_volume=OUTBOX,
                              warehouse_id=None, updated_by=OWNER)
    owner.vid = await record.create_validation(
        pool, partner_name="Acme", product_name="Sync", launched_by=OWNER)
    path = f"{PRIVATE}/validations/{owner.vid}/f1"
    files_api.files[path] = png()
    await record.receive_file(
        pool, owner.vid, file_id="f1", kind="diagram", name="a.png", media_type=None,
        size_bytes=len(png()), sha256=hashlib.sha256(png()).hexdigest(), volume_path=path,
        owner=OWNER)
    assert runtime.runner is not None
    runtime.runner.kick("test")

    async def state(want: str) -> bool:
        cur = await db_conn.execute(
            "SELECT 1 FROM codaf.validation_work WHERE COALESCE(waiting_for, state) = %s", (want,))
        return await cur.fetchone() is not None

    await _until(lambda: state("owner"))
    assert (await owner.call("GET", "")).status_code == 200  # the owner opens the app
    await _until(lambda: state("done"))
    stop.set()
    await running
    await owner.client.aclose()


@pytest.mark.parametrize("developer", ["false", "true"])
async def test_the_app_starts_and_stops_the_runner_in_both_builds(
    pg_dsn: str, developer: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="codaf.validation.runner")
    settings = load_settings({
        "CODAF_DEV_MODE": "true", "CODAF_BUILD_VARIANT": "dev", "CODAF_DEVELOPER_MODE": developer})
    async with bootstrap_runtime(
        settings, dsn=pg_dsn, workspace_host="https://workspace.example.com",
        broker_override=FakeCredentialBroker(),
    ) as rt:
        app = create_main_app(settings=settings, broker=rt.broker)
        rt.attach_to(app, None)
        stop = asyncio.Event()
        running = asyncio.create_task(rt.background["codaf-validation-runner"](stop))

        async def passed() -> bool:
            async with rt.pool.connection() as conn:
                row = await (
                    await conn.execute("SELECT epoch FROM codaf.validation_leader")).fetchone()
            return row is not None and row[0] == 1

        await _until(passed)  # the pass at boot
        assert app.state.validation_runner._bearer is app.state.obo_token_cache
        stop.set()
        await asyncio.wait_for(running, 8)
    assert "failed" not in caplog.text
