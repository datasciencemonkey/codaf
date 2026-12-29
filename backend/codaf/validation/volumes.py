"""The owner's private volume, through the Files API (#375).

Every file a partner gives lands here first. Nothing in this module touches the app's disk, and
nothing in it can write to the outbox: ``upload`` takes the private volume and refuses any path
that is not one of its uploaded files. The caller runs ``record.check_volume_roles`` first, which
is what makes that volume the private one. The outbox has one writer, in ``package.py``;
``check_outbox`` and ``check_private`` only list what is in a volume.

Failures use the error classes of ``gateway.py``: sign in again, try later, or give up. Neither a
path nor the token is ever logged or put in an error; ``httpx`` logs every URL, so its lines about
these requests are dropped.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from typing import Literal

import httpx

from codaf.validation.gateway import (
    AuthExpired,
    GatewayError,
    PermanentFailure,
    TemporaryFailure,
    _check_access,
)
from codaf.validation.record import RecordError, parse_volume

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 60.0  # for each wait on the network, not for the whole file
# The most ``read_range`` holds in memory. A player asks for the next part by itself.
MAX_RANGE_BYTES = 2 * 1024 * 1024

_ID = r"[A-Za-z0-9_-]{1,64}"
_FILE_RE = re.compile(rf"(/Volumes/[^/]+/[^/]+/[^/]+)/validations/{_ID}/{_ID}")
_FILES_API = "/api/2.0/fs/files"
_FOLDERS_API = "/api/2.0/fs/directories"
# Every name the app gives a package: <cycle>-<package>.zip, and once <cycle>.zip
_PACKAGE_RE = re.compile(r"[0-9a-f]{32}(?:-[0-9a-f]{32})?\.zip")
# For looking through a volume before it gets its role. One in use is never looked through.
LIST_PAGE, MAX_LIST_PAGES, MAX_LIST_BYTES, LIST_SECONDS = 1000, 20, 2 * 1024 * 1024, 30.0
_cleanups: set[asyncio.Task[None]] = set()  # the event loop keeps only weak references


def _not_about_a_volume(record: logging.LogRecord) -> bool:
    line = record.getMessage()
    return f"{_FILES_API}/Volumes/" not in line and f"{_FOLDERS_API}/Volumes/" not in line


logging.getLogger("httpx").addFilter(_not_about_a_volume)


def private_path(volume: str, validation_id: str, file_id: str) -> str:
    """Where an upload is stored. Built from ids only, never from the partner's file name."""
    path = f"{parse_volume(volume)}/validations/{validation_id}/{file_id}"
    _volume_of(path)
    return path


def check_access(host: str, token: str) -> None:
    """What every call here checks first: a workspace, and a token that could be one."""
    _check_access(host, token)


async def upload(
    chunks: AsyncIterator[bytes],
    *,
    private_volume: str,
    path: str,
    cap: int,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, str]:
    """Stream ``chunks`` to a new file and return its size and SHA-256.

    Over ``cap`` bytes it stops with ``too_large``. Whatever ends it early, a partial file is
    removed. A file that is already there is never replaced (``http_409``), but give every upload a
    new file id: another failure on a path in use would remove what is there.
    """
    try:
        volume = _volume_of(path)
    except RecordError:
        raise RecordError("not_private_volume") from None
    if volume != parse_volume(private_volume):
        raise RecordError("not_private_volume")
    _check_access(host, token)
    size, digest = 0, hashlib.sha256()

    async def counted() -> AsyncIterator[bytes]:
        nonlocal size
        async for chunk in chunks:
            size += len(chunk)
            if size > cap:
                raise PermanentFailure("too_large")
            digest.update(chunk)
            yield chunk

    try:
        async with _client(token, transport) as client:
            try:
                response = await client.put(
                    _url(host, path), params={"overwrite": "false"}, content=counted()
                )
            except httpx.HTTPError as error:
                raise _failure(error) from None
        _check_status(response, 200, 201, 204)
    except BaseException as error:
        if not (isinstance(error, GatewayError) and error.code == "http_409"):
            # Shielded: when the browser goes away this task is cancelled at every await
            task = asyncio.create_task(remove(path, host=host, token=token, transport=transport))
            _cleanups.add(task)
            task.add_done_callback(_cleanups.discard)
            await asyncio.shield(task)
        raise
    return size, digest.hexdigest()


