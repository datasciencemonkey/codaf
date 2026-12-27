"""The one upload route that may take a large body (#375), and the page's media policy.

``POST /api/validations/{id}/files`` skips the 1 MiB buffer in ``TrustBoundaryMiddleware``. These
tests drive the middleware with raw ASGI messages, so they can count every read of the body.
"""

from __future__ import annotations

import tracemalloc
from collections.abc import Iterable
from typing import Any

import pytest
from fastapi import FastAPI, Request
from starlette.requests import ClientDisconnect
from starlette.types import Message

from codaf.api import validations
from codaf.auth import middleware
from codaf.auth.middleware import (
    UPLOAD_CEILING_BYTES,
    TrustBoundaryMiddleware,
    build_csp_header,
    issue_csrf_token,
)
from codaf.config import load_settings
from codaf.observability import register_error_handlers

HOST = "codaf.cloud.databricksapps.com"
OWNER = "owner-42"
SETTINGS = load_settings(
    {
        "CODAF_DEV_MODE": "false",
        "CODAF_OWNER_USER": OWNER,
        "CODAF_APP_HOST": HOST,
        "CODAF_CSRF_SECRET": "secret-for-tests-only-32-bytes!!",
    }
)
UPLOAD = "/api/validations/val_1/files"
GOOD = {
    "x-forwarded-user": OWNER,
    "x-forwarded-access-token": "good",
    "origin": f"https://{HOST}",
    "x-codaf-csrf": issue_csrf_token(SETTINGS.csrf_secret, OWNER),
}
MIB = b"a" * 1_048_576
LARGEST_KIND = 100_000_000  # repo_bundle, the largest cap


async def _jwks(token: str) -> dict[str, Any] | None:
    return {"sub": OWNER} if token == "good" else None


class Client:
    """One request. ``reads`` counts how often the app asked for a piece of the body."""

    def __init__(self, chunks: Iterable[bytes] = (), *, then_disconnect: bool = False) -> None:
        self._chunks = iter(chunks)
        self._then_disconnect = then_disconnect
        self.reads = 0
        self.sent: list[Message] = []
        self.seen: dict[str, Any] = {}  # what the route saw

    async def receive(self) -> Message:
        self.reads += 1
        assert self.reads <= 200, "nothing stopped the body"
        chunk = next(self._chunks, None)
        if chunk is not None:
            return {"type": "http.request", "body": chunk, "more_body": True}
        if self._then_disconnect:
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(self, message: Message) -> None:
        self.sent.append(message)

    async def request(
        self,
        path: str = UPLOAD,
        *,
        method: str = "POST",
        headers: dict[str, str] = GOOD,
        raw_path: bytes | None = None,
        query: bytes = b"",
    ) -> int:
        app = FastAPI()
        register_error_handlers(app)

        @app.api_route("/{path:path}", methods=["POST", "PUT", "PATCH", "DELETE"])
        async def read_all(request: Request) -> None:
            self.seen = {"total": 0, "largest": 0, "complete": False}
            async for chunk in request.stream():
                self.seen["total"] += len(chunk)
                self.seen["largest"] = max(self.seen["largest"], len(chunk))
            self.seen["complete"] = True

        app.add_middleware(TrustBoundaryMiddleware, settings=SETTINGS, jwks_verifier=_jwks)
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "scheme": "https",
            "method": method,
            "path": path,
            "raw_path": path.encode() if raw_path is None else raw_path,
            "query_string": query,
            "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
            "client": ("203.0.113.5", 44444),
            "server": (HOST, 443),
        }
        await app(scope, self.receive, self.send)
        return int(self.sent[0]["status"])


@pytest.mark.parametrize("length", [None, "5", "999999999999"], ids=["none", "low", "high"])
async def test_a_large_upload_reaches_the_route_in_pieces(length: str | None) -> None:
    """Content-Length is only a claim: the bytes that arrive are what counts."""
    client = Client([MIB, MIB, MIB])
    headers = GOOD if length is None else {**GOOD, "content-length": length}
    assert await client.request(headers=headers, query=b"kind=demo&name=a.mp4") == 200
    assert client.seen == {"total": 3 * len(MIB), "largest": len(MIB), "complete": True}


