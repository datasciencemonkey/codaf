"""TDD (#278 item 1): ``load_skill`` pages a long SKILL.md instead of cutting it at the cap.

45 of the 57 bundled SKILL.md files are over the 8 KiB tool cap (#264), so chat saw only their
first 8 KiB. Each reply now carries one page that fits the cap and says where the next one starts
(``next_offset``); the Skills MCP's ``load_skill`` takes no offset, so a Unity Catalog skill is
paged the same way from the text the MCP returns.
"""

from __future__ import annotations

import json

import psycopg
import pytest

from codaf.agentbricks.bounded import MAX_TOOL_RESULT_BYTES, TRUNCATION_MARKER
from codaf.agentbricks.tools import build_skills_tools
from codaf.skills import builtin
from codaf.skills.bundle import SKILL_MD
from skills_support import FakeUc
from test_skills_mcp_187 import OWNER, TURN_TOKEN, _call, _published

SCHEMA = "main.partyfact_owner_42"


async def _read_whole(load_tool: object, name: str) -> tuple[str, int]:
    """Every page of ``name`` through the agent's real tool: the text and the page count."""
    text, offset, pages = "", 0, 0
    while offset is not None:
        raw = await load_tool.on_invoke_tool(  # type: ignore[attr-defined]
            None, json.dumps({"name": name, "offset": offset})
        )
        assert len(raw.encode()) <= MAX_TOOL_RESULT_BYTES and TRUNCATION_MARKER not in raw
        page = json.loads(raw)
        assert page["offset"] == offset and page["total_chars"] >= len(text)
        text, offset, pages = text + page["skill"], page["next_offset"], pages + 1
    return text, pages


async def test_load_skill_pages_every_long_skill_to_its_end_within_the_cap(
    db_conn: psycopg.AsyncConnection,
) -> None:
    fake = await _published(db_conn)
    # An added skill well over the cap, with text that JSON-escapes to more bytes than it has
    body = "".join(f'{i:04} "quoted" é ✓ \\ tab\there\n' for i in range(900))
    fake.files[f"{SCHEMA}.pf-hello"] = {SKILL_MD: body.encode()}
    _, load_tool, _ = build_skills_tools(
        db_conn, owner_user=OWNER, token=TURN_TOKEN, workspace_host="https://ws.example",
        transport=fake.transport(),
    )

    paged = 0
    for skill in builtin.builtin_skills():
        expected = (skill.root / skill.skill_id / SKILL_MD).read_text()
        text, pages = await _read_whole(load_tool, skill.skill_id)
        assert text == expected, skill.skill_id
        paged += pages > 1
    assert paged >= 45  # the issue's count: every one of them was cut before
    text, pages = await _read_whole(load_tool, "pf-hello")
    assert text == f"[Loaded {SCHEMA}.pf-hello]\n\n{body}" and pages > 4


@pytest.mark.parametrize("offset", [-1, "10", True])
async def test_load_skill_refuses_an_offset_that_is_not_a_place_in_the_text(
    db_conn: psycopg.AsyncConnection, offset: object
) -> None:
    with pytest.raises(ValueError, match="offset"):
        await _call(db_conn, FakeUc(token=TURN_TOKEN), "load_skill",
                    {"name": "databricks-core", "offset": offset})


async def test_load_skill_says_when_the_offset_is_past_the_end(
    db_conn: psycopg.AsyncConnection,
) -> None:
    fake = FakeUc(token=TURN_TOKEN)
    total = (await _call(db_conn, fake, "load_skill", {"name": "databricks-core"}))["total_chars"]

    out = await _call(db_conn, fake, "load_skill", {"name": "databricks-core", "offset": total})

    assert out == {"error": f"offset {total} is past the end of databricks-core's SKILL.md "
                            f"({total} characters)"}
