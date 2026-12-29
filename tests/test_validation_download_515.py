"""The partner downloads the package that was sent, and nothing else (#515).

The whole app over the fake volumes of ``test_validation_file_routes_w7.py``. That another owner's
validation is ``not_found`` here too is held by ``OF_ONE`` in ``test_validation_api_w6.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

from codaf.api import validations
from codaf.validation import package, record
from test_validation_file_routes_w7 import (  # noqa: F401 - fixtures
    OUTBOX,
    TOKEN,
    Owner,
    _failed_send,
    _start,
    files_api,
    owner,
    pool,
)

CONTENT = "/package/content"


async def _send(owner: Owner, *, again: bool = False) -> tuple[str, bytes]:  # noqa: F811
    """Sends the package of the open check. Its path and its bytes. ``again``: a try left a zip."""
    before = set() if again else set(owner.files_api.within(OUTBOX))
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    await owner.ok("POST", "/package/approve", {"manifest_sha256": sha256})
    await owner.ok("POST", "/package/send")
    ((path, content),) = (
        (p, c) for p, c in owner.files_api.within(OUTBOX).items() if p not in before
    )
    return path, content


async def _download(owner: Owner, sha256: str) -> httpx.Response:  # noqa: F811
    return await owner.call("GET", CONTENT, params={"sha256": sha256})


async def _refused(owner: Owner, sha256: str) -> tuple[int, str]:  # noqa: F811
    return await owner.refused("GET", CONTENT, params={"sha256": sha256})


def _audits(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    lines = [r.getMessage() for r in caplog.records if "audit_event" in r.getMessage()]
    return [a for a in map(json.loads, lines) if "download" in a["audit_event"]]


@pytest.fixture(autouse=True)
def nothing_left_running() -> Any:
    yield
    assert validations._downloads == 0  # each one gave its place back, however it ended


async def test_the_partner_gets_the_bytes_that_were_approved_and_sent(
    owner: Owner, tmp_path: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    await owner.ready()
    assert (await owner.ok("GET", ""))["package_sha256"] is None
    path, content = await _send(owner)
    sha256 = (await owner.ok("GET", ""))["package_sha256"]
    assert sha256 == hashlib.sha256(content).hexdigest()
    assert (await owner.ok("GET", "/package"))["package_sha256"] == sha256

    caplog.set_level(logging.INFO)
    reply = await _download(owner, sha256)
    assert (reply.status_code, reply.content) == (200, content)
    assert reply.headers["content-disposition"] == 'attachment; filename="validation-package.zip"'
    assert reply.headers["content-type"] == "application/zip"
    assert reply.headers["content-length"] == str(len(content))
    assert reply.headers["cache-control"] == "private, no-store"
    assert reply.headers["x-content-type-options"] == "nosniff"
    (audit,) = _audits(caplog)
    assert audit["audit_event"] == "validation_package_download"
    assert set(audit["details"]) == {"validation_id", "package_id"}
    for private in (OUTBOX, TOKEN, "Sync", "demo.mp4", "It copies tables"):
        assert private not in caplog.text

    # What the message tells the engineer to run gives this fingerprint, on a file saved as named
    (tmp_path / "validation-package.zip").write_bytes(reply.content)
    for command in (["sha256sum"], ["shasum", "-a", "256"]):
        said = subprocess.run(  # noqa: S603 - fixed words
            [*command, "validation-package.zip"], cwd=tmp_path, capture_output=True, text=True,
            check=True,
        ).stdout
        assert said == f"{sha256}  validation-package.zip\n"


async def test_a_file_that_is_not_the_approved_one_never_reaches_the_browser(
    owner: Owner, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await owner.ready()
    path, content = await _send(owner)
    sha256 = hashlib.sha256(content).hexdigest()
    caplog.set_level(logging.INFO)
    # One other byte at the very end, a shorter one, and one with more behind it
    for changed in (content[:-1] + b"\x01", content[:-1], content + b"\x00", b""):
        owner.files_api.files[path] = changed
        assert await _refused(owner, sha256) == (409, "package_altered")
    assert {a["audit_event"] for a in _audits(caplog)} == {"validation_package_download_refused"}
    # No more than a package can have is ever kept
    owner.files_api.files[path] = content
    with monkeypatch.context() as less:
        less.setattr(package, "MAX_ZIP_BYTES", len(content) - 1)
        assert await _refused(owner, sha256) == (409, "package_altered")
    del owner.files_api.files[path]
    assert await _refused(owner, sha256) == (409, "package_gone")


async def test_only_a_package_that_was_sent_and_is_on_the_screen(owner: Owner) -> None:  # noqa: F811
    nothing = "0" * 64
    assert await _refused(owner, nothing) == (409, "nothing_to_download")
    failed = await _failed_send(owner)  # approved, and its zip is in the outbox, but not as sent
    assert failed in owner.files_api.files
    ((zip_sha256,),) = await _rows(owner, "SELECT zip_sha256 FROM codaf.validation_packages")
    assert zip_sha256 and await _refused(owner, zip_sha256) == (409, "nothing_to_download")

    _, first = await _send(owner, again=True)
    first_sha256 = hashlib.sha256(first).hexdigest()
    owner.files_api.calls.clear()
    assert await _refused(owner, nothing) == (409, "not_the_last_sent")
    for odd in ("", "x", first_sha256.upper(), f"../{first_sha256}"):
        assert await _refused(owner, odd) == (422, "invalid_request")
    assert await owner.refused("GET", CONTENT) == (422, "invalid_request")
    # The fingerprint of one validation opens nothing in another
    other = await _start(owner.app, owner.pool, owner.files_api, "Other")
    assert await _refused(other, first_sha256) == (409, "nothing_to_download")
    assert owner.files_api.calls == []  # none of these asked the volume for anything

    # A new check: its page has no package yet, and then another one
    await owner.ok("POST", "/cycles")
    assert await _refused(owner, first_sha256) == (409, "nothing_to_download")
    await owner.ok("PUT", "/expectations", {"text": "It copies tables and views."})
    await owner.prove()
    _, second = await _send(owner)
    assert await _refused(owner, first_sha256) == (409, "not_the_last_sent")
    assert (await _download(owner, hashlib.sha256(second).hexdigest())).content == second


async def test_the_yearly_check_offers_only_its_own_package(owner: Owner) -> None:  # noqa: F811
    """After the date (#531) nothing says that the earlier package can be downloaded, and after the
    next send the page is about the new one, which nobody was told about yet."""
    await owner.ready()
    _, first = await _send(owner)
    await owner.ok("PUT", "/told", {"check": 1, "told": True})
    await _rows(owner, "UPDATE codaf.validations SET next_check_at = NOW() RETURNING 1")
    assert await record.open_renewal(owner.pool, owner.vid)
    page = await owner.ok("GET", "")
    assert (page["package_path"], page["package_sha256"], page["sent_at"]) == (None, None, None)
    assert page["next_step"]["code"] == "upload_demo" and page["last_sent_check"] == 1
    assert await _refused(owner, hashlib.sha256(first).hexdigest()) == (409, "nothing_to_download")
    await owner.ready()
    _, second = await _send(owner)
    page = await owner.ok("GET", "")
    sha256 = hashlib.sha256(second).hexdigest()
    assert (page["package_sha256"], page["told_databricks_at"]) == (sha256, None)
    assert page["next_step"]["code"] == "wait_for_databricks"
    assert "Tell your Databricks partner contact" in page["next_step"]["text"]
    assert (await _download(owner, sha256)).content == second


async def _rows(owner: Owner, query: str) -> list[Any]:  # noqa: F811
    async with owner.pool.connection() as conn:
        return await (await conn.execute(query)).fetchall()  # type: ignore[arg-type]


async def test_a_volume_that_does_not_answer_says_so(owner: Owner) -> None:  # noqa: F811
    await owner.ready()
    _, content = await _send(owner)
    sha256 = hashlib.sha256(content).hexdigest()
    for status, said in ((401, (409, "sign_in_expired")), (403, (409, "storage_no_access")),
                         (503, (503, "storage_unavailable")), (302, (500, "storage_refused"))):
        owner.files_api.answer = status
        assert await _refused(owner, sha256) == said
    owner.files_api.answer = None
    owner.client.headers.pop("X-Forwarded-Access-Token")
    assert await _refused(owner, sha256) == (409, "sign_in_expired")


async def test_few_downloads_at_once_and_each_gives_its_place_back(
    owner: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await owner.ready()
    _, content = await _send(owner)
    sha256 = hashlib.sha256(content).hexdigest()
    going, read, started = asyncio.Event(), package.read_sent, []

    async def slowly(*args: Any, **given: Any) -> Any:
        started.append(1)
        await going.wait()
        return await read(*args, **given)

    monkeypatch.setattr(package, "read_sent", slowly)
    held = [asyncio.create_task(_download(owner, sha256)) for _ in range(2)]
    async with asyncio.timeout(10):
        while len(started) < 2:
            await asyncio.sleep(0.01)
    assert await _refused(owner, sha256) == (409, "download_busy")
    held.pop().cancel()  # the app stops, or the request does
    going.set()
    assert (await held[0]).content == content
    async with asyncio.timeout(10):
        while validations._downloads:
            await asyncio.sleep(0.01)
    assert (await _download(owner, sha256)).content == content


async def _raw(owner: Owner, sha256: str, receive: Any, send: Any) -> None:  # noqa: F811
    """As the server calls the app, for what an HTTP client cannot do."""
    at = f"/api/validations/{owner.vid}{CONTENT}"
    async with asyncio.timeout(20):
        await owner.app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
            "scheme": "http", "path": at, "raw_path": at.encode(), "root_path": "",
            "query_string": f"sha256={sha256}".encode(), "client": ("127.0.0.1", 1),
            "server": ("localhost", 8000),
            "headers": [(k.lower().encode(), v.encode()) for k, v in owner.client.headers.items()],
        }, receive, send)


async def test_a_browser_that_leaves_during_the_check_gives_its_place_back(
    owner: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await owner.ready()
    _, content = await _send(owner)
    stopped: list[str] = []

    async def never(*_: Any, **__: Any) -> Any:
        try:
            await asyncio.sleep(3600)
        finally:
            stopped.append("read")

    monkeypatch.setattr(package, "read_sent", never)
    messages = [{"type": "http.disconnect"}, {"type": "http.request", "more_body": False}]

    async def receive() -> Any:
        return messages.pop() if len(messages) > 1 else messages[0]

    async def send(_: Any) -> None: ...

    await _raw(owner, hashlib.sha256(content).hexdigest(), receive, send)
    assert stopped == ["read"] and validations._downloads == 0


async def test_a_full_disk_has_words(
    owner: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """/dev/full refuses each write as a full disk does. A small file fails only when the buffer
    is written out, and closing it fails once more."""
    await owner.ready()
    _, content = await _send(owner)
    sha256 = hashlib.sha256(content).hexdigest()
    with monkeypatch.context() as full:
        full.setattr(package.tempfile, "TemporaryFile", lambda: open("/dev/full", "r+b"))
        full.setattr(package, "WRITE_CHUNK_BYTES", 100)
        assert await _refused(owner, sha256) == (503, "copy_not_stored")

        def no_file() -> Any:
            raise OSError(28, "No space left on device")

        full.setattr(package.tempfile, "TemporaryFile", no_file)
        assert await _refused(owner, sha256) == (503, "copy_not_stored")
    assert (await _download(owner, sha256)).content == content


@pytest.mark.parametrize("path", [
    "/Volumes/main/pf/outbox/folder/a.zip", "/Volumes/main/pf/outbox/a.txt",
])
async def test_a_path_that_is_no_package_is_refused_in_words_about_a_download(
    owner: Owner, path: str  # noqa: F811
) -> None:
    await owner.ready()
    _, content = await _send(owner)
    await owner.pool_run("UPDATE codaf.validation_packages SET outbox_path = %s", path)
    owner.files_api.calls.clear()
    assert await _refused(owner, hashlib.sha256(content).hexdigest()) == (409, "not_a_package")
    assert owner.files_api.calls == []


async def test_a_browser_that_stops_reading_does_not_hold_its_place_for_ever(
    owner: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await owner.ready()
    _, content = await _send(owner)
    monkeypatch.setattr(validations, "DOWNLOAD_SECONDS", 0.05)
    sent: list[Any] = []
    asked = [{"type": "http.request", "body": b"", "more_body": False}]

    async def send(message: Any) -> None:
        sent.append(message)
        if message["type"] == "http.response.body":
            await asyncio.sleep(3600)

    async def receive() -> Any:
        if asked:
            return asked.pop()
        await asyncio.sleep(3600)

    await _raw(owner, hashlib.sha256(content).hexdigest(), receive, send)
    assert sent[0]["status"] == 200
