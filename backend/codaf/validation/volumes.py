"""The owner's private volume, through the Files API (#375).

Every file a partner gives lands here first. Nothing in this module touches the app's disk, and
nothing in it can write to the outbox: ``upload`` takes the private volume and refuses any path
that is not one of its uploaded files. The caller runs ``record.check_volume_roles`` first, which
is what makes that volume the private one. The outbox has one writer, in ``package.py``.

Failures use the error classes of ``gateway.py``: sign in again, try later, or give up. Neither a
path nor the token is ever logged or put in an error; ``httpx`` logs every URL, so its lines about
these requests are dropped.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterator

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
_cleanups: set[asyncio.Task[None]] = set()  # the event loop keeps only weak references


def _not_about_a_volume(record: logging.LogRecord) -> bool:
    return f"{_FILES_API}/Volumes/" not in record.getMessage()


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
