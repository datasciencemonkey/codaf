"""TDD (#187): the Skills view API. UC writes need the secure-code sign-in; signed out it is
read-only. Added skills are validated, then published only after the owner approves the exact
bundle (bound to its sha256). The UC and MCP calls go to ``FakeUc``.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import zipfile
from typing import Any

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.interfaces.credentials import (
    SECURE_CODE_POLICY,
    CredentialKind,
    CredentialUnavailableError,
)
from codaf.protocols import FakeCredentialBroker
from codaf.skills import store
from codaf.skills.bundle import bundle_from_files
from codaf.skills.publish import vendored_bundles
from codaf.skills.service import SIGN_IN_TO_ADD, SkillsAccess
from skills_support import TOKEN, FakeUc
from test_skill_bundle_187 import GOOD_MD

OWNER = "owner-42"
SCHEMA = "partyfact_owner_42"
BASE_URL = "http://localhost:8000"


class _Provider:
    kind = CredentialKind.SECURE_CODE
    policy = SECURE_CODE_POLICY

    def __init__(self, signed_in: bool) -> None:
        self.signed_in = signed_in

    async def is_available(self) -> bool:
        return self.signed_in

    async def access_token(self) -> str:
        if not self.signed_in:
            raise CredentialUnavailableError(self.kind, "signed_out")
        return TOKEN

    async def remaining_ttl_seconds(self) -> int:
        return 3600 if self.signed_in else 0


class _Api:
    def __init__(self, db: psycopg.AsyncConnection, fake: FakeUc, *, signed_in: bool) -> None:
        settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                                  "CODAF_OWNER_USER": OWNER})
        self.app = create_main_app(
            settings=settings,
            broker=FakeCredentialBroker(),
        )
        self.app.state.db_conn = db
        self.provider = _Provider(signed_in)
        self.app.state.skills_access = SkillsAccess(
            provider=self.provider, workspace_host="https://ws.example", transport=fake.transport()
        )
        csrf = issue_csrf_token(settings.csrf_secret, OWNER)
        self.headers = {"X-Forwarded-User": OWNER, "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}

    async def call(self, method: str, path: str, body: Any = None) -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("203.0.113.5", 44444)),
            base_url=BASE_URL,
        ) as client:
            return await client.request(method, path, json=body, headers=self.headers)


def _upload(files: dict[str, bytes]) -> dict[str, str]:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return {
        "source": "upload",
        "filename": "pf-hello.zip",
        "content_base64": base64.b64encode(buf.getvalue()).decode(),
    }


async def test_signed_out_the_skills_page_is_read_only(db_conn: psycopg.AsyncConnection) -> None:
    fake = FakeUc()
    api = _Api(db_conn, fake, signed_in=False)
    page = (await api.call("GET", "/api/skills")).json()
    assert page["signed_in"] is False and page["read_only_reason"] == SIGN_IN_TO_ADD
    assert SIGN_IN_TO_ADD == "Sign in with secure code to add skills"
    for method, path, body in (
        ("PUT", "/api/skills/settings", {"catalog": "main"}),
        ("POST", "/api/skills/publish-vendored", None),
        ("POST", "/api/skills/additions", _upload({"SKILL.md": GOOD_MD})),
        ("POST", "/api/skills/additions/sa_x/approve", {"expected_sha256": "0" * 64}),
    ):
        resp = await api.call(method, path, body)
        assert resp.status_code == 403, path
        assert resp.json()["error"] == {"code": "sign_in_required", "message": SIGN_IN_TO_ADD}
    assert fake.calls == []  # nothing reached UC, and no token was asked for


async def test_first_run_picks_the_default_catalog_and_publishes_the_vendored_skills(
    db_conn: psycopg.AsyncConnection,
) -> None:
    fake = FakeUc(default_catalog="main")
    api = _Api(db_conn, fake, signed_in=True)
    page = (await api.call("GET", "/api/skills")).json()
    assert page["settings"] is None and page["default_catalog"] == "main"
    bad = await api.call("PUT", "/api/skills/settings", {"catalog": "bad.name"})
    assert bad.status_code == 422
    saved = (await api.call("PUT", "/api/skills/settings", {"catalog": "main"})).json()
    assert saved["settings"] == {"catalog": "main", "schema": SCHEMA}
    assert (await api.call("POST", "/api/skills/publish-vendored")).status_code == 202
    await asyncio.wait_for(api.app.state.skills_publish_task, 10)
    page = (await api.call("GET", "/api/skills")).json()
    assert page["vendored"]["status"] == "published"
    assert len(page["published"]) == len(vendored_bundles())
    assert {s["full_name"] for s in page["published"]} >= {f"main.{SCHEMA}.u2m"}
    assert fake.auth_headers == {f"Bearer {TOKEN}"}


async def _signed_in_with_schema(db_conn: psycopg.AsyncConnection) -> tuple[_Api, FakeUc]:
    fake = FakeUc()
    api = _Api(db_conn, fake, signed_in=True)
    assert (await api.call("PUT", "/api/skills/settings", {"catalog": "main"})).status_code == 200
    fake.schemas.add(f"main.{SCHEMA}")
    return api, fake


async def test_an_added_skill_is_published_only_after_the_owner_approves_that_bundle(
    db_conn: psycopg.AsyncConnection,
) -> None:
    api, fake = await _signed_in_with_schema(db_conn)
    resp = await api.call("POST", "/api/skills/additions",
                          _upload({"pf-hello/SKILL.md": GOOD_MD, "pf-hello/ref.md": b"r\n"}))
    assert resp.status_code == 201, resp.text
    added = resp.json()["addition"]
    assert (added["status"], added["skill_name"], added["description"]) == (
        "pending", "pf-hello", "Says hello.")
    assert [f["path"] for f in added["files"]] == ["SKILL.md", "ref.md"]
    assert fake.skills == {}  # validated, not published

    preview = (await api.call("GET", f"/api/skills/additions/{added['addition_id']}")).json()
    assert preview["skill_md"] == GOOD_MD.decode()
    assert preview["text_files"] == [{"path": "ref.md", "text": "r\n"}]  # every byte reviewed
    path = f"/api/skills/additions/{added['addition_id']}/approve"
    stale = await api.call("POST", path, {"expected_sha256": "f" * 64})
    assert stale.status_code == 409 and fake.skills == {}
    ok = await api.call("POST", path, {"expected_sha256": added["bundle_sha256"]})
    assert ok.status_code == 200, ok.text
    assert ok.json()["addition"]["status"] == "published"
    full = f"main.{SCHEMA}.pf-hello"
    assert fake.files[full] == {"SKILL.md": GOOD_MD, "ref.md": b"r\n"}
    page = (await api.call("GET", "/api/skills")).json()
    assert full in {s["full_name"] for s in page["published"]}
    # ...and the next worker run gets it (prepare_worker's added_skills loader)
    assert await store.published_worker_skills(db_conn) == [
        ("pf-hello", {"SKILL.md": GOOD_MD, "ref.md": b"r\n"})]
    assert (await api.call("POST", path, {"expected_sha256": added["bundle_sha256"]})
            ).status_code == 409  # approve once


async def test_a_published_skill_that_no_longer_passes_the_check_is_left_out_and_logged(
    db_conn: psycopg.AsyncConnection, caplog: pytest.LogCaptureFixture
) -> None:
    """#233 widened the hidden-character check; worker archives re-validate stored rows."""
    added = await store.create_addition(
        db_conn, owner="owner-1", team_id="t1", source_kind="upload", source_ref="x.zip",
        bundle=bundle_from_files([("SKILL.md", GOOD_MD)]),
    )
    stored = {p: base64.b64encode(d).decode() for p, d in
              {"SKILL.md": GOOD_MD, "ref.md": "a\u200db".encode()}.items()}
    await db_conn.execute(
        "UPDATE codaf.skill_additions SET status = 'published', approved_at = NOW(),"
        " contents = %s::jsonb WHERE addition_id = %s",
        (json.dumps(stored), added["addition_id"]),
    )
    with caplog.at_level(logging.WARNING, logger="codaf.skills.store"):
        assert await store.published_worker_skills(db_conn) == []
    assert "pf-hello" in caplog.text and "U+200D" in caplog.text


