"""TDD (#187): publishing skills to ``<catalog>.partyfact_<user_short>`` (fake UC, no live call)."""

from __future__ import annotations

import pytest

from codaf.skills.bundle import validate_bundle
from codaf.skills.publish import (
    marker_comment,
    publish_bundle,
    publish_vendored,
    skills_schema_name,
    vendored_bundles,
)
from codaf.skills.uc import UcSkillsClient, UcSkillsError
from skills_support import TOKEN, FakeUc


def _client(fake: FakeUc) -> UcSkillsClient:
    async def token() -> str:
        return TOKEN

    return UcSkillsClient(
        workspace_host="https://ws.example", token_source=token, transport=fake.transport()
    )


def test_schema_name_is_the_owner_email_local_part() -> None:
    assert skills_schema_name("Sathish.Gangichetty+pf@databricks.com") == (
        "partyfact_sathish_gangichetty_pf"
    )


async def test_vendored_skills_publish_once_then_are_unchanged() -> None:
    fake = FakeUc()
    client = _client(fake)
    first = await publish_vendored(client, catalog="main", schema="partyfact_owner")
    expected = vendored_bundles()
    assert first == {"published": len(expected), "unchanged": 0, "schema_created": True}
    assert "main.partyfact_owner" in fake.schemas
    for skill_id, bundle in expected:
        full = f"main.partyfact_owner.{skill_id}"
        assert fake.files[full] == bundle.files
        assert fake.skills[full]["finalize_time"]
        assert fake.skills[full]["comment"] == marker_comment(bundle)
    assert fake.auth_headers == {f"Bearer {TOKEN}"}

    puts_before = sum(1 for m, _ in fake.calls if m == "PUT")
    again = await publish_vendored(client, catalog="main", schema="partyfact_owner")
    assert again == {"published": 0, "unchanged": len(expected), "schema_created": False}
    assert sum(1 for m, _ in fake.calls if m == "PUT") == puts_before


async def test_republish_replaces_the_bundle_and_a_failed_upload_is_retried() -> None:
    fake = FakeUc()
    fake.schemas.add("main.s")
    client = _client(fake)
    md = b"---\nname: pf-hello\ndescription: v1\n---\nv1\n"
    v1 = validate_bundle({"SKILL.md": md, "old.md": b"old\n"})
    assert await publish_bundle(client, catalog="main", schema="s", skill_id="pf-hello",
                                bundle=v1) == "published"
    v2 = validate_bundle({"SKILL.md": md.replace(b"v1", b"v2"), "new.md": b"new\n"})
    fake.fail[("PUT", "/api/2.0/fs/files/Skills/main/s/pf-hello/new.md")] = 500
    with pytest.raises(UcSkillsError) as err:
        await publish_bundle(client, catalog="main", schema="s", skill_id="pf-hello", bundle=v2)
    assert TOKEN not in str(err.value) and "detail" not in str(err.value)
    assert fake.skills["main.s.pf-hello"]["comment"] == marker_comment(v1)  # not marked done
    fake.fail.clear()
    assert await publish_bundle(client, catalog="main", schema="s", skill_id="pf-hello",
                                bundle=v2) == "published"
    assert fake.files["main.s.pf-hello"] == v2.files  # old.md removed
    assert fake.skills["main.s.pf-hello"]["description"] == "v2"