@pytest.mark.parametrize(
    ("method", "path", "raw_path"),
    [
        ("PUT", UPLOAD, None),
        ("PATCH", UPLOAD, None),
        ("DELETE", UPLOAD, None),
        ("POST", UPLOAD + "/", None),
        ("POST", UPLOAD + "/file_1", None),
        ("POST", UPLOAD + "\n", UPLOAD.encode() + b"%0A"),
        ("POST", UPLOAD.upper(), None),
        ("POST", "/" + UPLOAD, None),
        ("POST", "/x" + UPLOAD, None),
        ("POST", "/api/validations/files", None),
        ("POST", "/api/validations//files", None),
        ("POST", "/api/validations/a/b/files", None),
        ("POST", "/api/validations/a/b/files", b"/api/validations/a%2Fb/files"),
        ("POST", UPLOAD, b"/api/validations/val_1%2Ffiles"),
        ("POST", UPLOAD, b"/api/validations/val%5F1/files"),
        ("POST", UPLOAD, b""),
        ("POST", "/api/validations/" + "a" * 129 + "/files", None),
        ("POST", "/api/validations/val\u00e9/files", b"/api/validations/val%C3%A9/files"),
        ("POST", "/api/validations/val_1/points", None),
        ("POST", "/api/validations", None),
    ],
)
async def test_a_near_miss_keeps_the_small_limit(
    method: str, path: str, raw_path: bytes | None
) -> None:
    client = Client([MIB, b"a", MIB, MIB])
    status = await client.request(path, method=method, raw_path=raw_path, query=b"x=" + b"/files")
    assert (status, client.reads, client.seen) == (413, 2, {})


@pytest.mark.parametrize(
    "change",
    [
        {"x-forwarded-user": None},
        {"x-forwarded-user": "mallory"},
        {"x-forwarded-access-token": None},
        {"x-forwarded-access-token": "forged"},
        {"origin": None},
        {"origin": "https://evil.example"},
        {"x-codaf-csrf": None},
        {"x-codaf-csrf": "0" * 64},
    ],
    ids=str,
)
async def test_a_refused_upload_is_never_read(change: dict[str, str | None]) -> None:
    client = Client([MIB])
    headers = {k: v for k, v in {**GOOD, **change}.items() if v is not None}
    assert await client.request(headers=headers) == 403
    assert (client.reads, client.seen) == (0, {})


async def test_the_ceiling_stops_an_endless_body_without_holding_it() -> None:
    """``bytes(n)`` makes each piece new, so keeping them would show up as memory."""
    client = Client(bytes(1_048_576) for _ in iter(int, 1))
    tracemalloc.start()
    try:
        status = await client.request()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert status == 413
    assert client.seen["complete"] is False
    assert LARGEST_KIND < client.seen["total"] <= UPLOAD_CEILING_BYTES
    assert peak < 8 * 1_048_576


async def test_a_refused_upload_still_has_the_security_headers() -> None:
    for chunks, headers, status in (
        ([], GOOD, 200), ([], {**GOOD, "x-codaf-csrf": "0"}, 403),
        ([bytes(UPLOAD_CEILING_BYTES + 1)], GOOD, 413),
    ):
        client = Client(chunks)
        assert await client.request(headers=headers) == status
        sent = dict(client.sent[0]["headers"])
        assert sent[b"content-security-policy"] == build_csp_header(HOST).encode()
        assert sent[b"x-content-type-options"] == b"nosniff"


async def test_the_ceiling_is_exact(monkeypatch: pytest.MonkeyPatch) -> None:
    assert UPLOAD_CEILING_BYTES == 101_048_576
    monkeypatch.setattr(middleware, "UPLOAD_CEILING_BYTES", 10)
    assert await Client([b"a" * 6, b"a" * 4]).request() == 200
    assert await Client([b"a" * 6, b"a" * 5]).request() == 413


async def test_a_client_that_leaves_mid_body_is_not_a_finished_upload() -> None:
    client = Client([MIB, MIB], then_disconnect=True)
    with pytest.raises(ClientDisconnect):
        await client.request()
    assert client.seen["complete"] is False
    assert client.reads == 3


def test_the_exception_uses_the_api_s_own_id_pattern() -> None:
    assert middleware.UPLOAD_PATH.pattern == (
        f"/api/validations/{validations._ID.removeprefix('^').removesuffix('$')}/files"
    )


def test_the_exact_csp() -> None:
    assert build_csp_header(HOST) == (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; media-src 'self'; "
        f"connect-src 'self' wss://{HOST}; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
