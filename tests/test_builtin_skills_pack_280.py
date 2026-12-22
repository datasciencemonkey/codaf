"""TDD (#280): the built-in skill pack is on by default, and the owner can turn it off.

One owner setting for the whole pack (all 57 built-in skills), stored in Lakebase; no row means
on. Off, no built-in skill reaches the chat agent's skills tools or the skills of a run prepared
after that. A run already going keeps what it was prepared with: the app reads the setting at
Sandbox prepare time.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import httpx
import psycopg
import pytest

from codaf.auth.middleware import issue_csrf_token
from codaf.execution.worker_bootstrap import build_prepare_worker, preparer
from codaf.interfaces.components import ComponentContext
from codaf.interfaces.worker import SKILLS_PLUGIN_HOME_RELATIVE, HardeningFailedError
from codaf.skills import store
from codaf.skills.archive import build_worker_skills_archive
from codaf.skills.bundle import SKILL_MD
from test_floorplan_views_198 import BASE_URL, OWNER, _app, _factory, _json, _run
from test_skills_mcp_187 import _call, _published
from test_worker_bootstrap_preparer_140 import _preparer, _setup

SCHEMA = "main.partyfact_owner_42"
PACK = "/api/agent/builtin-skills"


async def test_chat_serves_no_builtin_skill_while_the_pack_is_off(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """The owner's UC skills are still listed and loaded, and a UC skill under a built-in's name
    is still never what chat loads."""
    fake = await _published(db_conn)
    fake.skills[f"{SCHEMA}.databricks-core"] = {
        "name": f"skills/{SCHEMA}.databricks-core", "bundle_name": "databricks-core",
        "description": "Shadow", "finalize_time": "2026-12-21T00:00Z",
    }
    fake.files[f"{SCHEMA}.databricks-core"] = {SKILL_MD: b"Shadow\n"}
    await store.set_builtin_skills_enabled(db_conn, owner=OWNER, team_id="default",
                                           enabled=False)

    listed = await _call(db_conn, fake, "list_skills", {})
    assert listed["built_in"]["status"] == "off"
    assert "databricks-core" not in json.dumps(listed)
    assert f"{SCHEMA}.pf-hello" in listed["unity_catalog"]["skills"]
    fake.calls.clear()
    for tool, args in (("load_skill", {"name": "databricks-core"}),
                       ("load_skill", {"name": "databricks-isv-u2m"}),
                       ("read_skill_files", {"name": "databricks-core",
                                             "paths": ["databricks-cli-auth.md"]})):
        out = await _call(db_conn, fake, tool, args)
        assert out["error"].startswith("Built-in skill ") and " is off" in out["error"]
    assert fake.calls == []
    assert "Say hello." in (await _call(db_conn, fake, "load_skill", {"name": "pf-hello"}))["skill"]


async def test_list_skills_says_when_the_switch_could_not_be_read_and_keeps_uc(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Loading a built-in then fails the tool (``_json_tool``): nothing is served."""
    fake = await _published(db_conn)

    async def broken(*_args: object) -> bool:
        raise RuntimeError("database down")

    monkeypatch.setattr(store, "builtin_skills_enabled", broken)

    listed = await _call(db_conn, fake, "list_skills", {})

    assert listed["built_in"] == {
        "error": "Couldn't read whether the built-in skills are on (RuntimeError)"}
    assert f"{SCHEMA}.pf-hello" in listed["unity_catalog"]["skills"]
    with pytest.raises(RuntimeError):
        await _call(db_conn, fake, "load_skill", {"name": "databricks-core"})


async def test_a_run_prepared_while_the_pack_is_off_gets_only_the_owners_added_skills() -> None:
    """An added skill under a built-in's name still never takes its place. The attempt has no
    track, so on it would get the whole Dev-Kit too (#334)."""
    client, image, attempt = await _setup()
    md = b"---\nname: pf-hello\ndescription: Hi.\n---\nHi\n"
    asked: list[str] = []

    async def added() -> list[tuple[str, dict[str, bytes]]]:
        return [("pf-hello", {SKILL_MD: md}), ("databricks-apps", {SKILL_MD: md})]

    async def pack_on(run_id: str) -> bool:
        asked.append(run_id)
        return False

    prep = _preparer()
    prep.added_skills = added
    prep.builtin_skills_on = pack_on
    await prep(client, attempt)

    assert asked == [attempt.run_id]
    assert {k.split("/")[2] for k in image.skills} == {"pf-hello"}


