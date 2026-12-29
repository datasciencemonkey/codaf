"""The private volume's Files API client (#375), over a fake HTTP transport."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

from codaf.validation import volumes
from codaf.validation.gateway import AuthExpired, GatewayError, PermanentFailure, TemporaryFailure
from codaf.validation.record import RecordError

HOST = "https://workspace.example.com"
TOKEN = "owner-token-value"
PRIVATE = "/Volumes/main/partner/private"
PATH = f"{PRIVATE}/validations/v1/f1"
URL = f"{HOST}/api/2.0/fs/files{PATH}"


class FakeVolume(httpx.AsyncBaseTransport):
    """Keeps files by path. ``answer`` replaces the reply to every request except a DELETE.

    Not a ``MockTransport``: that one reads the whole body first, so an upload that stops half way
    would never be seen.
    """

    def __init__(self, answer: Callable[[httpx.Request], httpx.Response] | None = None) -> None:
        self.files: dict[str, bytes] = {}
        self.answer = answer
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "DELETE":
            await asyncio.sleep(0)
            return httpx.Response(204 if self.files.pop(path, None) is not None else 404)
        if request.method == "PUT":
            self.files[path] = b""  # an object that exists before its body is complete
            assert isinstance(request.stream, httpx.AsyncByteStream)
            async for chunk in request.stream:
                self.files[path] += chunk
        if self.answer is not None:
            return self.answer(request)
        if request.method == "PUT":
            return httpx.Response(204)
        content = self.files[path]
        if "range" in request.headers:
            start, end = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
            part = content[start : end + 1]
            span = f"bytes {start}-{start + len(part) - 1}/{len(content)}"
            return httpx.Response(206, content=part, headers={"Content-Range": span})
        return httpx.Response(200, content=content)

    @property
    def access(self) -> dict[str, Any]:
        return {"host": HOST, "token": TOKEN, "transport": self}

    @property
    def methods(self) -> list[str]:
        return [request.method for request in self.requests]


async def chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


async def upload(fake: FakeVolume, body: AsyncIterator[bytes], **changes: Any) -> tuple[int, str]:
    options = {"private_volume": PRIVATE, "path": PATH, "cap": 10, **fake.access, **changes}
    return await volumes.upload(body, **options)


async def download(fake: FakeVolume, path: str = PATH, cap: int = 10) -> bytes:
    return b"".join([part async for part in volumes.download(path, cap=cap, **fake.access)])


# --- paths -----------------------------------------------------------------------------------


def test_a_path_is_built_from_ids_under_the_lowercased_volume() -> None:
    assert volumes.private_path("/Volumes/Main/Partner/PRIVATE", "v1", "f1") == PATH


@pytest.mark.parametrize("bad", ["", "..", "a/b", "demo.mp4", "a?b", "a%2fb", "a\n", "é", "x" * 65])
def test_an_id_that_is_not_an_id_never_reaches_a_path(bad: str) -> None:
    for ids in ((bad, "f1"), ("v1", bad)):
        with pytest.raises(RecordError, match="bad_volume_path"):
            volumes.private_path(PRIVATE, *ids)


@pytest.mark.parametrize(
    "path",
    [
        "/Volumes/main/partner/outbox/validations/v1/f1",
        "/Volumes/main/partner/outbox/v1.zip",
        f"{PRIVATE}/v1.zip",
        f"{PRIVATE}/validations/v1/../../../outbox/f1",
        f"{PATH}/more",
        f"{PATH}?overwrite=true",
    ],
)
async def test_upload_writes_only_a_file_of_the_private_volume(path: str) -> None:
    fake = FakeVolume()
    with pytest.raises(RecordError, match="not_private_volume"):
        await upload(fake, chunks(b"x"), path=path)
    assert fake.requests == []


async def test_a_path_that_is_not_an_uploaded_file_is_never_read() -> None:
    fake = FakeVolume()
    for path in ("/Volumes/main/partner/outbox/v1.zip", f"{PRIVATE}/validations/../f1"):
        with pytest.raises(RecordError, match="bad_volume_path"):
            await download(fake, path)
        with pytest.raises(RecordError, match="bad_volume_path"):
            await volumes.read_range(path, 0, 1, **fake.access)
    assert fake.requests == []


# --- upload ----------------------------------------------------------------------------------


async def test_upload_streams_and_returns_the_size_and_hash() -> None:
    fake = FakeVolume()
    size, sha256 = await upload(fake, chunks(b"hello", b"", b"world"))
    assert (size, sha256) == (10, hashlib.sha256(b"helloworld").hexdigest())  # exactly the cap
    assert fake.files == {httpx.URL(URL).path: b"helloworld"}
    request = fake.requests[0]
    assert str(request.url) == f"{URL}?overwrite=false"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["transfer-encoding"] == "chunked"


async def test_the_cap_stops_the_stream_and_removes_the_partial_file() -> None:
    fake = FakeVolume()
    taken = []

    async def endless() -> AsyncIterator[bytes]:
        for number in range(100):
            taken.append(number)
            yield b"12345"

    with pytest.raises(PermanentFailure) as refused:
        await upload(fake, endless())
    assert fake.methods == ["PUT", "DELETE"]
    assert refused.value.code == "too_large"
    assert len(taken) == 3
    assert fake.files == {}


async def test_a_browser_that_goes_away_leaves_no_partial_file() -> None:
    fake = FakeVolume()
    waiting = asyncio.Event()

    async def stalls() -> AsyncIterator[bytes]:
        yield b"12345"
        waiting.set()
        await asyncio.sleep(60)

    task = asyncio.create_task(upload(fake, stalls()))
    await waiting.wait()
    assert list(fake.files.values()) == [b"12345"]
    while not task.done():  # the server cancels again at every await, also during the clean-up
        task.cancel()
        await asyncio.sleep(0)
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.gather(*volumes._cleanups)
    assert fake.files == {}


async def test_a_failed_removal_does_not_hide_why_the_upload_stopped() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    access = {**FakeVolume().access, "transport": httpx.MockTransport(refuse)}
    with pytest.raises(TemporaryFailure) as failed:
        await volumes.upload(chunks(b"x"), private_volume=PRIVATE, path=PATH, cap=10, **access)
    assert failed.value.code == "connection"


@pytest.mark.parametrize("answer", [httpx.Response(403), httpx.ConnectError(f"{URL} {TOKEN}")])
async def test_a_failed_removal_is_logged_without_the_path_or_the_token(
    answer: httpx.Response | Exception, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    access = {**FakeVolume().access, "transport": httpx.MockTransport(refuse)}
    with caplog.at_level(logging.WARNING), pytest.raises(GatewayError):
        await volumes.upload(chunks(b"x"), private_volume=PRIVATE, path=PATH, cap=10, **access)
    reason = "ConnectError" if isinstance(answer, Exception) else "status=403"
    assert caplog.messages == [f"partial upload not removed: {reason}"]


async def test_httpx_does_not_log_where_a_file_is(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeVolume()
    with caplog.at_level(logging.INFO):
        await upload(fake, chunks(b"helloworld"))
        await download(fake)
        await volumes.read_range(PATH, 0, 1, **fake.access)
        with pytest.raises(PermanentFailure):
            await upload(fake, chunks(b"far too long"))
        assert caplog.messages == []
        other = httpx.MockTransport(lambda request: httpx.Response(200))
        async with httpx.AsyncClient(transport=other) as client:
            await client.get(f"{HOST}/api/2.0/other")
        assert len(caplog.messages) == 1  # everyone else's requests are still logged


async def test_a_file_already_there_is_kept() -> None:
    fake = FakeVolume(lambda request: httpx.Response(409))
    with pytest.raises(PermanentFailure) as refused:
        await upload(fake, chunks(b"x"))
    assert refused.value.code == "http_409"
    assert fake.methods == ["PUT"]


# --- errors, for every call ------------------------------------------------------------------


def _raise(error: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def answer(request: httpx.Request) -> httpx.Response:
        raise error

    return answer


@pytest.mark.parametrize(
    ("answer", "error", "code"),
    [
        (lambda request: httpx.Response(401), AuthExpired, "http_401"),
        (lambda request: httpx.Response(429), TemporaryFailure, "http_429"),
        (lambda request: httpx.Response(503), TemporaryFailure, "http_503"),
        (lambda request: httpx.Response(403), PermanentFailure, "http_403"),
        (lambda request: httpx.Response(404), PermanentFailure, "http_404"),
        # Not followed: the token would go to wherever the reply points
        (
            lambda request: httpx.Response(307, headers={"Location": "https://other.example.com"}),
            PermanentFailure,
            "http_307",
        ),
        (_raise(httpx.ReadTimeout("slow")), TemporaryFailure, "timeout"),
        (_raise(httpx.RemoteProtocolError("cut")), TemporaryFailure, "connection"),
    ],
)
async def test_every_call_says_whether_to_sign_in_try_later_or_give_up(
    answer: Any, error: type[GatewayError], code: str
) -> None:
    for call in (
        lambda fake: upload(fake, chunks(b"x")),
        download,
        lambda fake: volumes.read_range(PATH, 0, 1, **fake.access),
    ):
        fake = FakeVolume(answer)
        with pytest.raises(error) as failed:
            await call(fake)
        assert failed.value.code == code
        assert TOKEN not in str(failed.value)
        assert {request.url.host for request in fake.requests} == {"workspace.example.com"}


async def test_no_request_is_sent_to_a_plain_http_host() -> None:
    fake = FakeVolume()
    with pytest.raises(PermanentFailure, match="invalid_host"):
        await upload(fake, chunks(b"x"), host="http://workspace.example.com")
    assert fake.requests == []


# --- reading back ----------------------------------------------------------------------------


async def test_download_returns_the_file_and_stops_at_the_cap() -> None:
    fake = FakeVolume()
    await upload(fake, chunks(b"helloworld"))
    assert await download(fake) == b"helloworld"
    with pytest.raises(PermanentFailure) as refused:
        await download(fake, cap=9)
    assert refused.value.code == "too_large"


async def test_a_range_is_inclusive_and_never_longer_than_one_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeVolume()
    await upload(fake, chunks(b"helloworld"))
    assert await volumes.read_range(PATH, 2, 4, **fake.access) == b"llo"
    assert await volumes.read_range(PATH, 8, 99, **fake.access) == b"ld"
    monkeypatch.setattr(volumes, "MAX_RANGE_BYTES", 4)
    assert await volumes.read_range(PATH, 0, 9, **fake.access) == b"hell"


@pytest.mark.parametrize(("start", "end"), [(-1, 4), (5, 4)])
async def test_a_range_that_makes_no_sense_is_not_sent(start: int, end: int) -> None:
    fake = FakeVolume()
    with pytest.raises(PermanentFailure, match="bad_range"):
        await volumes.read_range(PATH, start, end, **fake.access)
    assert fake.requests == []


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, content=b"helloworld"),  # the whole file, from byte 0
        httpx.Response(206, content=b"he", headers={"Content-Range": "bytes 0-1/10"}),
        httpx.Response(206, content=b"lloworld", headers={"Content-Range": "bytes 2-9/10"}),
        httpx.Response(206, content=b"llo"),
    ],
)
async def test_bytes_from_another_place_are_not_served_as_the_range(reply: httpx.Response) -> None:
    with pytest.raises(PermanentFailure, match="bad_range_reply"):
        await volumes.read_range(PATH, 2, 4, **FakeVolume(lambda request: reply).access)


# --- what a volume holds before it becomes the outbox (#445) -----------------------------------

OUTBOX = "/Volumes/main/partner/outbox"
A, B = "0a" * 16, "f9" * 16


def entry(name: str, is_directory: bool | None = False) -> dict[str, Any]:
    kind = {} if is_directory is None else {"is_directory": is_directory}
    return {"path": f"{OUTBOX}/{name}", "name": name, **kind}


PACKAGES = [entry(f"{A}-{B}.zip"), entry(f"{B}-{A}.zip", None), entry(f"{A}.zip")]


async def look(reply: Callable[[httpx.Request], httpx.Response]) -> FakeVolume:
    fake = FakeVolume(reply)
    await volumes.check_outbox("/Volumes/Main/partner/outbox", **fake.access)
    return fake


async def looked(status: int = 200, **reply: Any) -> str:
    """How the volume was refused, or "accepted"."""
    try:
        fake = await look(lambda _: httpx.Response(status, **reply))
    except (RecordError, GatewayError) as error:
        assert "Volumes" not in repr(error) and TOKEN not in repr(error)
        return error.code
    (request,) = fake.requests
    assert request.method == "GET"
    assert request.url.path == f"/api/2.0/fs/directories{OUTBOX}"
    return "accepted"


async def test_only_an_empty_volume_or_one_with_only_packages_can_be_the_outbox() -> None:
    assert await looked(json={}) == await looked(json={"contents": []}) == "accepted"
    assert await looked(json={"contents": PACKAGES}) == "accepted"


@pytest.mark.parametrize("other", [
    entry("validations", True), entry("report.pdf"), entry(f"{A}-{B}.zip", True),
    entry(f"{A}-{B}.zip.txt"), entry(f"{A}-{B}.ZIP"), entry(f"{A[:-1]}-{B}.zip"),
    entry(f"copy {A}-{B}.zip"), entry(f"{A}-{B}.zip\n"), entry("backup.zip"), entry(A), entry(""),
    {"name": f"{A}.zip"}, {"path": 5}, f"{OUTBOX}/{A}.zip", None,
], ids=str)
async def test_anything_else_in_the_volume_refuses_it(other: Any) -> None:
    assert await looked(json={"contents": [*PACKAGES, other]}) == "outbox_not_empty"


@pytest.mark.parametrize(("status", "reply", "code"), [
    (403, {}, "outbox_not_listed"), (400, {}, "outbox_not_listed"), (302, {}, "outbox_not_listed"),
    (404, {}, "outbox_not_found"), (401, {}, "http_401"), (429, {}, "http_429"),
    (503, {}, "http_503"), (200, {"content": b"<html>"}, "outbox_not_listed"),
    (200, {"json": []}, "outbox_not_listed"),
    (200, {"json": {"contents": {}}}, "outbox_not_listed"),
    (200, {"json": {"contents": None}}, "outbox_not_listed"),
    (200, {"json": {"next_page_token": 5}}, "outbox_not_listed"),
    (200, {"content": b"[" * 100_000}, "outbox_not_listed"),
])
async def test_a_volume_that_cannot_be_listed_is_refused(
    status: int, reply: dict[str, Any], code: str
) -> None:
    assert await looked(status, **reply) == code


async def test_every_page_is_looked_at_and_the_first_other_file_ends_it() -> None:
    pages = {"": (PACKAGES, "p2"), "p2": ([], "p3"), "p3": (PACKAGES, "")}

    def reply(request: httpx.Request) -> httpx.Response:
        entries, more = pages[request.url.params.get("page_token", "")]
        return httpx.Response(200, json={"contents": entries, "next_page_token": more})

    assert len((await look(reply)).requests) == 3
    pages["p3"] = ([entry("notes.md")], "p4")  # there is no p4 to ask for
    with pytest.raises(RecordError, match="outbox_not_empty"):
        await look(reply)


async def test_a_volume_with_very_many_files_takes_bounded_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = 0

    def endless(_: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        assert asked <= 2 * volumes.MAX_LIST_PAGES
        return httpx.Response(200, json={"contents": PACKAGES, "next_page_token": "again"})

    with pytest.raises(RecordError, match="outbox_too_full"):
        await look(endless)
    assert asked == volumes.MAX_LIST_PAGES
    full = {"contents": [entry("x" * 255 + ".zip")] * volumes.LIST_PAGE}
    assert len(httpx.Response(200, json=full).content) < volumes.MAX_LIST_BYTES
    monkeypatch.setattr(volumes, "MAX_LIST_BYTES", 100)
    assert await looked(json={"contents": PACKAGES}) == "outbox_not_listed"


async def test_a_listing_that_never_ends_is_given_up_on(monkeypatch: pytest.MonkeyPatch) -> None:
    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(5)
            return httpx.Response(200, json={})

    monkeypatch.setattr(volumes, "LIST_SECONDS", 0.05)
    with pytest.raises(TemporaryFailure, match="timeout"):
        await volumes.check_outbox(OUTBOX, host=HOST, token=TOKEN, transport=Slow())


async def test_looking_at_a_volume_logs_no_path(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        assert await looked(json={}) == "accepted"
    assert "Volumes" not in caplog.text


# --- what a volume holds before it becomes the private one (#484) ------------------------------


def upload_entry(name: str, is_directory: bool | None = True) -> dict[str, Any]:
    """As a workspace lists it: the path of a folder ends with a slash (seen 2026-12-29)."""
    kind = {} if is_directory is None else {"is_directory": is_directory}
    return {"path": f"{PRIVATE}/{name}" + "/" * bool(is_directory), "name": name, **kind}


OURS = upload_entry("validations")


async def private_looked(reply: Callable[[httpx.Request], httpx.Response]) -> str:
    fake = FakeVolume(reply)
    try:
        await volumes.check_private(PRIVATE, **fake.access)
    except (RecordError, GatewayError) as error:
        assert "Volumes" not in repr(error) and TOKEN not in repr(error)
        return error.code
    return "accepted"


async def test_only_an_empty_volume_or_one_with_the_apps_folder_can_be_private() -> None:
    for page in ({}, {"contents": []}, {"contents": [OURS]},
                 {"contents": [{**OURS, "path": OURS["path"].rstrip("/")}]}):
        assert await private_looked(lambda _, page=page: httpx.Response(200, json=page)) == (
            "accepted")


@pytest.mark.parametrize("other", [
    entry(f"{A}-{B}.zip"), entry(f"{A}.zip"), upload_entry("report.pdf", False),
    upload_entry("validations", False), upload_entry("validations", None),
    upload_entry("Validations"), upload_entry("validations2"), upload_entry("other"),
    {"is_directory": True}, {"path": "/", "is_directory": True}, None,
], ids=str)
async def test_anything_beside_the_apps_folder_refuses_a_private_volume(other: Any) -> None:
    pages = {"": ([OURS], "p2"), "p2": ([other], "p3")}  # there is no p3 to ask for

    def reply(request: httpx.Request) -> httpx.Response:
        entries, more = pages[request.url.params.get("page_token", "")]
        return httpx.Response(200, json={"contents": entries, "next_page_token": more})

    assert await private_looked(reply) == "private_not_empty"


@pytest.mark.parametrize(("status", "reply", "code"), [
    (403, {}, "private_not_listed"), (404, {}, "private_not_found"), (401, {}, "http_401"),
    (503, {}, "private_no_answer"), (429, {}, "private_no_answer"),
    (200, {"content": b"<html>"}, "private_not_listed"),
    # Pages that never end, with nothing in them that is wrong
    (200, {"json": {"next_page_token": "again"}}, "private_too_full"),
])
async def test_a_private_volume_that_cannot_be_listed_is_refused(
    status: int, reply: dict[str, Any], code: str
) -> None:
    assert await private_looked(lambda _: httpx.Response(status, **reply)) == code


async def test_a_private_volume_that_is_slow_or_gone_has_its_own_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(5)
            return httpx.Response(200, json={})

    def gone(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    assert await private_looked(gone) == "private_no_answer"
    monkeypatch.setattr(volumes, "LIST_SECONDS", 0.05)
    with pytest.raises(RecordError, match="private_no_answer"):
        await volumes.check_private(PRIVATE, host=HOST, token=TOKEN, transport=Slow())
