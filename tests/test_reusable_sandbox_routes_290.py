"""TDD (#290): the owner's Sandbox setting and reusable Sandboxes, through the real app.

The picker lists only Sandboxes PartyFact recorded as created for the owner; anything else is a
404 and is never touched. Stop and delete wait until no run is using one; delete is the only
path that ever removes one, and a run's archive and delete leave it alone.
"""

from __future__ import annotations

from typing import Any

import httpx
import psycopg
from tests.fake_sandbox import InMemorySandboxClient

from codaf.auth.middleware import issue_csrf_token
from codaf.execution import reusable
from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.sandbox import SandboxSpec
from test_floorplan_views_198 import BASE_URL, OWNER, _app, _factory, _json, _post, _run
from test_run_archive_266 import _delete

BOX = "pf-box-0a1b2c3d4e"
HARDENING = reusable.Hardening("att-box1", "box-0a1b2c3d4e", "/Workspace/Users/u/.partyfact/"
                               "runs/box-0a1b2c3d4e", "abcdef0123456789", "f" * 64)


class _Hardens:
    async def harden(self, *_a: Any, **_k: Any) -> reusable.Hardening:
        return HARDENING


async def _put(app: Any, path: str, body: Any) -> httpx.Response:
    headers = {"X-Forwarded-User": OWNER, "Origin": BASE_URL,
               "X-CoDAF-CSRF": issue_csrf_token(app.state.settings.csrf_secret, OWNER)}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)), base_url=BASE_URL
    ) as client:
        return await client.put(path, headers=headers, json=body)


async def _rig(db: psycopg.AsyncConnection) -> tuple[Any, InMemorySandboxClient]:
    app = _app(db)
    client = InMemorySandboxClient()
    app.state.sandbox_client = client
    app.state.prepare_worker = _Hardens()
    return app, client


async def _ready_box(db: psycopg.AsyncConnection, client: InMemorySandboxClient,
                     owner: str = OWNER, name: str = BOX) -> None:
    await client.create(SandboxSpec(name=name, idle_timeout_seconds=600,
                                    persistence_enabled=True, sandbox_id=name))
    await db.execute(
        """
        INSERT INTO codaf.reusable_sandboxes
          (sandbox_id, owner_user, team_id, launched_by, status, hardening)
        VALUES (%s, %s, 't1', %s, 'ready', %s::jsonb)
        """,
        (name, owner, owner, HARDENING.to_json()),
    )