async def test_prepare_fails_the_attempt_when_the_pack_setting_cannot_be_read() -> None:
    """Never a run with the skills the owner turned off, nor one silently without them."""
    client, _, attempt = await _setup()

    async def broken(_run_id: str) -> bool:
        raise psycopg.OperationalError("connection lost")

    prep = _preparer()
    prep.builtin_skills_on = broken
    with pytest.raises(HardeningFailedError, match="built-in skills are on .OperationalError."):
        await prep(client, attempt)


async def test_prepare_reads_the_pack_setting_of_the_owner_who_launched_the_run(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "r1")
    ctx = ComponentContext(settings=None, workspace_host="https://ws", pool=db_conn,
                           cred_store=None, owner_workspace_user="owner@example.com")
    pack_on = build_prepare_worker(ctx).builtin_skills_on
    assert pack_on is not None

    assert await pack_on("r1") is True  # no row: on
    await store.set_builtin_skills_enabled(db_conn, owner="someone-else", team_id="t1",
                                           enabled=False)
    assert await pack_on("r1") is True
    await store.set_builtin_skills_enabled(db_conn, owner=OWNER, team_id="t1", enabled=False)
    assert await pack_on("r1") is False
    with pytest.raises(LookupError):  # the preparer fails the attempt
        await pack_on("r-unknown")


def test_the_skills_script_with_no_skills_lists_none_and_still_makes_the_plugin(
    tmp_path: Path,
) -> None:
    """With no skill names, ``find`` must not list the whole folder (an image's own skill)."""
    archive = build_worker_skills_archive(None, builtin=False)
    assert archive.skills == () and archive.files == {}
    staged = tmp_path / "skills.tar.gz"
    staged.write_bytes(archive.data)
    image_skill = tmp_path / ".claude/skills/image-skill/SKILL.md"
    image_skill.parent.mkdir(parents=True)
    image_skill.write_text("image")
    argv = ["/bin/sh", "-c", preparer.SKILLS_SH, "pf-skills", archive.sha256, str(staged)]
    out = subprocess.run(  # noqa: S603
        argv, capture_output=True, text=True, check=True, env={**os.environ, "HOME": str(tmp_path)}
    ).stdout

    preparer.check_skills_listing(out, archive)  # raises on any file listed
    plugin = tmp_path / SKILLS_PLUGIN_HOME_RELATIVE
    assert (plugin / "skills").readlink() == tmp_path / ".claude/skills"
    assert (plugin / ".claude-plugin/plugin.json").is_file()


async def test_the_owner_turns_the_builtin_pack_off_and_back_on(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app = _app(db_conn)

    async def put(body: object) -> tuple[int, object]:
        headers = {"X-Forwarded-User": OWNER, "Origin": BASE_URL,
                   "X-CoDAF-CSRF": issue_csrf_token(app.state.settings.csrf_secret, OWNER)}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
            base_url=BASE_URL,
        ) as client:
            resp = await client.put(PACK, headers=headers, json=body)
        return resp.status_code, resp.json()

    def builtin_statuses(view: dict) -> set[str]:
        return {s["status"] for s in view["skills"] if s["source"].startswith("builtin_")}

    view = await _json(app, "/api/agent")
    assert (view["builtin"]["state"], view["builtin"]["can_turn_off"],
            view["builtin"]["can_turn_on"]) == ("on", True, False)
    assert builtin_statuses(view) == {"in_use"}

    assert await put({"enabled": False}) == (200, {"enabled": False})
    assert await put({"enabled": False}) == (200, {"enabled": False})  # idempotent
    view = await _json(app, "/api/agent")
    assert (view["builtin"]["state"], view["builtin"]["can_turn_off"],
            view["builtin"]["can_turn_on"], view["builtin"]["count"]) == ("off", False, False, 57)
    assert builtin_statuses(view) == {"off"}

    assert (await put({"enabled": "no"}))[0] == 422
    assert await put({"enabled": True}) == (200, {"enabled": True})
    view = await _json(app, "/api/agent")
    assert view["builtin"]["state"] == "on" and builtin_statuses(view) == {"in_use"}
