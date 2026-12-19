"""A mock Databricks IdP for the two-code secure-code sign-in (#138). Issues only FAKE tokens.

Implements the Databricks variant of RFC 8628 (PartyFact spec §6.2): discovery advertises
``device_authorization_endpoint`` (``/oidc/v1/device/auth``, as verified on 9cefok), the device
call returns a user code, the user approves in the browser and Databricks shows a confirmation
code, and one token request carries ``device_code`` + ``confirmation_code``. Refresh tokens are
single-use and rotate. ``/oidc/v1/device/code`` is the wrong path: it answers 404 and is counted,
so tests can prove the app never guesses it.

Usable as an ``httpx.MockTransport`` handler and, via ``serve_http()``, as a loopback server for
the browser screenshots.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import httpx

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
WRONG_DEVICE_PATH = "/oidc/v1/device/code"


class SecureCodeIdP:
    def __init__(
        self,
        base: str = "https://ws-138.cloud.databricks.com",
        *,
        access_ttl: int = 3600,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.base = base.rstrip("/")
        self.access_ttl = access_ttl
        self.clock = clock
        self.advertise_device_code = True
        self.device_endpoint_override: str | None = None
        self.auto_approve = True
        self.omit_refresh_token = False
        self.start_error: tuple[int, dict] | None = None
        self.token_error: tuple[int, dict] | None = None
        self.verification_uri_override: str | None = None
        self.expires_in_override: object = None
        self._seq = itertools.count(1)
        # device_code -> {"user_code", "confirmation_code", "approved"}
        self.devices: dict[str, dict[str, object]] = {}
        self.valid_refresh: set[str] = set()
        self.issued: list[str] = []
        self.device_starts: list[dict[str, str]] = []
        self.token_requests: list[dict[str, str]] = []
        self.wrong_path_hits = 0
        # Sandboxes API calls the app makes against this workspace: (method, path) (#163)
        self.sandbox_calls: list[tuple[str, str]] = []
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ test helpers
    def confirmation_code_for(self, user_code: str) -> str:
        for entry in self.devices.values():
            if entry["user_code"] == user_code:
                return str(entry["confirmation_code"])
        raise KeyError(user_code)

    def approve(self, user_code: str) -> str:
        for entry in self.devices.values():
            if entry["user_code"] == user_code:
                entry["approved"] = True
                return str(entry["confirmation_code"])
        raise KeyError(user_code)

    @property
    def device_token_requests(self) -> list[dict[str, str]]:
        return [f for f in self.token_requests if f.get("grant_type") == DEVICE_GRANT]

    @property
    def refreshes(self) -> int:
        return sum(1 for f in self.token_requests if f.get("grant_type") == "refresh_token")

    # ------------------------------------------------------------------ handlers
    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode() or "").items()}
        status, body = self.handle(request.method, request.url.path, form)
        return httpx.Response(status, json=body)

    def handle(self, method: str, path: str, form: dict[str, str]) -> tuple[int, dict]:
        with self.lock:
            if method == "GET" and path == "/oidc/.well-known/oauth-authorization-server":
                meta: dict[str, object] = {
                    "issuer": f"{self.base}/oidc",
                    "token_endpoint": f"{self.base}/oidc/v1/token",
                    # Listed even when the endpoint is absent: the app must not guess a path.
                    "grant_types_supported": ["refresh_token", DEVICE_GRANT],
                }
                if self.advertise_device_code:
                    meta["device_authorization_endpoint"] = (
                        self.device_endpoint_override or f"{self.base}/oidc/v1/device/auth"
                    )
                return 200, meta
            if path.startswith("/api/2.0/sandboxes"):
                self.sandbox_calls.append((method, path))
                if method == "GET" and path == "/api/2.0/sandboxes":
                    return 200, {"sandboxes": []}
                return 404, {"error": "not_found"}
            if path == WRONG_DEVICE_PATH:
                self.wrong_path_hits += 1
                return 404, {"error": "not_found"}
            if method == "POST" and path == "/oidc/v1/device/auth":
                self.device_starts.append(dict(form))
                if self.start_error is not None:
                    return self.start_error
                n = next(self._seq)
                device_code = f"dc-{n}-SERVER-ONLY"
                user_code = f"WXYZ-{1000 + n}"
                self.devices[device_code] = {
                    "user_code": user_code,
                    "confirmation_code": f"CONF{n:04d}",
                    "approved": self.auto_approve,
                }
                return 200, {
                    "device_code": device_code,
                    "user_code": user_code,
                    "verification_uri": (
                        self.verification_uri_override or f"{self.base}/device/verification"
                    ),
                    "expires_in": (
                        600 if self.expires_in_override is None else self.expires_in_override
                    ),
                    "interval": 5,
                }
            if method == "POST" and path == "/oidc/v1/token":
                self.token_requests.append(dict(form))
                return self._token(form)
            return 404, {"error": "not_found"}

    def _issue(self) -> dict:
        n = next(self._seq)
        at = f"fake-sc-at-{n}"
        rt = f"fake-sc-rt-{n}"
        self.valid_refresh.add(rt)
        self.issued.extend([at, rt])
        body = {"access_token": at, "token_type": "Bearer", "expires_in": self.access_ttl}
        if not self.omit_refresh_token:
            body["refresh_token"] = rt
        return body

    def _token(self, form: dict[str, str]) -> tuple[int, dict]:
        grant = form.get("grant_type")
        if grant == DEVICE_GRANT:
            if self.token_error is not None:
                return self.token_error
            entry = self.devices.get(form.get("device_code", ""))
            if entry is None:
                return 400, {"error": "invalid_request", "error_description": "Invalid device code"}
            if not entry["approved"]:
                return 400, {"error": "authorization_pending"}
            if form.get("confirmation_code") != entry["confirmation_code"]:
                return 400, {
                    "error": "invalid_request",
                    "error_description": "Invalid confirmation code",
                }
            del self.devices[form["device_code"]]
            return 200, self._issue()
        if grant == "refresh_token":
            rt = form.get("refresh_token", "")
            if rt not in self.valid_refresh:
                return 400, {"error": "invalid_grant"}
            self.valid_refresh.discard(rt)  # single-use
            return 200, self._issue()
        return 400, {"error": "unsupported_grant_type"}


@contextlib.contextmanager
def serve_http(idp: SecureCodeIdP) -> Iterator[str]:
    """Run ``idp`` as a real loopback HTTP server; yields its base URL."""

    class _Handler(BaseHTTPRequestHandler):
        def _reply(self, method: str) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode() if length else ""
            form = {k: v[0] for k, v in parse_qs(raw).items()}
            status, body = idp.handle(method, self.path.split("?", 1)[0], form)
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._reply("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._reply("POST")

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    idp.base = url
    try:
        yield url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
