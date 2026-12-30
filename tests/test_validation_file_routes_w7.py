"""The file and package routes (#375): from an upload to the package in the outbox.

Real Postgres and the whole app, over a fake Files API that holds both volumes. A partner's file
lands in the private volume, is checked, and leaves only inside the package the owner approved.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import html
import io
import json
import logging
import re
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

from codaf.api import _validation_signals as signals
from codaf.api import validations
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.validation import agent_state, compared, file_checks, package, readable, record, volumes
from codaf.validation.status import FILE_SOURCES
from test_validation_file_checks_w7 import SECRETS, git, mp4, mvhd, pdf, png

BASE_URL, OWNER, TOKEN = "http://localhost:8000", "dev-owner", "owner-token-value"
PRIVATE, OUTBOX = "/Volumes/main/pf/private", "/Volumes/main/pf/outbox"
ROOT = "/api/validations"
FILES_API, FOLDERS_API = "/api/2.0/fs/files", "/api/2.0/fs/directories"
CSP = "content-security-policy"


class FilesApi(httpx.AsyncBaseTransport):
    """Both volumes, by path. ``answer`` replaces the reply to everything but a DELETE."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.answer: int | None = None
        self.on_put: Callable[[], Awaitable[Any]] | None = None
        self.can_delete = True
        self.calls: list[tuple[str, str]] = []
        self.listing: Callable[[str], httpx.Response] | None = None

    def folder(self, path: str) -> httpx.Response:
        """What is directly in ``path``, as the workspace lists it."""
        inside = {p[len(path) + 1:].partition("/")[::2] for p in self.within(path)}
        return httpx.Response(200, json={"contents": [
            # The path of a folder ends with a slash, seen on a real workspace (#484)
            {"path": f"{path}/{name}{'/' * bool(below)}", "name": name,
             "is_directory": bool(below)}
            for name, below in sorted(inside)
        ]} if inside else {})

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        assert request.url.host == "workspace.example.com"
        if request.url.path.startswith(FOLDERS_API):
            path = request.url.path.removeprefix(FOLDERS_API)
            self.calls.append(("LIST", path))
            return (self.listing or self.folder)(path)
        path = request.url.path.removeprefix(FILES_API)
        self.calls.append((request.method, path))
        if request.method == "DELETE":
            if not self.can_delete:
                return httpx.Response(503)
            return httpx.Response(204 if self.files.pop(path, None) is not None else 404)
        if self.answer is not None:
            return httpx.Response(self.answer, text=f"secret {path}")
        if request.method == "PUT":
            if path in self.files and request.url.params["overwrite"] != "true":
                return httpx.Response(409)
            self.files[path] = b""  # there before its body is complete
            async for part in request.stream:
                self.files[path] += part
            if self.on_put is not None:
                await self.on_put()
            return httpx.Response(204)
        if path not in self.files:
            return httpx.Response(404)
        content = self.files[path]
        if "range" not in request.headers:
            return httpx.Response(200, content=content)
        start, end = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        part = content[start : end + 1]
        return httpx.Response(206, content=part, headers={
            "Content-Range": f"bytes {start}-{start + len(part) - 1}/{len(content)}",
        })

    def within(self, volume: str) -> dict[str, bytes]:
        return {p: c for p, c in self.files.items() if p.startswith(volume + "/")}


@pytest.fixture
def files_api(monkeypatch: pytest.MonkeyPatch) -> FilesApi:
    fake, client = FilesApi(), volumes._client
    monkeypatch.setattr(volumes, "_client", lambda token, transport: client(token, fake))
    monkeypatch.setenv("DATABRICKS_HOST", "workspace.example.com")  # as the Apps runtime sets it
    return fake


@pytest.fixture
async def pool(
    db_conn: psycopg.AsyncConnection, pg_dsn: str
) -> AsyncIterator[AsyncConnectionPool]:
    async with AsyncConnectionPool(
        pg_dsn, min_size=1, max_size=4, open=False, kwargs={"autocommit": True}
    ) as opened:
        yield opened


def _app(pool: AsyncConnectionPool, **env: str) -> Any:
    settings = load_settings({"CODAF_DEV_MODE": "true", **env})
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_pool = pool
    return app


def _headers(app: Any) -> dict[str, str]:
    return {
        "X-Forwarded-User": OWNER, "X-Forwarded-Access-Token": TOKEN, "Origin": BASE_URL,
        "X-CoDAF-CSRF": issue_csrf_token(app.state.settings.csrf_secret, OWNER),
    }


class Owner:
    """The owner's browser, on one validation."""

    def __init__(self, app: Any, pool: AsyncConnectionPool, files_api: FilesApi) -> None:
        self.app, self.pool, self.files_api, self.vid = app, pool, files_api, ""
        self.approved = "0" * 64  # what the page last approved; it names that when it sends
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url=BASE_URL, headers=_headers(app),
        )

    async def call(self, method: str, path: str, **given: Any) -> httpx.Response:
        if path == "/package/send" and given.get("json") is None:
            given["json"] = {"manifest_sha256": self.approved}
        reply = await self.client.request(method, f"{ROOT}/{self.vid}{path}", **given)
        if path == "/package/approve" and reply.is_success:
            self.approved = given["json"]["manifest_sha256"]
        return reply

    async def ok(self, method: str, path: str, body: Any = None) -> Any:
        reply = await self.call(method, path, json=body)
        assert reply.is_success, (method, path, reply.text)
        return reply.json()

    async def refused(self, method: str, path: str, **given: Any) -> tuple[int, str]:
        reply = await self.call(method, path, **given)
        detail = reply.json()["detail"]
        assert set(detail) == {"code", "message"} | (
            {"stops"} if detail["code"] == "cannot_send" else set()
        )
        for private in (TOKEN, "/Volumes/main", "secret"):
            assert private not in detail["message"]
        return reply.status_code, detail["code"]

    async def upload(
        self, kind: str, name: str, content: Any, **headers: str
    ) -> httpx.Response:
        return await self.call(
            "POST", "/files", params={"kind": kind, "name": name}, content=content, headers=headers
        )

    async def rows(self) -> list[dict[str, Any]]:
        return (await record.get_validation(self.pool, self.vid, owner=OWNER)).files

    async def check(self) -> None:
        """What the background runner does with each uploaded file."""
        for f in await self.rows():
            if f["state"] == "received":
                found = file_checks.check_file(
                    f["kind"], f["name"], self.files_api.files[f["volume_path"]],
                    size=f["size_bytes"], sha256=f["sha256"],
                )
                await record.mark_file_checked(
                    self.pool, f["file_id"], media_type=found.media_type,
                    duration_s=found.duration_s, has_sound=found.has_sound,
                )

    async def checked(self, kind: str, name: str, content: bytes) -> str:
        assert (await self.upload(kind, name, content)).status_code == 201
        await self.check()
        return str((await self.rows())[-1]["file_id"])

    async def prove(self) -> None:
        """What the readers answer: every must-pass item is supported by the files."""
        ids = {f["kind"]: f["file_id"] for f in await self.rows() if f["state"] == "checked"}
        subjects = {"demo": ids["demo"], "diagram": ids["diagram"], "document": ids["other"],
                    "log": "2026-12-01/2026-12-14"}
        now = await record.get_validation(self.pool, self.vid, owner=OWNER)
        assert now.checklist is not None
        for item in now.checklist.items:
            for group in item.proof if item.must_pass else ():
                source = next(s for s in subjects if s in group)
                await record.add_observation(
                    self.pool, cycle_id=now.cycle["cycle_id"], work_id="reader", item_id=item.id,
                    source=source, subject=subjects[source], observation="supports",
                    evidence={"user_agent": "Acme_Sync", "sound_read": True, "moments": [
                        {"start_s": 1, "end_s": None, "what": "A table", "on_screen": 5},
                        {"start_s": 2, "end_s": 3, "what": None},
                        {"start_s": 3, "end_s": 2, "what": "Backwards"},
                        {"start_s": "4", "end_s": 5, "what": "Text"},
                        {"start_s": True, "end_s": 5, "what": "Boolean"},
                    ]},
                )
        await self.done()

    async def done(self) -> None:
        """No reader has anything left to do, and what is left was compared and not found."""
        now = await record.get_validation(self.pool, self.vid, owner=OWNER)
        await self.pool_run("UPDATE codaf.validation_cycles SET commit_sha ="
                            " COALESCE(commit_sha, %s) WHERE cycle_id = %s",
                            "c" * 40, now.cycle["cycle_id"])  # what the review reads
        for m in compared.not_compared(now):
            await record.add_observation(
                self.pool, cycle_id=now.cycle["cycle_id"], work_id="reader", item_id=m["item_id"],
                source=m["source"], observation="not_found",
                subject=m["file_id"] or (
                    "2026-12-01/2026-12-14" if m["source"] == "log"
                    else now.cycle["commit_sha"] or "c" * 40),
                evidence={"user_agent": "Acme_Sync"} if m["source"] == "log" else {})
        await self.pool_run("UPDATE codaf.validation_work SET state = 'done'"
                            " WHERE state = 'ready'")

    async def pool_run(self, query: str, *args: Any) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(query, args)  # type: ignore[arg-type]

    async def ready(self) -> dict[str, bytes]:
        """Everything the package needs, uploaded through the routes and checked."""
        sent = {"demo.mp4": mp4(), "diagram.png": png(), "notes.md": b"# How it works\n"}
        await self.ok("PUT", "/expectations", {"text": "It copies tables."})
        await self.ok("PUT", "/user-agent", {"product": "Acme_Sync/1.2"})
        await self.ok("PUT", "/track", {"track": "connected_isv"})
        for kind, name in (("demo", "demo.mp4"), ("diagram", "diagram.png"),
                           ("other", "notes.md")):
            await self.checked(kind, name, sent[name])
        await self.prove()
        return sent


