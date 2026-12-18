"""A mock Databricks OIDC IdP for Night Owl tests (#122). Issues only FAKE tokens.

Serves OIDC discovery, RFC 8628 device authorization, and the token endpoint for the
`device_code` and `refresh_token` grants with Databricks device-code semantics: every refresh token
is single-use and rotates. Usable as an `httpx.MockTransport` handler and, via `serve_http()`, as a
real loopback HTTP server for the browser CUJ / CLI sims.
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


class MockIdP:
    def __init__(
        self,
        base: str = "https://ws-122.cloud.databricks.com",
        *,
        access_ttl: int = 3600,
        pending_polls: int = 1,
        token_prefix: str = "fake-night-owl-at",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.base = base.rstrip("/")
        self.access_ttl = access_ttl
        self.pending_polls = pending_polls
        self.token_prefix = token_prefix
        self.approved = False
        self.deny = False
        self.revoked = False
        self.slow_down_once = False
        # #127 error switches: (status, OAuth error body) for the device start or every poll.
        self.start_error: tuple[int, dict] | None = None
        self.poll_error: tuple[int, dict] | None = None
        self.slow_down_always = False
        self.advertise_device_code = True
        self._seq = itertools.count(1)
        self._device_codes: dict[str, int] = {}
        self.valid_refresh: set[str] = set()
        self.issued_access: list[str] = []
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.device_scopes: list[str] = []
        # Mock *workspace* side: every Authorization header a non-OIDC request carried.
        self.workspace_auth: list[tuple[str, str | None]] = []
        self.clock = clock
        self.access_expiry: dict[str, float] = {}
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ handlers
    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode() or "").items()}
        status, body = self.handle(
            request.method, request.url.path, form, auth=request.headers.get("Authorization")
        )
        return httpx.Response(status, json=body)

    def handle(
        self, method: str, path: str, form: dict[str, str], *, auth: str | None = None
    ) -> tuple[int, dict]:
        with self.lock:
            if not path.startswith("/oidc/"):
                self.workspace_auth.append((path, auth))
                if path.startswith("/api/"):
                    # A real workspace rejects unknown and expired bearers: so must the mock, or
                    # a consumer holding a stale token would look like it works.
                    token = (auth or "").removeprefix("Bearer ").strip()
                    exp = self.access_expiry.get(token)
                    if exp is None or exp <= self.clock():
                        return 401, {"error_code": "UNAUTHENTICATED", "message": "expired"}
                if path.startswith("/api/2.0/preview/scim/v2/Me"):
                    return 200, {"id": "4242", "userName": "night-owl-sim@example.com"}
                return 404, {"error_code": "NOT_FOUND"}
            self.requests.append((path, {k: v for k, v in form.items() if k == "grant_type"}))
            if method == "GET" and path.endswith("/oidc/.well-known/oauth-authorization-server"):
                if not self.advertise_device_code:
                    return 200, {
                        "issuer": f"{self.base}/oidc",
                        "token_endpoint": f"{self.base}/oidc/v1/token",
                        "grant_types_supported": ["refresh_token"],
                    }
                return 200, {
                    "issuer": f"{self.base}/oidc",
                    "token_endpoint": f"{self.base}/oidc/v1/token",
                    "device_authorization_endpoint": f"{self.base}/oidc/v1/device/code",
                    "grant_types_supported": ["refresh_token", DEVICE_GRANT],
                    "scopes_supported": [
                        "model-serving", "ai-gateway", "unity-catalog", "genie", "files",
                        "offline_access",
                    ],
                }
            if method == "POST" and path.endswith("/oidc/v1/device/code"):
                if self.start_error is not None:
                    return self.start_error
                n = next(self._seq)
                code = f"device-code-{n}-SERVER-ONLY"
                self._device_codes[code] = 0
                self.device_scopes.append(form.get("scope", ""))
                return 200, {
                    "device_code": code,
                    "user_code": f"OWL-{n:04d}",
                    "verification_uri": f"{self.base}/oidc/device",
                    "expires_in": 600,
                    "interval": 1,
                }
            if method == "POST" and path.endswith("/oidc/v1/token"):
                return self._token(form)
            return 404, {"error": "not_found"}

    def _issue(self) -> dict:
        n = next(self._seq)
        at = f"{self.token_prefix}-{n}"
        rt = f"fake-night-owl-rt-{n}"
        self.valid_refresh.add(rt)
        self.issued_access.append(at)
        self.access_expiry[at] = self.clock() + self.access_ttl
        return {
            "access_token": at,
            "refresh_token": rt,
            "token_type": "Bearer",
            "expires_in": self.access_ttl,
        }

    def _token(self, form: dict[str, str]) -> tuple[int, dict]:
        grant = form.get("grant_type")
        if grant == DEVICE_GRANT:
            code = form.get("device_code", "")
            if code not in self._device_codes:
                return 400, {"error": "invalid_grant"}
            if self.deny:
                return 400, {"error": "access_denied"}
            if self.poll_error is not None:
                return self.poll_error
            if self.slow_down_always:
                return 400, {"error": "slow_down"}
            if self.slow_down_once:
                self.slow_down_once = False
                return 400, {"error": "slow_down"}
            self._device_codes[code] += 1
            if not self.approved and self._device_codes[code] <= self.pending_polls:
                return 400, {"error": "authorization_pending"}
            del self._device_codes[code]
            return 200, self._issue()
        if grant == "refresh_token":
            rt = form.get("refresh_token", "")
            if self.revoked or rt not in self.valid_refresh:
                return 400, {"error": "invalid_grant"}
            self.valid_refresh.discard(rt)  # single-use
            return 200, self._issue()
        return 400, {"error": "unsupported_grant_type"}

    def revoke_all(self) -> None:
        with self.lock:
            self.revoked = True
            self.valid_refresh.clear()

    @property
    def device_polls(self) -> int:
        return sum(1 for _, f in self.requests if f.get("grant_type") == DEVICE_GRANT)

    @property
    def refreshes(self) -> int:
        return sum(1 for _, f in self.requests if f.get("grant_type") == "refresh_token")


@contextlib.contextmanager
def serve_http(idp: MockIdP) -> Iterator[str]:
    """Run ``idp`` as a real loopback HTTP server; yields its base URL."""

    class _Handler(BaseHTTPRequestHandler):
        def _reply(self, method: str) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode() if length else ""
            form = {k: v[0] for k, v in parse_qs(raw).items()}
            status, body = idp.handle(
                method,
                self.path.split("?", 1)[0],
                form,
                auth=self.headers.get("Authorization"),
            )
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