async def test_add_skill_refuses_invalid_bundles_and_vendored_names(
    db_conn: psycopg.AsyncConnection,
) -> None:
    api, fake = await _signed_in_with_schema(db_conn)
    evil = await api.call("POST", "/api/skills/additions",
                          _upload({"SKILL.md": GOOD_MD, "../../etc/x": b"x"}))
    assert evil.status_code == 422 and "unsafe path" in evil.json()["error"]["message"]
    clash = GOOD_MD.replace(b"name: pf-hello", b"name: databricks-apps")
    taken = await api.call("POST", "/api/skills/additions", _upload({"SKILL.md": clash}))
    assert taken.status_code == 422 and "bundled" in taken.json()["error"]["message"]
    page = (await api.call("GET", "/api/skills")).json()
    assert page["additions"] == [] and fake.skills == {}


async def test_rejecting_an_addition_keeps_it_out_of_uc(db_conn: psycopg.AsyncConnection) -> None:
    api, fake = await _signed_in_with_schema(db_conn)
    added = (await api.call("POST", "/api/skills/additions", _upload({"SKILL.md": GOOD_MD}))
             ).json()["addition"]
    base = f"/api/skills/additions/{added['addition_id']}"
    assert (await api.call("POST", f"{base}/reject")).json()["addition"]["status"] == "rejected"
    late = await api.call("POST", f"{base}/approve", {"expected_sha256": added["bundle_sha256"]})
    assert late.status_code == 409 and fake.skills == {}
    assert "contents" not in json.dumps((await api.call("GET", "/api/skills")).json())