async def _start(
    app: Any, pool: AsyncConnectionPool, files_api: FilesApi, product: str = "Sync"
) -> Owner:
    owner = Owner(app, pool, files_api)
    new = await owner.client.post(ROOT, json={"partner_name": "Acme", "product_name": product})
    owner.vid = new.json()["validation_id"]
    return owner


@pytest.fixture
async def owner(pool: AsyncConnectionPool, files_api: FilesApi) -> AsyncIterator[Owner]:
    one = await _start(_app(pool), pool, files_api)
    saved = await one.client.put(f"{ROOT}/settings", json={
        "private_volume": PRIVATE, "outbox_volume": OUTBOX, "warehouse_id": None,
    })
    assert saved.is_success
    yield one
    await one.client.aclose()


# --- The whole path ---------------------------------------------------------------------------


async def test_a_file_leaves_only_in_the_package_the_owner_approved(
    owner: Owner, tmp_path: Path
) -> None:
    api, sent = owner.files_api, await owner.ready()
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "client.py").write_text("print('SOURCE')")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "1")
    git(tmp_path, "bundle", "create", "repo.bundle", "HEAD", "--all")
    await owner.checked("repo_bundle", "repo.bundle", (tmp_path / "repo.bundle").read_bytes())
    await owner.ok("PUT", "/source", {"file_id": (await owner.rows())[-1]["file_id"]})
    await owner.done()

    # Each upload is one object under the private volume, named by ids only
    assert len(api.within(PRIVATE)) == 4 and api.within(OUTBOX) == {}
    for path in api.files:
        assert re.fullmatch(rf"{PRIVATE}/validations/{owner.vid}/[0-9a-f]{{32}}", path)

    draft = await owner.ok("GET", "/package")
    assert (draft["state"], draft["can_send"], draft["stops"], draft["approved_at"]) == (
        "draft", True, [], None,
    )
    assert await owner.refused("POST", "/package/send") == (409, "not_approved")
    assert (await owner.ok("GET", ""))["next_step"]["code"] == "review_package"
    with signals.listen(owner.vid) as changed:
        approved = await owner.ok(
            "POST", "/package/approve", {"manifest_sha256": draft["manifest_sha256"]}
        )
        assert changed.is_set()
    assert (approved["state"], approved["manifest"]) == ("approved", draft["manifest"])
    assert approved["approved_at"] and api.within(OUTBOX) == {}
    (card,) = (await owner.client.get(ROOT)).json()["validations"]
    for view in (await owner.ok("GET", ""), card):
        assert (view["stage"], view["next_step"]["code"]) == ("send", "send_package")

    with signals.listen(owner.vid) as changed:
        reasons: list[str] = []
        owner.app.state.validation_runner = SimpleNamespace(kick=reasons.append)
        written = await owner.ok("POST", "/package/send")
        assert reasons == ["a package was sent"]  # it set the date of the next check
        assert changed.is_set()
    assert (written["state"], written["manifest"]) == ("written", draft["manifest"])
    assert written["pages"] == approved["pages"] == draft["pages"]
    # And the summary on the approval page is the one on top of the first of them (#508)
    assert written["summary"] == approved["summary"] == draft["summary"]
    top = draft["pages"][0]["html"].split("<h2>In short</h2>")[1].split("</section>")[0]
    shown_first = [
        part["text"] for row in draft["summary"] for line in row["lines"]
        for part in [{"text": row["title"]}, *line["parts"], *sum(line["under"], [])]
    ]
    assert len(shown_first) > 20 and all(html.escape(text) in top for text in shown_first)
    assert written["written_at"] and written["stops"] == ["already_sent"]
    assert not written["can_send"]
    # Where it is, so that the partner can tell their Databricks contact (#438)
    assert written["package_path"] in api.files
    assert (await owner.ok("GET", ""))["package_path"] == written["package_path"]
    assert draft["package_path"] is approved["package_path"] is None
    ((path, body),) = api.within(OUTBOX).items()
    cycle = (await owner.ok("GET", ""))["cycle"]["cycle_id"]
    assert re.fullmatch(rf"{OUTBOX}/{cycle}-[0-9a-f]{{32}}\.zip", path)
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        manifest = archive.read("manifest.json")
        # The page that was shown before the approval is the one that was sent, to the byte (#450)
        shown = {p["entry"]: p["html"].encode() for p in draft["pages"]}
        assert list(shown) == ["read-first.html", "app-results.html"]
        assert {name: archive.read(name) for name in shown} == shown
        inside = {n.partition("-")[2]: archive.read(n) for n in archive.namelist()[3:]}
    assert hashlib.sha256(manifest).hexdigest() == draft["manifest_sha256"]
    assert inside == sent and b"SOURCE" not in body and b"client.py" not in body
    listed = {f["name"]: f["sha256"] for f in json.loads(manifest)["files"]}
    assert listed == {n: hashlib.sha256(c).hexdigest() for n, c in sent.items()}
    # Sending twice changes nothing, and what is shown stays what was sent
    assert await owner.ok("POST", "/package/send") == written == await owner.ok("GET", "/package")
    assert (await owner.ok("GET", ""))["next_step"]["code"] == "wait_for_databricks"
    assert sum(method == "PUT" and p == path for method, p in api.calls) == 1


