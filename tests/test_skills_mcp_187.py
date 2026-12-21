"""TDD (#187): the main agent reads skills through the Unity Gateway Skills MCP, read-only.

The tools take the owner's skills schema from ``codaf.skills_settings``; the MCP is the
stateless JSON-RPC endpoint ``/ai-gateway/skills/?schema=<cat>.<schema>`` (FakeUc).
"""

from __future__ import annotations

import psycopg
import pytest

from codaf.skills import store
from codaf.skills.bundle import validate_bundle
from codaf.skills.mcp import READ_TOOLS, SkillsMcpClient, SkillsMcpError, skills_tool_call
from codaf.skills.publish import publish_bundle
from codaf.skills.uc import UcSkillsClient
from skills_support import FakeUc
from test_skill_bundle_187 import GOOD_MD

OWNER = "owner-42"
TURN_TOKEN = "turn-obo-token"


async def _published(db_conn: psycopg.AsyncConnection) -> FakeUc:
    fake = FakeUc(token=TURN_TOKEN)
    fake.schemas.add("main.partyfact_owner_42")

    async def token() -> str:
        return TURN_TOKEN

    uc = UcSkillsClient(workspace_host="https://ws.example", token_source=token,
                        transport=fake.transport())
    await publish_bundle(uc, catalog="main", schema="partyfact_owner_42", skill_id="pf-hello",
                         bundle=validate_bundle({"SKILL.md": GOOD_MD, "ref/a.md": b"A\n"}))
    await store.save_settings(db_conn, owner=OWNER, team_id="default", catalog="main",
                              schema="partyfact_owner_42")
    fake.calls.clear()
    return fake


async def _call(db: psycopg.AsyncConnection, fake: FakeUc, tool: str, args: dict) -> dict:
    return await skills_tool_call(
        db, owner_user=OWNER, token=TURN_TOKEN, workspace_host="https://ws.example",
        transport=fake.transport(), tool=tool, args=args,
    )


async def test_skills_tools_list_load_and_read_through_the_mcp(
    db_conn: psycopg.AsyncConnection,
) -> None:
    fake = await _published(db_conn)
    listed = await _call(db_conn, fake, "list_skills", {})
    assert "main.partyfact_owner_42.pf-hello" in listed["unity_catalog"]["skills"]
    loaded = await _call(db_conn, fake, "load_skill", {"name": "pf-hello"})
    assert "Say hello." in loaded["skill"]
    files = await _call(db_conn, fake, "read_skill_files",
                        {"name": "pf-hello", "paths": ["ref/a.md"]})
    assert "=== ref/a.md ===\nA" in files["files"]
    assert {path for _, path in fake.calls} == {"/ai-gateway/skills/"}
    assert fake.auth_headers >= {f"Bearer {TURN_TOKEN}"}
    missing = await _call(db_conn, fake, "load_skill", {"name": "nope"})
    assert missing == {"error": "Skill not found: main.partyfact_owner_42.nope"}


async def test_skills_tools_need_a_schema_and_safe_names(db_conn: psycopg.AsyncConnection) -> None:
    fake = FakeUc(token=TURN_TOKEN)
    listed = await _call(db_conn, fake, "list_skills", {})
    assert listed["unity_catalog"]["status"] == "not_configured"
    assert fake.calls == []
    fake = await _published(db_conn)
    for args in ({"name": "../x"}, {"name": "other.schema.skill"},
                 {"name": "pf-hello", "paths": ["../../etc/passwd"]},
                 {"name": "databricks-core", "paths": ["../databricks-apps/SKILL.md"]}):
        tool = "read_skill_files" if "paths" in args else "load_skill"
        with pytest.raises(ValueError):
            await _call(db_conn, fake, tool, args)
    assert fake.calls == []


async def test_the_mcp_client_never_calls_a_write_tool() -> None:
    fake = FakeUc(token=TURN_TOKEN)
    client = SkillsMcpClient(workspace_host="https://ws.example", token=TURN_TOKEN,
                             schema="main.s", transport=fake.transport())
    assert READ_TOOLS == frozenset({"list_skills", "load_skill", "get_skill_files"})
    for tool in ("create_skill", "update_skill", "delete_skill", "skill_main.s.x"):
        with pytest.raises(SkillsMcpError):
            await client.call(tool, {})
    assert fake.calls == []