@pytest.mark.parametrize("source", [{"source": "git", "url": "http://github.com/a/b"},
                                    {"source": "uc", "name": "only.two"}])
async def test_git_and_uc_sources_validate_their_reference(
    db_conn: psycopg.AsyncConnection, source: dict[str, str]
) -> None:
    api, _fake = await _signed_in_with_schema(db_conn)
    resp = await api.call("POST", "/api/skills/additions", source)
    assert resp.status_code == 422


async def test_a_schema_someone_else_owns_is_never_used(db_conn: psycopg.AsyncConnection) -> None:
    """#187 review B1: a pre-created partyfact_<user> schema could feed the agent unapproved
    skills, so PartyFact uses the schema only when the signed-in user owns it."""
    fake = FakeUc()
    fake.schemas.add(f"main.{SCHEMA}")
    fake.schema_owners[f"main.{SCHEMA}"] = "mallory@example.com"
    api = _Api(db_conn, fake, signed_in=True)
    resp = await api.call("PUT", "/api/skills/settings", {"catalog": "main"})
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "schema_not_owned"
    assert (await api.call("GET", "/api/skills")).json()["settings"] is None

    fake.schema_owners.clear()  # ours at first...
    assert (await api.call("PUT", "/api/skills/settings", {"catalog": "main"})).status_code == 200
    added = (await api.call("POST", "/api/skills/additions", _upload({"SKILL.md": GOOD_MD}))
             ).json()["addition"]
    fake.schema_owners[f"main.{SCHEMA}"] = "mallory@example.com"  # ...then handed over
    path = f"/api/skills/additions/{added['addition_id']}/approve"
    resp = await api.call("POST", path, {"expected_sha256": added["bundle_sha256"]})
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "schema_not_owned"
    assert fake.skills == {}
    assert (await api.call("POST", "/api/skills/publish-vendored")).status_code == 202
    await asyncio.wait_for(api.app.state.skills_publish_task, 10)
    assert fake.skills == {}


async def test_a_failed_publish_never_strands_the_addition(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#187 review S2: the token can expire between the sign-in check and the publish."""
    api, fake = await _signed_in_with_schema(db_conn)
    added = (await api.call("POST", "/api/skills/additions", _upload({"SKILL.md": GOOD_MD}))
             ).json()["addition"]

    async def expired() -> str:
        raise CredentialUnavailableError(CredentialKind.SECURE_CODE, "expired")

    api.provider.access_token = expired  # type: ignore[method-assign]
    base = f"/api/skills/additions/{added['addition_id']}"
    resp = await api.call("POST", f"{base}/approve", {"expected_sha256": added["bundle_sha256"]})
    assert resp.status_code == 502 and TOKEN not in resp.text
    row = (await api.call("GET", base)).json()
    assert row["status"] == "failed" and "CredentialUnavailableError" in row["failure_reason"]
    assert (await api.call("POST", f"{base}/reject")).json()["addition"]["status"] == "rejected"


async def test_a_published_skill_can_be_removed_everywhere(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#187 review S4: the kill switch for a skill found to be bad after approval."""
    api, fake = await _signed_in_with_schema(db_conn)
    added = (await api.call("POST", "/api/skills/additions", _upload({"SKILL.md": GOOD_MD}))
             ).json()["addition"]
    base = f"/api/skills/additions/{added['addition_id']}"
    await api.call("POST", f"{base}/approve", {"expected_sha256": added["bundle_sha256"]})
    assert f"main.{SCHEMA}.pf-hello" in fake.skills
    v2_md = GOOD_MD.replace(b"Says hello.", b"Says hello again.")
    v2 = (await api.call("POST", "/api/skills/additions", _upload({"SKILL.md": v2_md}))
          ).json()["addition"]
    v2_base = f"/api/skills/additions/{v2['addition_id']}"
    await api.call("POST", f"{v2_base}/approve", {"expected_sha256": v2["bundle_sha256"]})
    assert (await api.call("GET", base)).json()["status"] == "superseded"
    resp = await api.call("POST", f"{v2_base}/remove")
    assert resp.status_code == 200 and resp.json()["addition"]["status"] == "removed"
    # v1 must not come back for workers once the name is removed (re-review)
    assert fake.skills == {} and await store.published_worker_skills(db_conn) == []