async def test_the_same_file_uploaded_as_another_kind_is_the_same_file(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#509: a document that spoke against an item comes back as a diagram that shows it. In a
    record from before #533, which keeps the first answer."""
    monkeypatch.setattr(record, "_take_over", AsyncMock(return_value=False))
    await owner.ok("PUT", "/expectations", {"text": "It copies tables."})
    await owner.ok("PUT", "/track", {"track": "built_on"})

    async def says(file_id: str, source: str, observation: str) -> None:
        now = await record.get_validation(owner.pool, owner.vid, owner=OWNER)
        await record.add_observation(
            owner.pool, cycle_id=now.cycle["cycle_id"], work_id=file_id, source=source,
            item_id="built_on.core_platform", subject=file_id, observation=observation, evidence={})

    first = await owner.checked("other", "design.pdf", pdf())
    await says(first, "document", "contradicts")
    await owner.ok("DELETE", f"/files/{first}")
    again = await owner.checked("diagram", "picture.pdf", pdf())
    await says(again, "diagram", "supports")

    shown = await owner.ok("GET", "/package")
    assert shown["manifest"]["removed_files"] == []
    (row,) = [r for r in shown["summary"] if r["title"] == "What spoke against an item before"]
    said = "".join(part["text"] for part in row["lines"][0]["under"][0])
    title = next(i["title"] for i in shown["manifest"]["items"]
                 if i["item_id"] == "built_on.core_platform")
    assert said.endswith(
        " The same file is in this package as picture.pdf, uploaded as Diagram. Now it shows"
        f" {title}.")


def _sent_from(shown: dict[str, Any]) -> dict[str, Any]:
    """The manifest, put together again from nothing but the view."""
    def renamed(row: dict[str, Any], **names: str) -> dict[str, Any]:
        return {names.get(key, key): value for key, value in row.items()}

    def without(row: dict[str, Any], *keys: str) -> dict[str, Any]:
        """Leaves out a field that this kind of row does not have; the view then says null."""
        assert not any(row[key] for key in keys)
        return {key: value for key, value in row.items() if key not in keys}

    items, claims = [], []
    for item in shown["items"]:
        evidence = []
        for e in item["evidence"]:
            absent = () if e["source"] == "demo" else ("moments",)
            absent += () if e["source"] in FILE_SOURCES else ("file_id",)
            absent += tuple(k for k in ("from_check", "found_before_rewording") if e[k] is None)
            evidence.append(renamed(without(e, *absent), answer="observation"))
        if item["claim"] is not None:
            said = {"from_check": item["claim_from_check"]} if item["claim_from_check"] else {}
            claims.append({"item_id": item["item_id"], "words": item["claim"], **said})
        items.append(renamed(
            {**{k: v for k, v in item.items()
                if k not in ("claim", "claim_from_check")}, "evidence": evidence}, item_id="id"
        ))
    plain = {k: v for k, v in shown.items()
             if k not in ("checklist_sha256", "removed_files", "questions", "not_real")}
    # Only a package that answers some has them (test_validation_questions_w13.py)
    asked = {} if shown["questions"] is None else {
        "questions_copied_by_partner": shown["questions"]}
    # Only one with a point that the partner did not answer (#567)
    if plain["points_not_answered"] is None:
        del plain["points_not_answered"]
    if shown["not_real"] is not None:
        asked["partner_says_not_real"] = shown["not_real"]
    earlier = [{**renamed(e, check_number="check"),
                "items": [renamed(i, item_id="id") for i in e["items"]]}
               for e in shown["earlier_contradictions"]]
    return {
        **renamed(plain, format_version="format"),
        **asked,
        "checklist": {"id": shown["checklist"], "sha256": shown["checklist_sha256"]},
        "files": [without(f, "contradicted") for f in shown["files"]],
        "withdrawn_files": [without(f, "entry") for f in shown["removed_files"]],
        "earlier_contradictions": earlier,
        "facts": [renamed(f, fact_id="id") for f in shown["facts"]],
        "items": items,
        "claims": sorted(claims, key=lambda claim: claim["item_id"]),
    }


async def test_the_package_shown_is_the_one_that_is_sent(owner: Owner) -> None:
    await owner.ready()
    gone = await owner.checked("demo", "old.mp4", mp4(end=b"\0\0\0\x08free"))
    now = await record.get_validation(owner.pool, owner.vid, owner=OWNER)
    await record.add_observation(
        owner.pool, cycle_id=now.cycle["cycle_id"], work_id="w", item_id="connected.demo",
        source="demo", subject=gone, observation="contradicts",
        evidence={"moments": [{"start_s": 1, "end_s": None, "what": "secret"}]},
    )
    await owner.ok("DELETE", f"/files/{gone}")
    await owner.ok("PUT", "/source", {"repo": "acme/sync", "commit_sha": "c" * 40})
    await record.add_observation(
        owner.pool, cycle_id=now.cycle["cycle_id"], work_id="w", item_id="connected.public_apis",
        source="repo", subject="c" * 40, observation="supports", evidence={"reasoning": "secret"},
    )
    await owner.ok("POST", "/items/connected.docs/claim", {"words": "We do"})
    await owner.ok("PUT", "/facts/uses_jdbc", {"value": False, "reason": "Python only"})
    await owner.ok("POST", "/points", {"title": "Reads a table", "start_s": 2.5})
    demo = next(f["file_id"] for f in (await owner.ok("GET", ""))["files"] if f["kind"] == "demo")
    await record.propose_points(owner.pool, demo, [
        {"start_s": 1, "what": "Signs in", "evidence": "secret"},
        {"start_s": 2, "what": "Shows a name", "evidence": "secret"},
        {"start_s": 3, "what": "Opens a menu", "evidence": "secret"},
    ])
    first, second, _ = [
        p for p in (await owner.ok("GET", ""))["points"] if p["state"] == "proposed"
    ]
    assert (first["edited"], first["read_as"]) == (False, None)
    # Moments that nobody confirmed hold no send (#567)
    await owner.pool_run("UPDATE codaf.validation_work SET state = 'done', waiting_for = NULL")
    assert (await owner.ok("GET", "/package"))["can_send"]
    await owner.ok(
        "PUT", f"/points/{first['point_id']}", {"state": "confirmed", "title": "Uses OAuth"}
    )
    view = await owner.ok("PUT", f"/points/{second['point_id']}", {"state": "dismissed"})
    assert [(p["title"], p["edited"], p["read_as"]) for p in view["points"]] == [
        ("Uses OAuth", True, "Signs in"), ("Shows a name", False, "Shows a name"),
        ("Reads a table", False, None), ("Opens a menu", False, None),
    ]

    shown = (await owner.ok("GET", "/package"))["manifest"]
    manifest, _ = package.build_manifest(
        await record.get_validation(owner.pool, owner.vid, owner=OWNER)
    )
    # The rule itself: the owner approves the exact contents. A field that is sent and not shown,
    # or shown and not sent, fails here. The parts below only make sure that none of it is empty.
    assert _sent_from(shown) == manifest
    assert all(manifest.values()) and manifest["origin"] == "first"
    assert {e["source"] for i in shown["items"] for e in i["evidence"]} == {
        "demo", "diagram", "document", "log", "repo",
    }
    assert [f["name"] for f in shown["files"]] == ["demo.mp4", "diagram.png", "notes.md"]
    assert {f["contradicted"] for f in shown["files"]} == {None}
    assert [(f["file_id"], f["name"], f["contradicted"]) for f in shown["removed_files"]] == [
        (gone, "old.mp4", ["connected.demo"])
    ]
    (earlier,) = shown["earlier_contradictions"]
    assert (earlier["name"], earlier["why"]) == ("old.mp4", "The file was removed.")
    assert earlier["items"][0]["moments"] == [{"start_s": 1.0, "end_s": None}]
    assert shown["facts"] == [{"fact_id": "uses_jdbc", "value": False, "reason": "Python only"}]
    assert [
        (p["title"], p["source"], p["edited"], p["read_as"]) for p in shown["points"]
    ] == [("Uses OAuth", "demo", True, "Signs in"), ("Reads a table", "partner", False, None)]
    assert shown["left_out_points"] == [
        {"title": None, "read_as": "Shows a name", "answered": True, "file_id": demo,
         "clip_withdrawn": False, "start_s": 2.0}
    ]
    assert shown["points_not_answered"] == [
        {"read_as": "Opens a menu", "file_id": demo, "start_s": 3.0}]
    items = {i["item_id"]: i for i in shown["items"]}
    assert items["connected.docs"]["claim"] == "We do"
    assert {i: r["status"] for i, r in items.items()} == {
        i["id"]: i["status"] for i in manifest["items"]
    }
    # The review screen lists the very moments that are sent
    moments = [{"start_s": 1.0, "end_s": None}, {"start_s": 2.0, "end_s": 3.0}]
    assert items["connected.demo"]["evidence"][0]["moments"] == moments
    view = await owner.ok("GET", "")
    evidence = next(i for i in view["items"] if i["item_id"] == "connected.demo")["evidence"][0]
    assert [{k: m[k] for k in ("start_s", "end_s")} for m in evidence["moments"]] == moments
    assert [(m["what"], m["on_screen"]) for m in evidence["moments"]] == [
        ("A table", None), ("", None),
    ]
    assert evidence["sound_read"] is True


async def test_an_approval_ends_when_anything_changes(owner: Owner) -> None:
    # Not ready yet: the answer says what is missing
    reply = await owner.call("GET", "/package")
    assert reply.status_code == 409
    assert set(reply.json()["detail"]["stops"]) >= {"track_not_confirmed", "no_demo"}
    await owner.ready()
    first = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": first})
    await owner.ok("POST", "/items/connected.docs/claim", {"words": "One more thing"})
    now = await owner.ok("GET", "/package")
    assert (now["state"], now["approved_at"]) == ("draft", None)
    assert (await owner.ok("GET", ""))["next_step"]["code"] == "review_package"
    old = {"json": {"manifest_sha256": first}}
    for path, given in (("/package/approve", old), ("/package/send", {})):
        assert await owner.refused("POST", path, **given) == (409, "package_changed")

    # Approved, then no longer sendable: both refusals name the reason
    await owner.ok("POST", "/package/approve", {"manifest_sha256": now["manifest_sha256"]})
    demo = next(f for f in await owner.rows() if f["kind"] == "demo")
    await owner.ok("DELETE", f"/files/{demo['file_id']}")
    for path, given in (("/package/approve", old), ("/package/send", {})):
        detail = (await owner.call("POST", path, **given)).json()["detail"]
        assert detail["code"] == "cannot_send" and "no_demo" in detail["stops"]
    assert owner.files_api.within(OUTBOX) == {}


async def test_an_update_keeps_the_approval_or_the_page_says_what_is_different(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#485. The second update adds a field to the package, so the approval is of other contents."""
    await owner.ready()
    first = await owner.ok("GET", "/package")
    assert first["approval_ended"] is None
    named = {"manifest_sha256": first["manifest_sha256"]}
    approved = await owner.ok("POST", "/package/approve", named)
    monkeypatch.setattr(package, "__version__", "98.0.0")
    assert await owner.ok("GET", "/package") == approved
    assert (await owner.ok("GET", ""))["next_step"]["code"] == "send_package"
    assert (await owner.client.get(ROOT)).json()["validations"][0]["stage"] == "send"

    build = package.build_manifest

    def newer(now: record.Snapshot, **given: Any) -> tuple[dict[str, Any], str]:
        manifest, _ = build(now, **given)
        for item in manifest["items"]:
            item["weight"] = 3
        return manifest, hashlib.sha256(package.canonical_json(manifest)).hexdigest()

    monkeypatch.setattr(package, "build_manifest", newer)
    assert await owner.refused("POST", "/package/send", json=named) == (409, "package_changed")
    now = await owner.ok("GET", "/package")
    assert (now["state"], now["approval_ended"]) == ("draft", {
        "app_version": first["manifest"]["app_version"],
        "outbox_changed": False, "changes": [
            {"field": "items", "by_update": True, "hides_secret": False}],
    })
    # The owner's own change is told apart from it
    await owner.ok("POST", "/items/connected.docs/claim", {"words": "One more thing"})
    now = await owner.ok("GET", "/package")
    assert {"field": "claims", "by_update": False, "hides_secret": False} in now[
        "approval_ended"]["changes"]
    named = {"manifest_sha256": now["manifest_sha256"]}
    assert (await owner.ok("POST", "/package/approve", named))["approval_ended"] is None
    assert (await owner.ok("POST", "/package/send", named))["state"] == "written"


async def test_a_page_that_is_behind_cannot_send_what_it_does_not_show(owner: Owner) -> None:
    await owner.ready()
    first = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": first})
    # In another tab
    await owner.ok("POST", "/items/connected.docs/claim", {"words": "One more thing"})
    second = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": second})

    at = f"{ROOT}/{owner.vid}/package/send"
    for given, answer in (
        ({"json": {"manifest_sha256": first}}, (409, "package_changed")),
        ({}, (422, "package_not_named")),
        ({"json": {}}, (422, "package_not_named")),
        ({"json": {"manifest_sha256": None}}, (422, "package_not_named")),
        ({"json": {"manifest_sha256": second.upper()}}, (422, "invalid_request")),
        ({"json": {"manifest_sha256": second, "force": True}}, (422, "invalid_request")),
    ):
        assert await _code(owner.client.post(at, **given)) == answer, given
        assert owner.files_api.within(OUTBOX) == {}
    named = {"json": {"manifest_sha256": second}}
    written = await owner.client.post(at, **named)
    assert written.json()["state"] == "written"
    assert (await owner.client.post(at, **named)).json() == written.json()
    old = {"json": {"manifest_sha256": first}}
    assert await _code(owner.client.post(at, **old)) == (409, "no_open_cycle")
    assert "is already in your outbox." in validations.ANSWERS["no_open_cycle"][1]
    # And so it stays once a new check is open, whether or not that one has a package yet
    await owner.ok("POST", "/cycles")
    assert await _code(owner.client.post(at, **named)) == (409, "no_open_cycle")
    assert await _code(owner.client.post(at, **old)) == (409, "not_approved")


async def test_an_approval_for_another_outbox_does_not_read_as_approved(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed try may have left a zip in the first one, so sending asks for a new approval."""
    await owner.ready()
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})

    async def fail() -> None:
        owner.files_api.on_put = None
        raise httpx.ReadError("cut")

    owner.files_api.on_put = fail
    assert await owner.refused("POST", "/package/send") == (503, "storage_unavailable")
    assert (await owner.ok("GET", "/package"))["state"] == "approved"
    settings = {"private_volume": PRIVATE, "outbox_volume": OUTBOX + "2", "warehouse_id": None}
    assert (await owner.client.put(f"{ROOT}/settings", json=settings)).is_success
    # The app was updated too, but that is not why: only the outbox is named
    before = package.__version__
    monkeypatch.setattr(package, "__version__", "98.0.0")
    monkeypatch.setitem(
        readable.LAYOUTS, 99, lambda manifest, terms: {"read-first.html": "Other words"})
    monkeypatch.setattr(readable, "LAYOUT", 99)
    assert await owner.refused("POST", "/package/send") == (409, "outbox_changed")
    now = await owner.ok("GET", "/package")
    assert (now["state"], now["approval_ended"]) == (
        "draft", {"app_version": before, "outbox_changed": True, "changes": []})
    assert (await owner.ok("GET", ""))["next_step"]["code"] == "review_package"


async def test_an_outbox_that_changes_during_a_send_is_a_refusal_with_a_reason(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    await owner.ready()
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})
    monkeypatch.setattr(package, "_outbox_path", lambda held: "/Volumes/main/pf/third/a.zip")
    assert await owner.refused("POST", "/package/send") == (409, "outside_outbox")
    assert owner.files_api.within(OUTBOX) == {}


async def test_a_file_changed_in_the_volume_after_approval_is_not_sent(owner: Owner) -> None:
    await owner.ready()
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})
    stored = next(iter(owner.files_api.within(PRIVATE)))
    for content in (b"print('code')", b"x" * (package.MAX_FILE_BYTES + 1)):
        owner.files_api.files[stored] = content
        assert await owner.refused("POST", "/package/send") == (409, "file_changed")
    del owner.files_api.files[stored]
    assert await owner.refused("POST", "/package/send") == (409, "storage_not_found")
    assert owner.files_api.within(OUTBOX) == {}


# --- Uploading --------------------------------------------------------------------------------


async def test_two_files_sent_with_one_idempotency_key_are_two_files(owner: Owner) -> None:
    for name, content in (("a.png", png()), ("b.pdf", pdf())):
        reply = await owner.upload("diagram", name, content, **{"Idempotency-Key": "same"})
        assert reply.status_code == 201
        assert reply.headers["x-content-type-options"] == "nosniff"
        assert "default-src 'self'" in reply.headers[CSP]
    first, second = await owner.rows()
    assert (first["state"], first["size_bytes"], first["sha256"]) == (
        "received", len(png()), hashlib.sha256(png()).hexdigest(),
    )
    assert second["sha256"] == hashlib.sha256(pdf()).hexdigest()
    view = await owner.ok("GET", "")
    assert [w["kind"] for w in view["work"]] == ["check_file", "check_file"]
    assert view["files"][0]["media_type"] is None  # nothing has looked inside yet


async def test_an_upload_that_cannot_be_kept_is_refused_before_it_is_read(
    owner: Owner, pool: AsyncConnectionPool
) -> None:
    reads = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal reads
        reads += 1
        yield b"x"

    too_big = {"content-length": "24000001"}
    assert await _code(owner.upload("demo", "a.mp4", body(), **too_big)) == (422, "demo_too_large")
    assert await _code(owner.upload("demo", " ", body())) == (422, "file_name_empty")
    assert await _code(owner.upload("demo", "a" * 256, body())) == (422, "file_name_too_long")
    assert await _code(owner.upload("code", "a.py", body())) == (422, "invalid_request")
    await owner.pool_run("UPDATE codaf.validation_settings SET outbox_volume = NULL")
    assert await _code(owner.upload("demo", "a.mp4", body())) == (409, "volumes_not_set")
    # Written behind the settings route's back, as a deploy's overrides could be
    await owner.pool_run("UPDATE codaf.validation_settings SET outbox_volume = %s", OUTBOX)
    assert (await owner.upload("demo", "a.mp4", b"x")).status_code == 201
    kept = dict(owner.files_api.files)
    await owner.pool_run("UPDATE codaf.validation_settings SET private_volume = %s,"
                         " outbox_volume = %s", OUTBOX, PRIVATE)
    assert await _code(owner.upload("demo", "b.mp4", body())) == (409, "volume_role_conflict")
    await owner.pool_run("UPDATE codaf.validation_settings SET private_volume = %s,"
                         " outbox_volume = %s", PRIVATE, OUTBOX)
    await owner.pool_run("UPDATE codaf.validation_cycles SET closed_at = NOW()")
    assert await _code(owner.upload("demo", "b.mp4", body())) == (409, "no_open_cycle")
    assert (reads, owner.files_api.files) == (0, kept)


async def _code(reply: Awaitable[httpx.Response]) -> tuple[int, str]:
    got = await reply
    return got.status_code, got.json()["detail"]["code"]


async def test_the_bytes_that_arrive_are_what_is_counted(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(file_checks.MAX_BYTES, "diagram", 10)

    async def body(size: int) -> AsyncIterator[bytes]:
        for _ in range(size):
            yield b"x"

    assert await _code(owner.upload("diagram", "a.png", body(11))) == (422, "diagram_too_large")
    assert (owner.files_api.files, await owner.rows()) == ({}, [])
    assert (await owner.upload("diagram", "a.png", body(10))).status_code == 201


async def test_a_clip_is_refused_before_it_is_read_when_no_time_is_left(owner: Owner) -> None:
    async def body() -> AsyncIterator[bytes]:
        pytest.fail("read")
        yield b""

    view = (await owner.call("GET", "")).json()
    assert (view["demo_limit_s"], view["demo_left_s"]) == (900, 900)
    fid = await owner.checked("other", "a.mp4", mp4(header=mvhd(900_000)))
    assert (await owner.call("GET", "")).json()["demo_left_s"] == 0
    for kind, name in (("demo", "b.mp4"), ("other", "b.MOV")):
        assert await _code(owner.upload(kind, name, body())) == (409, "no_demo_time_left")
    assert (await owner.upload("other", "notes.md", b"text")).status_code == 201
    await owner.ok("DELETE", f"/files/{fid}")
    assert (await owner.upload("demo", "b.mp4", mp4())).status_code == 201


async def test_the_limits_in_the_answers_are_the_ones_in_force() -> None:
    minutes = f"{file_checks.MAX_DEMO_SECONDS // 60} minutes"
    assert minutes in validations.ANSWERS["no_demo_time_left"][1]
    assert minutes in file_checks.REFUSALS["demos_too_long"]
    for kind, cap in file_checks.MAX_BYTES.items():
        assert f"{cap // 1_000_000} MB" in validations.ANSWERS[f"{kind}_too_large"][1]


async def test_a_browser_that_leaves_mid_upload_leaves_no_object_and_no_row(owner: Owner) -> None:
    messages = iter([
        {"type": "http.request", "body": b"half a video", "more_body": True},
        {"type": "http.disconnect"},
    ])
    path = f"{ROOT}/{owner.vid}/files"
    await owner.app({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": path, "raw_path": path.encode(),
        "query_string": b"kind=demo&name=a.mp4",
        "headers": [(k.lower().encode(), v.encode()) for k, v in _headers(owner.app).items()],
        "client": ("127.0.0.1", 44444), "server": ("localhost", 8000),
    }, lambda: _next(messages), _ignore)
    assert [method for method, _ in owner.files_api.calls] == [
        "LIST", "LIST", "PUT", "DELETE",  # both volumes were looked at when they were saved
    ]
    assert (owner.files_api.files, await owner.rows()) == ({}, [])


async def _next(messages: Any) -> Any:
    return next(messages)


async def _ignore(_message: Any) -> None:
    return None


async def test_an_upload_that_gets_no_row_leaves_no_object(owner: Owner) -> None:
    assert (await owner.upload("diagram", "a.png", png())).status_code == 201
    kept = dict(owner.files_api.files)
    assert await _code(owner.upload("other", "same.png", png())) == (409, "duplicate_file")
    owner.files_api.on_put = lambda: owner.pool_run(
        "UPDATE codaf.validation_cycles SET closed_at = NOW()"
    )
    assert await _code(owner.upload("diagram", "b.pdf", pdf())) == (409, "no_open_cycle")
    assert owner.files_api.files == kept and len(await owner.rows()) == 1


async def test_an_object_is_kept_when_its_row_may_be_there(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connection lost at the commit does not say whether the row was stored."""
    receive = record.receive_file

    async def lost(*args: Any, **given: Any) -> None:
        await receive(*args, **given)
        raise psycopg.OperationalError("server closed the connection")

    monkeypatch.setattr(record, "receive_file", lost)
    assert await _code(owner.upload("diagram", "a.png", png())) == (503, "database_unavailable")
    (row,) = await owner.rows()
    assert list(owner.files_api.files) == [row["volume_path"]]


async def test_a_refusal_by_the_workspace_says_what_to_do(owner: Owner) -> None:
    shown = await owner.checked("diagram", "a.png", png())
    for status, expected in (
        (401, (409, "sign_in_expired")), (403, (409, "storage_no_access")),
        (404, (409, "storage_not_found")), (429, (503, "storage_unavailable")),
        (503, (503, "storage_unavailable")), (400, (500, "storage_refused")),
    ):
        owner.files_api.answer = status
        assert await owner.refused(
            "POST", "/files", params={"kind": "other", "name": "b.pdf"}, content=pdf()
        ) == expected
        for headers in ({}, {"Range": "bytes=0-1"}):
            assert await owner.refused(
                "GET", f"/files/{shown}/content", headers=headers
            ) == expected
    del owner.client.headers["X-Forwarded-Access-Token"]
    assert await owner.refused("GET", f"/files/{shown}/content") == (409, "sign_in_expired")


async def test_an_upload_that_never_ends_is_stopped(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(validations, "UPLOAD_SECONDS", 0.1)

    async def body() -> AsyncIterator[bytes]:
        for _ in range(100):  # two seconds, so that a missing limit fails and does not hang
            yield b"x"
            await asyncio.sleep(0.02)

    assert await _code(owner.upload("demo", "a.mp4", body())) == (422, "upload_timeout")
    assert (owner.files_api.files, await owner.rows()) == ({}, [])


async def test_an_object_with_a_row_is_never_cleaned_up(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever goes wrong after the commit, the file is recorded."""
    async def broken(*_: Any) -> None:
        raise psycopg.errors.DataError("while reading it back")

    monkeypatch.setattr(validations, "_view", broken)
    assert await _code(owner.upload("diagram", "a.png", png())) == (500, "internal_error")
    (row,) = await owner.rows()
    assert list(owner.files_api.files) == [row["volume_path"]]


async def test_a_file_name_is_not_logged(
    owner: Owner, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        assert (await owner.upload("diagram", "Project Falcon.png", png())).status_code == 201
    said = [r.getMessage() for r in caplog.records if BASE_URL not in r.getMessage()]  # the client
    assert any("http_request" in line for line in said)
    assert not any("Falcon" in line for line in said)


# --- Passwords and tokens (#444) --------------------------------------------------------------


async def test_a_secret_is_refused_everywhere_and_repeated_nowhere(
    owner: Owner, caplog: pytest.LogCaptureFixture
) -> None:
    """In a file's name, a file and a typed answer: one kind each, so a find names its place."""
    in_name, in_file, typed = (
        SECRETS[k] for k in ("databricks_pat", "github_token", "aws_access_key")
    )
    replies: list[str] = []

    async def refused(path: str, **given: Any) -> str:
        reply = await owner.call("POST", path, **given)
        replies.append(reply.text)
        detail = reply.json()["detail"]
        assert (reply.status_code, detail["code"]) == (409, "secret_found")
        return str(detail["message"])

    with caplog.at_level(logging.DEBUG):
        await owner.ready()
        kept = dict(owner.files_api.files)
        words = await refused("/files", params={"kind": "other", "name": f"{in_name}.md"},
                              content=b"notes")
        assert "file's name" in words and "a Databricks token" in words
        assert owner.files_api.files == kept  # refused before a byte was stored

        await owner.upload("other", "setup.md", f"Use {in_file}\n".encode())
        row = (await owner.rows())[-1]
        with pytest.raises(file_checks.FileRefused) as caught:
            await owner.check()
        assert await record.mark_file_rejected(owner.pool, row["file_id"], caught.value.code)
        view = await owner.ok("GET", "")
        assert view["files"][-1]["reject_code"] == "secret_github_token"
        assert "setup.md" not in json.dumps((await owner.ok("GET", "/package"))["manifest"])
        async with owner.pool.connection() as conn:
            state = await agent_state.read_state(
                conn, owner=OWNER, settings=owner.app.state.settings, running=True)
        replies += [json.dumps(view), json.dumps(state.told)]
        assert "secret_github_token" in replies[-1]

        await owner.ok("POST", "/items/connected.docs/claim", {"words": f"Try {typed}"})
        sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
        words = await refused("/package/approve", json={"manifest_sha256": sha256})
        assert "What you told us about" in words and "an AWS access key" in words
        assert owner.files_api.within(OUTBOX) == {}

        # The way out, to the end
        await owner.ok("POST", "/items/connected.docs/claim", {"words": "Try dapiXXXXXXXX"})
        sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
        await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})
        await owner.ok("POST", "/package/send")

    async with owner.pool.connection() as conn:
        tables = [name for (name,) in await (await conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'codaf' AND tablename LIKE"
            " 'validation%%'")).fetchall()]
        stored = {t: str(await (await conn.execute(
            f"SELECT t::text FROM codaf.{t} t"  # noqa: S608
        )).fetchall()) for t in tables}
    # What the partner typed stays theirs, in the answer they typed it in, and in no other table
    assert typed in stored.pop("validation_observations")
    logged = [line for line in caplog.text.splitlines() if BASE_URL not in line]  # the client
    assert any("audit_event" in line for line in logged)
    (sent,) = owner.files_api.within(OUTBOX).values()
    for secret in (in_name, in_file, typed):
        assert secret not in "\n".join((*replies, *logged, *stored.values()))
        assert secret.encode() not in sent


# --- Several at once --------------------------------------------------------------------------


@pytest.fixture
def slow_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    """Widens the moment around the claim of a role, so that a wrong lock order always shows."""
    claim = record._claim_role

    async def slowly(*args: Any) -> None:
        await asyncio.sleep(0.05)
        await claim(*args)
        await asyncio.sleep(0.05)

    monkeypatch.setattr(record, "_claim_role", slowly)


@pytest.mark.usefixtures("slow_claim")
@pytest.mark.parametrize(("validations_", "each"), [(1, 2), (1, 3), (2, 2)])
async def test_files_dropped_together_are_all_kept(
    owner: Owner, validations_: int, each: int
) -> None:
    """A demo and a diagram at once is the ordinary case. The first round also claims the role."""
    owners = [owner]
    if validations_ == 2:
        owners.append(await _start(owner.app, owner.pool, owner.files_api, "Other"))
    for turn in range(3):
        replies = await asyncio.wait_for(asyncio.gather(*(
            one.upload("other", f"{turn}{n}.md", f"{turn} {n}".encode())
            for one in owners for n in range(each)
        )), 20)
        assert [r.status_code for r in replies] == [201] * len(owners) * each
    rows = [row for one in owners for row in await one.rows()]
    assert {r["volume_path"] for r in rows} == set(owner.files_api.files)
    assert len(rows) == 3 * len(owners) * each


async def test_a_role_is_locked_only_when_it_is_new_and_after_the_validation(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record, "LOCK_SECONDS", 0.5)
    claim = "INSERT INTO codaf.validation_volume_roles (volume, role) VALUES (%s, 'private')"
    async with asyncio.timeout(20), owner.pool.connection() as conn:
        # Another upload is claiming the volume, and does not finish: a clean refusal, in time
        async with conn.transaction(force_rollback=True):
            await conn.execute(claim, (PRIVATE,))
            assert await _code(owner.upload("other", "a.md", b"a")) == (409, "busy")
        # While an upload waits for its validation, it has not touched the role
        async with conn.transaction(force_rollback=True):
            await conn.execute("SELECT 1 FROM codaf.validations FOR UPDATE")
            waiting = asyncio.create_task(record.receive_file(
                owner.pool, owner.vid, file_id="f1", kind="other", name="a.md", media_type=None,
                size_bytes=1, sha256="a" * 64, volume_path=f"{PRIVATE}/f1", owner=OWNER,
            ))
            await asyncio.sleep(0.2)
            await conn.execute("SET LOCAL lock_timeout = '100ms'")
            await conn.execute(claim, (PRIVATE,))
            with pytest.raises(record.RecordError, match="busy"):
                await waiting
        # Once there, a role is only read, so nobody waits for it
        assert (await owner.upload("other", "a.md", b"a")).status_code == 201
        async with conn.transaction():
            await conn.execute("SELECT 1 FROM codaf.validation_volume_roles FOR UPDATE")
            assert (await owner.upload("other", "b.md", b"b")).status_code == 201


async def test_an_upload_that_ends_during_a_send_does_not_wait_for_it(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A send can take minutes. The upload would hold the settings and a connection all along."""
    await owner.ready()
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})
    kept = owner.files_api.within(PRIVATE)
    monkeypatch.setattr(record, "LOCK_SECONDS", 0.2)
    writing, send, upload = asyncio.Event(), [], []

    async def upload_lands() -> None:
        owner.files_api.on_put = zip_lands
        send.append(asyncio.create_task(owner.call("POST", "/package/send")))
        await asyncio.wait_for(writing.wait(), 5)

    async def zip_lands() -> None:
        writing.set()
        await asyncio.wait({upload[0]}, timeout=5)
        assert upload[0].done()

    owner.files_api.on_put = upload_lands
    upload.append(asyncio.create_task(owner.upload("diagram", "late.pdf", pdf())))
    assert await _code(upload[0]) == (409, "busy")
    assert (await send[0]).json()["state"] == "written"
    assert owner.files_api.within(PRIVATE) == kept  # nothing without a row


@pytest.mark.parametrize("error", [
    psycopg.errors.DeadlockDetected, psycopg.errors.LockNotAvailable,
])
async def test_a_lost_lock_is_no_lost_connection(
    owner: Owner, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    """The database undid the change, so there is no row, although psycopg files both under
    ``OperationalError``."""
    async def refused(*_: Any, **__: Any) -> None:
        raise error("undone")

    monkeypatch.setattr(record, "receive_file", refused)
    assert await _code(owner.upload("diagram", "a.png", png())) == (409, "busy")
    assert owner.files_api.files == {}


# --- A volume keeps its role ------------------------------------------------------------------


async def _settings(owner: Owner, private: str, outbox: str) -> tuple[int, str | None]:
    reply = await owner.client.put(f"{ROOT}/settings", json={
        "private_volume": private, "outbox_volume": outbox, "warehouse_id": None,
    })
    return reply.status_code, None if reply.is_success else reply.json()["detail"]["code"]


CONFLICT = (409, "volume_role_conflict")


async def test_the_volumes_cannot_swap_during_the_first_upload(owner: Owner) -> None:
    swaps = []

    async def swap() -> None:
        swaps.append(await _settings(owner, OUTBOX, PRIVATE))

    owner.files_api.on_put = swap
    assert (await owner.upload("diagram", "a.png", png())).status_code == 201
    assert swaps == [CONFLICT]


async def test_a_volume_that_may_hold_an_unchecked_file_never_becomes_the_outbox(
    owner: Owner,
) -> None:
    owner.files_api.can_delete = False
    owner.files_api.on_put = lambda: owner.pool_run(
        "UPDATE codaf.validation_cycles SET closed_at = NOW()"
    )
    assert await _code(owner.upload("diagram", "a.png", png())) == (409, "no_open_cycle")
    assert await owner.rows() == [] and len(owner.files_api.within(PRIVATE)) == 1
    assert await _settings(owner, OUTBOX, PRIVATE) == CONFLICT
    assert await _settings(owner, "/Volumes/main/pf/new", PRIVATE) == CONFLICT
    assert await _settings(owner, "/Volumes/main/pf/new", OUTBOX) == (200, None)


async def test_a_role_alone_is_enough_and_a_package_gives_one_too(owner: Owner) -> None:
    await _failed_send(owner)
    async with owner.pool.connection() as conn:
        cur = await conn.execute("SELECT volume, role FROM codaf.validation_volume_roles")
        assert set(await cur.fetchall()) == {(PRIVATE, "private"), (OUTBOX, "outbox")}
        # Two volumes with no file and no package in the record
        await conn.execute("INSERT INTO codaf.validation_volume_roles (volume, role) VALUES"
                           " ('/Volumes/a/b/p', 'private'), ('/Volumes/a/b/o', 'outbox')")
    assert await _settings(owner, "/Volumes/a/b/new", "/Volumes/a/b/p") == CONFLICT
    assert await _settings(owner, "/Volumes/a/b/o", "/Volumes/a/b/new") == CONFLICT
    assert await _settings(owner, "/Volumes/a/b/p", "/Volumes/a/b/o") == (200, None)


async def test_an_upload_waits_for_settings_that_are_being_saved(owner: Owner) -> None:
    async with owner.pool.connection() as conn:
        async with conn.transaction():
            await record.put_settings(
                conn, private_volume=OUTBOX, outbox_volume=PRIVATE, warehouse_id=None,
                updated_by=OWNER,
            )
            upload = asyncio.create_task(owner.upload("diagram", "a.png", png()))
            await asyncio.sleep(0.3)
            assert not upload.done()
    assert (await upload).status_code == 201
    assert len(owner.files_api.within(OUTBOX)) == 1 and owner.files_api.within(PRIVATE) == {}


async def test_volumes_set_the_wrong_way_round_can_be_corrected_before_an_upload(
    owner: Owner,
) -> None:
    assert await _settings(owner, OUTBOX, PRIVATE) == (200, None)
    # Refused before a byte was sent, so nothing can be in either volume
    big = {"content-length": "24000001"}
    assert await _code(owner.upload("demo", "a.mp4", b"x", **big)) == (422, "demo_too_large")
    token = owner.client.headers.pop("X-Forwarded-Access-Token")
    assert await _code(owner.upload("demo", "a.mp4", b"x")) == (409, "sign_in_expired")
    owner.client.headers["X-Forwarded-Access-Token"] = token
    assert await _settings(owner, PRIVATE, OUTBOX) == (200, None)
    assert (await owner.upload("diagram", "a.png", png())).status_code == 201


async def test_a_deploys_private_volume_is_used_and_keeps_its_role(
    pool: AsyncConnectionPool, files_api: FilesApi
) -> None:
    deploy = "/Volumes/main/deploy/private"
    owner = await _start(_app(pool, CODAF_VALIDATION_PRIVATE_VOLUME=deploy), pool, files_api)
    await owner.pool_run("UPDATE codaf.validation_settings SET private_volume = %s,"
                         " outbox_volume = %s", PRIVATE, OUTBOX)
    files_api.can_delete = False
    files_api.on_put = lambda: owner.pool_run(
        "UPDATE codaf.validation_cycles SET closed_at = NOW()"
    )
    assert await _code(owner.upload("diagram", "a.png", png())) == (409, "no_open_cycle")
    assert len(files_api.within(deploy)) == 1 and files_api.within(PRIVATE) == {}
    # The next deployment has it as the outbox
    files_api.on_put = None
    swapped = await _start(_app(pool, CODAF_VALIDATION_OUTBOX_VOLUME=deploy), pool, files_api, "B")
    assert await _code(swapped.upload("diagram", "a.png", png())) == CONFLICT
    assert files_api.within(PRIVATE) == {}
    # In its own role it goes on working
    fine = await _start(_app(pool, CODAF_VALIDATION_PRIVATE_VOLUME=deploy), pool, files_api, "C")
    assert (await fine.upload("diagram", "a.png", png())).status_code == 201
    assert (await fine.rows())[0]["volume_path"].startswith(deploy + "/")
    for one in (owner, swapped, fine):
        await one.client.aclose()


# --- What is in a volume before it becomes the outbox (#445) -----------------------------------


async def _new_database(owner: Owner) -> None:
    """The app is installed again: the volumes are as they were, and the record knows nothing."""
    await owner.pool_run("TRUNCATE codaf.validations, codaf.validation_volume_roles CASCADE")
    await owner.pool_run("UPDATE codaf.validation_settings SET private_volume = NULL,"
                         " outbox_volume = NULL")


async def _approved(owner: Owner) -> None:
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})


NOT_EMPTY = (409, "outbox_not_empty")


async def test_after_a_reinstall_only_the_real_outbox_is_taken_as_one(owner: Owner) -> None:
    """With the names the app really wrote: two sent packages, one of them of a second check."""
    await owner.ready()
    await _approved(owner)
    await owner.ok("POST", "/package/send")
    await owner.ok("POST", "/cycles")
    await owner.prove()
    await _approved(owner)
    await owner.ok("POST", "/package/send")
    assert len(owner.files_api.within(OUTBOX)) == 2

    await _new_database(owner)
    new = "/Volumes/main/pf/new"
    assert await _settings(owner, new, PRIVATE) == NOT_EMPTY
    assert (await owner.client.get(f"{ROOT}/settings")).json()["outbox_volume"] is None
    assert await _settings(owner, new, OUTBOX) == (200, None)
    assert await _settings(owner, PRIVATE, OUTBOX) == (200, None)
    again = await _start(owner.app, owner.pool, owner.files_api)
    await again.ready()
    await _approved(again)
    await again.ok("POST", "/package/send")
    assert len(owner.files_api.within(OUTBOX)) == 3
    await again.client.aclose()


async def test_an_outbox_in_use_is_not_looked_through_again(owner: Owner) -> None:
    """So what somebody else puts there later, or a lost right to list it, breaks nothing."""
    await owner.ready()
    await _approved(owner)
    await owner.ok("POST", "/package/send")
    owner.files_api.files[f"{OUTBOX}/README.md"] = b"Put here by a colleague"
    owner.files_api.listing = lambda _path: httpx.Response(403)
    owner.files_api.calls.clear()
    assert await _settings(owner, PRIVATE, OUTBOX) == (200, None)
    await owner.ok("POST", "/cycles")
    await owner.prove()
    await _approved(owner)
    await owner.ok("POST", "/package/send")
    assert not any(method == "LIST" for method, _ in owner.files_api.calls)


async def test_an_outbox_that_cannot_be_looked_into_is_not_saved(
    pool: AsyncConnectionPool, files_api: FilesApi
) -> None:
    owner = await _start(_app(pool), pool, files_api)
    endless = {"contents": [], "next_page_token": "again"}
    for reply, expected in (
        (httpx.Response(403), (409, "outbox_not_listed")),
        (httpx.Response(404), (409, "outbox_not_found")),
        (httpx.Response(200, json=endless), (409, "outbox_too_full")),
        (httpx.Response(503), (503, "storage_unavailable")),
        (httpx.Response(401), (409, "sign_in_expired")),
    ):
        files_api.listing = lambda path, reply=reply: (  # type: ignore[misc]
            reply if path == OUTBOX else files_api.folder(path))
        assert await _settings(owner, PRIVATE, OUTBOX) == expected
        assert not (await owner.client.get(f"{ROOT}/settings")).json()["ready"]
    # What the record knows is refused first, without asking the workspace
    files_api.calls.clear()
    assert await _settings(owner, OUTBOX, OUTBOX) == (422, "same_volume")
    assert files_api.calls == []
    files_api.listing = None
    assert await _settings(owner, PRIVATE, OUTBOX) == (200, None)
    await owner.client.aclose()


@pytest.mark.parametrize("by", ["settings", "deploy"])
async def test_the_outbox_is_looked_at_again_before_the_first_write(
    pool: AsyncConnectionPool, files_api: FilesApi, by: str
) -> None:
    env = {"CODAF_VALIDATION_OUTBOX_VOLUME": OUTBOX} if by == "deploy" else {}
    owner = await _start(_app(pool, **env), pool, files_api)
    assert await _settings(owner, PRIVATE, OUTBOX) == (200, None)
    await owner.ready()
    await _approved(owner)
    other = f"{OUTBOX}/validations/{'a' * 32}/{'b' * 32}"
    files_api.files[other] = b"an upload of another install"
    assert await owner.refused("POST", "/package/send") == NOT_EMPTY
    assert list(files_api.within(OUTBOX)) == [other]
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT volume FROM codaf.validation_volume_roles")
        assert await cur.fetchall() == [(PRIVATE,)]  # so it is looked at next time too
    # The approval still stands: once the volume is clean, or another one is chosen, it goes out
    del files_api.files[other]
    await owner.ok("POST", "/package/send")
    assert len(files_api.within(OUTBOX)) == 1
    await owner.client.aclose()


# --- What is in a volume before it becomes the private one (#484) ------------------------------

USED = (409, "private_not_empty")
PACKAGE = f"{OUTBOX}/{'a' * 32}-{'b' * 32}.zip"


async def test_after_a_reinstall_the_old_outbox_is_not_taken_for_uploads(owner: Owner) -> None:
    """With the names the app really wrote, in both volumes."""
    await owner.ready()
    await _approved(owner)
    await owner.ok("POST", "/package/send")
    await _new_database(owner)
    new = "/Volumes/main/pf/new"
    assert await _settings(owner, OUTBOX, new) == USED
    assert not (await owner.client.get(f"{ROOT}/settings")).json()["ready"]
    assert await _settings(owner, PRIVATE, OUTBOX) == (200, None)
    again = await _start(owner.app, owner.pool, owner.files_api)
    assert (await again.upload("diagram", "a.png", png())).status_code == 201
    await again.client.aclose()


async def test_a_private_volume_that_was_chosen_before_is_not_looked_at_again(
    pool: AsyncConnectionPool, files_api: FilesApi
) -> None:
    """Before its first upload and after it: another warehouse can still be saved."""
    owner = await _start(_app(pool), pool, files_api)
    await owner.pool_run("UPDATE codaf.validation_settings SET private_volume = %s,"
                         " outbox_volume = %s", PRIVATE, OUTBOX)  # by an older version
    files_api.files[f"{PRIVATE}/README.md"] = b"Put here by a colleague"
    files_api.listing = lambda path: (
        httpx.Response(403) if path == PRIVATE else files_api.folder(path))
    assert await _settings(owner, PRIVATE, OUTBOX) == (200, None)
    assert (await owner.upload("diagram", "a.png", png())).status_code == 201
    # Another one is chosen and then the first again: it has uploads of this install
    assert await _settings(owner, "/Volumes/main/pf/new", OUTBOX) == (200, None)
    assert await _settings(owner, PRIVATE, OUTBOX) == (200, None)
    assert ("LIST", PRIVATE) not in files_api.calls
    await owner.client.aclose()


async def test_a_private_volume_that_cannot_be_looked_into_is_refused_with_a_way_on(
    pool: AsyncConnectionPool, files_api: FilesApi
) -> None:
    owner = await _start(_app(pool), pool, files_api)
    endless = {"contents": [], "next_page_token": "again"}
    for reply, expected in (
        (httpx.Response(403), (409, "private_not_listed")),
        (httpx.Response(404), (409, "private_not_found")),
        (httpx.Response(200, json=endless), (409, "private_too_full")),
        (httpx.Response(503), (503, "private_no_answer")),
        (httpx.Response(401), (409, "sign_in_expired")),
    ):
        files_api.listing = lambda path, reply=reply: (  # type: ignore[misc]
            reply if path == PRIVATE else files_api.folder(path))
        assert await _settings(owner, PRIVATE, OUTBOX) == expected
        if expected[1].startswith("private_"):
            assert "another volume" in validations.ANSWERS[expected[1]][1]
        # The way on
        assert await _settings(owner, "/Volumes/main/pf/other", OUTBOX) == (200, None)
        await _new_database(owner)
    await owner.client.aclose()


async def test_a_deploys_private_volume_is_looked_at_before_its_first_upload(
    pool: AsyncConnectionPool, files_api: FilesApi
) -> None:
    files_api.files[PACKAGE] = b"a package of the install before"
    app = _app(pool, CODAF_VALIDATION_PRIVATE_VOLUME=OUTBOX,
               CODAF_VALIDATION_OUTBOX_VOLUME="/Volumes/main/pf/new")
    owner = await _start(app, pool, files_api)
    assert await _code(owner.upload("diagram", "a.png", png())) == USED
    assert list(files_api.within(OUTBOX)) == [PACKAGE] and await owner.rows() == []
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT volume FROM codaf.validation_volume_roles")
        assert await cur.fetchall() == []  # so it is looked at next time too
    del files_api.files[PACKAGE]
    assert (await owner.upload("diagram", "a.png", png())).status_code == 201
    # From now on it has its role, and is not looked at again
    files_api.calls.clear()
    assert (await owner.upload("other", "notes.md", b"# How it works")).status_code == 201
    assert not any(method == "LIST" for method, _ in files_api.calls)
    await owner.client.aclose()


# --- What a failed send may leave behind ------------------------------------------------------


async def _failed_send(owner: Owner) -> str:
    """Approved, and the zip reached the outbox, but the answer never came back."""
    await owner.ready()
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})

    async def cut() -> None:
        raise httpx.ReadError("cut")

    owner.files_api.on_put = cut
    assert await owner.refused("POST", "/package/send") == (503, "storage_unavailable")
    owner.files_api.on_put = None
    (path,) = owner.files_api.within(OUTBOX)
    # The approval still stands, so this is what sending again puts there anyway
    assert (await owner.ok("GET", ""))["outbox_leftover"] is None
    return path


async def _time_passes(owner: Owner) -> None:
    """Long enough that no write that began before can still be on its way."""
    seconds = package.WRITE_SECONDS + package.ARRIVAL_SECONDS + 1
    await owner.pool_run(
        "UPDATE codaf.validation_packages SET written_at = written_at - make_interval(secs => %s)"
        " WHERE state = 'approved'", seconds,
    )


async def _change(owner: Owner) -> Any:
    return await owner.ok("POST", "/items/connected.docs/claim", {"words": "We do"})


async def _withdraw(owner: Owner) -> None:
    demo = next(f for f in await owner.rows() if f["kind"] == "demo" and f["state"] == "checked")
    await owner.ok("DELETE", f"/files/{demo['file_id']}")


async def _packages(owner: Owner) -> list[Any]:
    async with owner.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT state, outbox_removed_at IS NOT NULL FROM codaf.validation_packages"
            " ORDER BY created_at"
        )
        return await cur.fetchall()


async def test_withdrawing_a_file_takes_back_a_package_a_failed_send_left(owner: Owner) -> None:
    path = await _failed_send(owner)
    owner.files_api.can_delete = False
    await _withdraw(owner)  # the change itself always goes through
    assert (await owner.ok("GET", ""))["outbox_leftover"] == path
    assert await _packages(owner) == [("approved", False)]
    owner.files_api.can_delete = True
    # Removed, but the volume never answered the send, so for a while the zip could still land
    assert (await _change(owner))["outbox_leftover"] == path
    assert owner.files_api.within(OUTBOX) == {}
    await _time_passes(owner)
    assert (await _change(owner))["outbox_leftover"] is None
    assert await _packages(owner) == [("approved", True)]


async def test_a_package_left_in_an_older_outbox_is_taken_back_at_the_next_send(
    owner: Owner,
) -> None:
    await _failed_send(owner)
    assert await _settings(owner, PRIVATE, OUTBOX + "2") == (200, None)
    assert await owner.refused("POST", "/package/send") == (409, "outbox_changed")
    assert owner.files_api.within(OUTBOX) == {}
    await _time_passes(owner)
    await _change(owner)
    assert await _packages(owner) == [("approved", True)]


async def test_a_sent_package_is_never_taken_back(owner: Owner) -> None:
    """Not with the failed one before it, and not when the two have one path, as they once did."""
    failed = await _failed_send(owner)
    owner.files_api.can_delete = False
    await _change(owner)
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})
    await owner.ok("POST", "/package/send")
    assert (await owner.ok("GET", ""))["outbox_leftover"] == failed
    (path,) = set(owner.files_api.within(OUTBOX)) - {failed}
    owner.files_api.can_delete = True
    await _time_passes(owner)
    assert (await owner.ok("POST", "/cycles"))["outbox_leftover"] is None
    assert list(owner.files_api.within(OUTBOX)) == [path]
    assert await _packages(owner) == [("approved", True), ("written", False)]
    await owner.pool_run(
        "UPDATE codaf.validation_packages SET outbox_removed_at = NULL, outbox_path = %s", path
    )
    await _withdraw(owner)
    assert list(owner.files_api.within(OUTBOX)) == [path]


async def _approve(owner: Owner) -> None:
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})


async def _lose_the_lock(owner: Owner) -> dict[str, bytes]:
    """The database connection of a send dies while its zip is on its way. Returns that zip."""
    api = owner.files_api
    on_its_way = api.within(OUTBOX)
    assert len(on_its_way) == 1
    api.files = api.within(PRIVATE)  # not there yet
    await owner.pool_run(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
        " WHERE state = 'idle in transaction'"
    )
    return on_its_way


async def test_a_zip_that_lands_after_its_send_lost_the_lock_is_found_again(owner: Owner) -> None:
    await owner.ready()
    await _approve(owner)

    async def land_late() -> None:
        late = await _lose_the_lock(owner)
        await _withdraw(owner)
        owner.files_api.files |= late

    owner.files_api.on_put = land_late
    assert await owner.refused("POST", "/package/send") == (503, "database_unavailable")
    assert [(await owner.ok("GET", ""))["outbox_leftover"]] == list(owner.files_api.within(OUTBOX))
    # The volume did answer, so this write is over and one removal is enough
    assert (await _change(owner))["outbox_leftover"] is None
    assert owner.files_api.within(OUTBOX) == {}


async def test_an_old_write_that_lands_late_never_replaces_the_package_that_was_sent(
    owner: Owner,
) -> None:
    await owner.ready()
    await _approve(owner)
    api = owner.files_api

    async def send_another_meanwhile() -> None:
        api.on_put = None
        late = await _lose_the_lock(owner)
        await _change(owner)
        await _approve(owner)
        assert (await owner.ok("POST", "/package/send"))["state"] == "written"
        api.files |= late

    api.on_put = send_another_meanwhile
    await owner.call("POST", "/package/send")

    async def sent() -> tuple[str, str]:
        async with owner.pool.connection() as conn:
            cur = await conn.execute("SELECT outbox_path, zip_sha256 FROM"
                                     " codaf.validation_packages WHERE state = 'written'")
            ((path, sha256),) = await cur.fetchall()
        return path, sha256

    path, sha256 = await sent()
    assert hashlib.sha256(api.files[path]).hexdigest() == sha256
    (leftover,) = set(api.within(OUTBOX)) - {path}
    assert (await owner.ok("GET", ""))["outbox_leftover"] == leftover
    assert (await owner.ok("POST", "/cycles"))["outbox_leftover"] is None
    assert list(api.within(OUTBOX)) == [path] and await sent() == (path, sha256)


@pytest.mark.parametrize("moment", ["during the write", "after it", "while recording it"])
@pytest.mark.parametrize("lock", ["kept", "lost"])
async def test_a_send_cut_off_by_a_stop_loses_nothing(
    owner: Owner, monkeypatch: pytest.MonkeyPatch, moment: str, lock: str
) -> None:
    """A stop ends the request, and the app has no time left to note anything down. What was
    committed before the write has to be enough: to send again, and to take the zip back."""
    api, reached, real = owner.files_api, asyncio.Event(), record.mark_package_written

    async def hang() -> None:
        reached.set()
        await asyncio.Event().wait()

    async def record_and_hang(held: Any) -> None:
        await real(held)
        await hang()

    async def no_time(*args: Any, **kwargs: Any) -> None:
        raise psycopg.OperationalError("the app is gone")

    monkeypatch.setattr(record, "end_package_write", no_time)

    async def cut_off(before: Callable[[], Awaitable[Any]] | None = None) -> dict[str, bytes]:
        """Returns the zip, if the volume has not finished it yet."""
        reached.clear()
        late: dict[str, bytes] = {}
        with monkeypatch.context() as patch:
            if moment == "while recording it":
                patch.setattr(record, "mark_package_written", record_and_hang)
            else:
                patch.setattr(api, "on_put", hang)
            sending = asyncio.create_task(owner.call("POST", "/package/send"))
            async with asyncio.timeout(10):
                await reached.wait()
            assert len(api.within(OUTBOX)) == 1
            if lock == "lost":
                on_its_way = await _lose_the_lock(owner)
                if moment == "during the write":
                    late = on_its_way
                else:
                    api.files |= on_its_way
            elif moment == "during the write":
                late, api.files = api.within(OUTBOX), api.within(PRIVATE)
            if before is not None and lock == "lost":
                await before()
            sending.cancel()
            await asyncio.wait([sending])
            if before is not None and lock == "kept":
                await before()
        return late

    await owner.ready()
    await _approve(owner)
    late = await cut_off(lambda: _withdraw(owner))  # changing something takes the zip back
    assert api.within(OUTBOX) == {}
    api.files |= late  # the volume finished it although its client is gone
    assert (await owner.ok("GET", ""))["outbox_leftover"]
    await _time_passes(owner)
    assert (await _change(owner))["outbox_leftover"] is None
    assert api.within(OUTBOX) == {}

    await owner.checked("demo", "again.mp4", mp4(end=b"\0\0\0\x08free"))
    await owner.prove()
    await _approve(owner)
    late = await cut_off()
    package_now = await owner.ok("GET", "/package")
    assert (package_now["state"], package_now["written_at"]) == ("approved", None)
    assert (await owner.ok("GET", ""))["next_step"]["code"] == "send_package"
    assert (await owner.ok("POST", "/package/send"))["state"] == "written"
    api.files |= late  # the same path and the same bytes
    ((_, body),) = api.within(OUTBOX).items()
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        assert archive.testzip() is None


async def test_sending_does_not_wait_for_long_behind_another_change(
    owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    await owner.ready()
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})
    monkeypatch.setattr(record, "LOCK_SECONDS", 0.1)
    # Without the limit both would wait for this block to end, which waits for them
    async with asyncio.timeout(10), owner.pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT 1 FROM codaf.validations FOR UPDATE")
        assert await owner.refused("POST", "/package/send") == (409, "busy")
        assert await owner.refused(
            "POST", "/files", params={"kind": "other", "name": "b.pdf"}, content=pdf()
        ) == (409, "busy")
    assert owner.files_api.within(OUTBOX) == {}
    assert (await owner.ok("POST", "/package/send"))["state"] == "written"


# --- Playing back -----------------------------------------------------------------------------


async def test_a_video_can_be_seeked(owner: Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    clip = mp4()
    size = len(clip)
    at = f"/files/{await owner.checked('demo', 'demo.mp4', clip)}/content"
    whole = await owner.call("GET", at)
    assert (whole.status_code, whole.content) == (200, clip)
    assert whole.headers["content-length"] == str(size)
    assert whole.headers["accept-ranges"] == "bytes"
    for asked, start, end in (
        ("bytes=0-", 0, size), ("bytes=0-0", 0, 1), ("bytes=5-9", 5, 10),
        ("bytes=-4", size - 4, size),
        (f"bytes=3-{size * 9}", 3, size), (f"bytes=-{size * 9}", 0, size),
    ):
        part = await owner.call("GET", at, headers={"Range": asked})
        assert (part.status_code, part.content) == (206, clip[start:end]), asked
        assert part.headers["content-range"] == f"bytes {start}-{end - 1}/{size}", asked
        assert part.headers["content-type"] == "video/mp4"
    # Anything else that is not one range is answered with the whole file, as the standard allows
    for asked in ("bytes=0-1,3-4", "bytes=9-5", "bytes=-", "items=0-1", "bytes=a-b", "junk"):
        assert (await owner.call("GET", at, headers={"Range": asked})).status_code == 200, asked
    for asked in (f"bytes={size}-", "bytes=-0", "bytes=" + "9" * 5000 + "-"):
        reply = await owner.call("GET", at, headers={"Range": asked})
        assert (reply.status_code, reply.json()["detail"]["code"]) == (416, "bad_range")
        assert reply.headers["content-range"] == f"bytes */{size}"
    # A long part comes shortened, and says so
    monkeypatch.setattr(volumes, "MAX_RANGE_BYTES", 10)
    part = await owner.call("GET", at, headers={"Range": "bytes=2-"})
    assert (part.content, part.headers["content-range"]) == (clip[2:12], f"bytes 2-11/{size}")


async def test_only_a_picture_or_a_video_opens_in_the_page(owner: Owner) -> None:
    for kind, name, content, media_type, shown in (
        ("demo", "d\u00e9mo \"1\"\r\n.mp4", mp4(), "video/mp4", "inline"),
        ("diagram", "a.png", png(), "image/png", "inline"),
        ("diagram", "a.pdf", pdf(), "application/pdf", "attachment"),
        ("other", "a.md", b"<script>alert(1)</script>", "text/markdown; charset=utf-8",
         "attachment"),
    ):
        reply = await owner.call(
            "GET", f"/files/{await owner.checked(kind, name, content)}/content"
        )
        assert (reply.status_code, reply.content) == (200, content)
        assert reply.headers["content-type"] == media_type
        assert reply.headers["content-disposition"].partition(";")[0] == shown
        assert reply.headers["x-content-type-options"] == "nosniff"
        assert reply.headers["cache-control"] == "private, no-store"
        assert "script-src 'self'" in reply.headers[CSP]
    assert "filename*=UTF-8''a.md" in reply.headers["content-disposition"]


async def test_a_file_nothing_has_checked_is_not_served(owner: Owner) -> None:
    assert (await owner.upload("diagram", "a.png", png())).status_code == 201
    (row,) = await owner.rows()
    at = f"/files/{row['file_id']}/content"
    assert await owner.refused("GET", at) == (409, "file_not_checked")
    await owner.check()
    assert (await owner.call("GET", at)).status_code == 200
    await owner.ok("DELETE", f"/files/{row['file_id']}")
    assert await owner.refused("GET", at) == (409, "file_not_checked")
    assert await owner.refused("GET", "/files/other/content") == (404, "not_found")
    # A file of this owner, but asked for through another validation
    mine, other = owner.vid, await _start(owner.app, owner.pool, owner.files_api, "Other")
    assert other.vid != mine and await other.refused("GET", at) == (404, "not_found")


# --- Settings and the User-Agent --------------------------------------------------------------


async def test_volumes_set_by_the_deployment_win_and_cannot_be_changed(
    pool: AsyncConnectionPool, files_api: FilesApi
) -> None:
    deploy = "/Volumes/main/deploy/outbox"
    app = _app(pool, CODAF_VALIDATION_OUTBOX_VOLUME="/Volumes/Main/Deploy/Outbox")
    owner = await _start(app, pool, files_api)
    async with contextlib.aclosing(owner.client) as client:
        empty = (await client.get(f"{ROOT}/settings")).json()
        assert (empty["outbox_volume"], empty["set_by_deploy"], empty["ready"]) == (
            deploy, ["outbox_volume"], False,
        )
        body = {"private_volume": PRIVATE, "outbox_volume": OUTBOX, "warehouse_id": None}
        assert await _code(client.put(f"{ROOT}/settings", json=body)) == (409, "set_by_deploy")
        body["outbox_volume"] = "/Volumes/MAIN/deploy/outbox"
        saved = (await client.put(f"{ROOT}/settings", json=body)).json()
        assert (saved["private_volume"], saved["ready"]) == (PRIVATE, True)
        await owner.pool_run("UPDATE codaf.validation_settings SET outbox_volume = %s", OUTBOX)
        await owner.ready()
        sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
        await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})
        await owner.ok("POST", "/package/send")
    assert len(files_api.within(deploy)) == 1 and files_api.within(OUTBOX) == {}


async def test_the_user_agent_is_pasted_as_sent_and_the_product_is_shown(owner: Owner) -> None:
    pasted = "User-Agent:PyDatabricksSqlConnector/3.1.0 (Acme_Sync/1.2)"
    view = await owner.ok("PUT", "/user-agent", {"product": pasted})
    assert view["user_agent_product"] == "Acme_Sync"
    for bad, code in (("", "needs_user_agent"), ("python-requests/2.32", "generic_user_agent"),
                      ("AcmeSync/1.2", "user_agent_not_partner_product"),
                      ("Acme_Sync/1.2 " + "x" * 5000, "user_agent_not_partner_product"),
                      ("Acme_Sync/1 Acme_Load/2", "user_agent_several_products")):
        reply = await owner.call("PUT", "/user-agent", json={"product": bad})
        assert (reply.status_code, reply.json()["detail"]) == (
            422, {"code": code, "message": validations.USER_AGENT_HELP[code]},
        )
    assert (await owner.ok("GET", ""))["user_agent_product"] == "Acme_Sync"