async def download(
    path: str,
    *,
    cap: int,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncGenerator[bytes, None]:
    """Yield an uploaded file's bytes, or raise ``too_large`` once there are more than ``cap``."""
    _volume_of(path)
    _check_access(host, token)
    size = 0
    try:
        async with (
            _client(token, transport) as client,
            client.stream("GET", _url(host, path)) as response,
        ):
            _check_status(response, 200)
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > cap:
                    raise PermanentFailure("too_large")
                yield chunk
    except httpx.HTTPError as error:
        raise _failure(error) from None


async def read_range(
    path: str,
    start: int,
    end: int,
    *,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bytes:
    """Bytes ``start`` to ``end``, both included, for playback.

    The answer can be shorter than asked: it stops at the end of the file and after
    ``MAX_RANGE_BYTES``. A caller states the range it really returns.
    """
    _volume_of(path)
    if not 0 <= start <= end:
        raise PermanentFailure("bad_range")
    _check_access(host, token)
    wanted = min(end - start + 1, MAX_RANGE_BYTES)
    received = bytearray()
    try:
        async with (
            _client(token, transport) as client,
            client.stream(
                "GET",
                _url(host, path),
                headers={"Range": f"bytes={start}-{start + wanted - 1}"},
            ) as response,
        ):
            _check_status(response, 200, 206)
            if response.status_code == 206:
                async for chunk in response.aiter_bytes():
                    received += chunk
                    if len(received) > wanted:
                        break
            span = response.headers.get("Content-Range", "")
    except httpx.HTTPError as error:
        raise _failure(error) from None
    sent = f"bytes {start}-{start + len(received) - 1}/"
    if not 0 < len(received) <= wanted or not span.startswith(sent):
        raise PermanentFailure("bad_range_reply")
    return bytes(received)


async def remove(
    path: str, *, host: str, token: str, transport: httpx.AsyncBaseTransport | None = None
) -> None:
    """Take back an upload that will have no row in the record. Never one that has.

    Best effort, because it runs while another error is on its way to the caller.
    """
    _volume_of(path)
    try:
        async with _client(token, transport) as client:
            status = (await client.delete(_url(host, path))).status_code
    except httpx.HTTPError as error:
        logger.warning("partial upload not removed: %s", type(error).__name__)
        return
    if status not in (200, 204, 404):
        logger.warning("partial upload not removed: status=%d", status)


async def check_outbox(
    volume: str, *, host: str, token: str, transport: httpx.AsyncBaseTransport | None = None
) -> None:
    """Refuse a volume as the outbox unless it is empty or holds nothing but packages (#445).

    The record forgets which volume was private when an install gets a new database, but the
    volume still shows it: uploads are in its folder ``validations``. The first entry that is not
    a package ends the search, and so does the ``MAX_LIST_PAGES``th page. What cannot be listed is
    refused; only a temporary problem or an expired sign-in keeps its own error.
    """
    await _look("outbox", _is_package, volume, host, token, transport)


async def check_private(
    volume: str, *, host: str, token: str, transport: httpx.AsyncBaseTransport | None = None
) -> None:
    """Refuse a volume for uploads unless it is empty or holds only the app's own folder (#484).

    With a new database the old outbox looks unused, and it may be shared: an upload there would
    be read before it was checked. A volume that does not answer has its own refusal, so that the
    owner can choose another one instead of trying for ever.
    """
    try:
        await _look("private", _is_uploads, volume, host, token, transport)
    except TemporaryFailure:
        raise RecordError("private_no_answer") from None


async def _look(
    role: Literal["outbox", "private"], fits: Callable[[object], bool], volume: str,
    host: str, token: str, transport: httpx.AsyncBaseTransport | None,
) -> None:
    """Refuse a volume, by the name of its role, if its top folder has any other entry."""
    url = f"{host.rstrip('/')}{_FOLDERS_API}{parse_volume(volume)}"
    _check_access(host, token)
    params = {"page_size": str(LIST_PAGE)}
    try:
        async with asyncio.timeout(LIST_SECONDS), _client(token, transport) as client:
            for _ in range(MAX_LIST_PAGES):
                entries, more = await _list(client, url, params, role)
                if not all(fits(entry) for entry in entries):
                    raise RecordError(f"{role}_not_empty")
                if not more:
                    return
                params["page_token"] = more
    except httpx.HTTPError as error:
        raise _failure(error) from None
    except TimeoutError:
        raise TemporaryFailure("timeout") from None
    raise RecordError(f"{role}_too_full")


async def _list(
    client: httpx.AsyncClient, url: str, params: dict[str, str], role: str
) -> tuple[list[object], str]:
    """One page of a folder, and the token of the next one, or ""."""
    async with client.stream("GET", url, params=params) as response:
        try:
            _check_status(response, 200)
        except PermanentFailure as error:
            missing = error.code == "http_404"
            raise RecordError(f"{role}_not_{'found' if missing else 'listed'}") from None
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > MAX_LIST_BYTES:
                raise RecordError(f"{role}_not_listed")
    try:
        page = json.loads(body)
        entries, more = page.get("contents", []), page.get("next_page_token") or ""
    except (ValueError, AttributeError, RecursionError):
        raise RecordError(f"{role}_not_listed") from None
    if not isinstance(entries, list) or not isinstance(more, str):
        raise RecordError(f"{role}_not_listed")
    return entries, more


def _is_package(entry: object) -> bool:
    path = entry.get("path") if isinstance(entry, dict) else None
    return (
        isinstance(entry, dict)
        and isinstance(path, str)
        and entry.get("is_directory") in (None, False)
        and _PACKAGE_RE.fullmatch(path.rpartition("/")[2]) is not None
    )


def _is_uploads(entry: object) -> bool:
    """The folder that ``private_path`` puts everything in. Its path is listed with a "/" at the
    end, and a folder is always listed as one."""
    path = entry.get("path") if isinstance(entry, dict) else None
    return (
        isinstance(entry, dict)
        and isinstance(path, str)
        and entry.get("is_directory") is True
        and path.removesuffix("/").rpartition("/")[2] == "validations"
    )


def _volume_of(path: str) -> str:
    match = _FILE_RE.fullmatch(path)
    if match is None:
        raise RecordError("bad_volume_path")
    return parse_volume(match.group(1))


def _client(token: str, transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport,
        timeout=TIMEOUT_SECONDS,
        follow_redirects=False,
        # identity: sizes, hashes and ranges are about the stored bytes
        headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
    )


def _url(host: str, path: str) -> str:
    return f"{host.rstrip('/')}{_FILES_API}{path}"


def _check_status(response: httpx.Response, *expected: int) -> None:
    status = response.status_code
    if status in expected:
        return
    code = f"http_{status}"
    if status == 401:
        raise AuthExpired(code)
    if status in (408, 429) or status >= 500:
        raise TemporaryFailure(code)
    raise PermanentFailure(code)


def _failure(error: httpx.HTTPError) -> TemporaryFailure:
    timed_out = isinstance(error, httpx.TimeoutException)
    return TemporaryFailure("timeout" if timed_out else "connection")