async def test_the_owner_creates_picks_and_stops_using_a_reusable_sandbox(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app, _client = await _rig(db_conn)
    view = (await _json(app, "/api/agent"))["sandboxes"]
    assert (view["mode"], view["sandbox_name"], view["sandboxes"], view["can_create"]) == (
        "new_each_run", None, [], True
    )

    first = await _post(app, "/api/sandboxes")
    assert first.status_code == 200, first.text
    [box] = first.json()["sandboxes"]
    assert box["name"].startswith("pf-box-") and box["status"] == "creating"
    assert (box["can_select"], box["can_delete"], box["selected"]) == (True, False, False)
    again = await _post(app, "/api/sandboxes")  # still being created: the same one
    assert [b["name"] for b in again.json()["sandboxes"]] == [box["name"]]

    for _ in range(2):  # idempotent
        resp = await _put(app, "/api/sandboxes/setting", {"mode": "reuse",
                                                          "sandbox_name": box["name"]})
        assert resp.status_code == 200, resp.text
        assert (resp.json()["mode"], resp.json()["sandbox_name"]) == ("reuse", box["name"])
        assert resp.json()["sandboxes"][0]["selected"] is True

    # Never anything PartyFact did not record as created for this owner
    await _ready_box(db_conn, _client, owner="someone-else", name="pf-box-ffffffffff")
    for name in ("pf-box-ffffffffff", "omni-box", "pf-box-0000000000"):
        resp = await _put(app, "/api/sandboxes/setting", {"mode": "reuse", "sandbox_name": name})
        assert resp.status_code == 404, name
    assert (await _put(app, "/api/sandboxes/setting", {"mode": "reuse"})).status_code == 404

    resp = await _put(app, "/api/sandboxes/setting", {"mode": "new_each_run"})  # stop using it
    assert (resp.json()["mode"], resp.json()["sandbox_name"]) == ("new_each_run", None)


async def test_stop_and_delete_wait_for_the_run_and_touch_only_the_owners_own(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app, client = await _rig(db_conn)
    await _ready_box(db_conn, client)
    await reusable.set_setting(db_conn, owner=OWNER, team_id="t1", mode="reuse", sandbox_id=BOX)
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="running")
    await db_conn.execute("UPDATE codaf.runs SET sandbox_id = %s WHERE run_id = 'run-a'", (BOX,))

    [box] = (await _json(app, "/api/agent"))["sandboxes"]["sandboxes"]
    assert (box["in_use_by_run_id"], box["state"], box["can_stop"], box["can_delete"]) == (
        "run-a", "running", False, False
    )
    for resp in (await _post(app, f"/api/sandboxes/{BOX}/stop"), await _delete(app,
                 f"/api/sandboxes/{BOX}")):
        assert resp.status_code == 409 and "run-a" in resp.json()["detail"]

    await db_conn.execute("UPDATE codaf.runs SET state = 'done' WHERE run_id = 'run-a'")
    stopped = await _post(app, f"/api/sandboxes/{BOX}/stop")
    assert stopped.status_code == 200, stopped.text
    [box] = stopped.json()["sandboxes"]
    # Its files kept; still the one in use: the next run starts it and hardens it again
    assert (box["state"], box["status"], box["selected"]) == ("stopped", "ready", True)
    assert stopped.json()["mode"] == "reuse"
    assert client.stops == [BOX]
    assert [c.argv[-2:] for c in client.exec_calls] == [("pf-reset", "end")]

    # Only an id PartyFact recorded as the owner's: an unrecorded pf-box is not touched
    await client.create(SandboxSpec(name="pf-box-1111111111", idle_timeout_seconds=60,
                                    persistence_enabled=True, sandbox_id="pf-box-1111111111"))
    for name in ("omni-box", "pf-box-1111111111"):
        assert (await _delete(app, f"/api/sandboxes/{name}")).status_code == 404
    assert await client.get("pf-box-1111111111") is not None

    for _ in range(2):  # idempotent
        resp = await _delete(app, f"/api/sandboxes/{BOX}")
        assert resp.status_code == 200, resp.text
        assert (resp.json()["mode"], resp.json()["sandboxes"]) == ("new_each_run", [])
    assert client.deleted_reusable == [BOX] and await client.get(BOX) is None
    cur = await db_conn.execute(
        "SELECT status, deleted_by FROM codaf.reusable_sandboxes WHERE sandbox_id = %s", (BOX,)
    )
    assert await cur.fetchone() == ("deleted", OWNER)  # kept as the audit record


async def test_the_floor_says_which_sandbox_a_queued_run_waits_for_and_keeps_the_link(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app, client = await _rig(db_conn)
    await _ready_box(db_conn, client)
    await reusable.set_setting(db_conn, owner=OWNER, team_id="t1", mode="reuse", sandbox_id=BOX)
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="running", minutes_ago=5)
    await _run(db_conn, "run-b", state="queued", issue_number=8)
    await db_conn.execute("UPDATE codaf.runs SET sandbox_id = %s WHERE run_id = 'run-a'", (BOX,))
    await db_conn.execute(
        """
        INSERT INTO codaf.sandbox_attempts
          (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state,
           launched_at, reusable)
        VALUES (%s, %s, 'run-a', 'att-a', 't1', %s, 'f1', 'launched', NOW(), TRUE)
        """,
        (BOX, BOX, OWNER),
    )

    app.state.github_vault = GitHubTokenVault(client_id="Iv1.test")  # held for GitHub first
    app.state.github_vault.set_token_for_testing("gho_test_memory_only", scopes=("repo",))
    runs = {r["run_id"]: r for r in (await _json(app, "/api/floor"))["runs"]}
    assert runs["run-b"]["waiting_for_sandbox"] == BOX
    assert runs["run-b"]["held_reason"]["check"] == "reusable_sandbox"  # #302, before a tick
    assert BOX in runs["run-b"]["held_reason"]["caption"]
    assert runs["run-a"]["waiting_for_sandbox"] is None
    assert runs["run-a"]["sandbox"]["reusable"] is True

    await db_conn.execute("UPDATE codaf.runs SET state = 'done' WHERE run_id = 'run-a'")
    await db_conn.execute("UPDATE codaf.sandbox_attempts SET state = 'result_ready', "
                          "ended_at = NOW() WHERE run_id = 'run-a'")
    runs = {r["run_id"]: r for r in (await _json(app, "/api/floor"))["runs"]}
    assert runs["run-b"]["waiting_for_sandbox"] is None
    assert runs["run-b"]["held_reason"] is None
    link = runs["run-a"]["sandbox"]
    assert (link["state"], link["deleted_at"], link["reusable"]) == ("ended", None, True)


async def test_archiving_and_deleting_a_run_leaves_its_reusable_sandbox(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app, client = await _rig(db_conn)
    await _ready_box(db_conn, client)
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="failed")
    await db_conn.execute(
        """
        INSERT INTO codaf.sandbox_attempts
          (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state,
           ended_at, reusable)
        VALUES (%s, %s, 'run-a', 'att-a', 't1', %s, 'f1', 'failed', NOW(), TRUE)
        """,
        (BOX, BOX, OWNER),
    )
    assert (await _post(app, "/api/runs/run-a/archive")).status_code == 200
    resp = await _delete(app, "/api/runs/run-a")
    assert resp.status_code == 200, resp.text
    assert await client.get(BOX) is not None and client.deleted_reusable == []
    assert [b.name for b in await reusable.list_boxes(db_conn, OWNER)] == [BOX]
