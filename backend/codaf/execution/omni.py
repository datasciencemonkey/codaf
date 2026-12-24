"""Omnigent ids, links and the app's own session opener for Omnigent-session runs (#217, #253;
live facts in #199).

The app stores ids only, per Sandbox attempt (``codaf.sandbox_attempts.omni_host_id`` and
``omni_session_id``), never URLs: the owner's link is built here from a fixed template and ids
that pass strict patterns (``fullmatch``: Python's ``$`` also matches before a trailing newline,
which the database CHECK refuses).

**The app opens the session (#253).** ``OmniSessions`` runs on the owner's secure-code
credential, which never enters the Sandbox. It creates the session without a host (so no runner
starts), checks the bound agent's bundle against the pinned ``claude-native-ui`` definition, and
only then launches the runner on the attempt's host. The session id it gets back is the run's
link; nothing the agent writes in the Sandbox can replace it (#217's decoy gap).
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from pathlib import PurePosixPath as Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus, WebSocketException

from codaf.execution.codaf_wrapper import CLAUDE_ISOLATION_ARGS, message_event
from codaf.interfaces.credentials import CredentialProvider, CredentialUnavailableError
from codaf.interfaces.worker import CLAUDE_SKILLS_PLUGIN_DIR, run_skills_plugin_dir

logger = logging.getLogger(__name__)

WORKER_MODES = ("headless", "omni")
# The app uploads it into the attempt's bundle dir once the runner is launched; the wrapper reads
# it once, before it posts the task (so before any agent turn), and waits on that id only.
SESSION_HANDOFF_FILE = "omni-session.json"

HOST_ID_RE = re.compile(r"^[0-9a-f]{32}$")  # a bare uuid4 hex: what Omnigent accepts (#199)
SESSION_ID_RE = re.compile(r"^[0-9]{1,32}$")  # numeric strings, e.g. 2191518998662205 (#199)
WORKSPACE_ID_RE = re.compile(r"^[0-9]{1,20}$")
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")

# The pinned agent (#253). Omnigent seeds `claude-native-ui` under a name-derived id,
# sha256("builtin:claude-native-ui")[:32] (`omnigent.db.utils.builtin_agent_id`), and serves its
# bundle at GET /v1/sessions/<id>/agent/contents. The bundle's sha256 is how Omnigent itself
# addresses the content (`bundle_location = <agent id>/<sha256>`). A different bundle (an edit,
# or a server deploy that changes the definition) fails every omni attempt closed until this pin
# is updated after review (project-knowhow/omni-app-sessions-253.md has the definition and the
# re-pin steps).
CLAUDE_NATIVE_AGENT_ID = "58a1bc5bf0bba6d31ceeb7661f8d751c"
CLAUDE_NATIVE_AGENT_BUNDLE_SHA256 = (
    "0766681fcb2c1ed0e7e720d5f3a8418a846e26ca2e75b180245df5ae8605627a"  # 9cefok, 2026-12-21
)
AGENT_BUNDLE_MAX_BYTES = 1024 * 1024
# #348: the session's claude pane, as Omnigent names it; the same id keeps working after a runner
# relaunch (Omnigent re-resolves the socket, live). Its attach is Omnigent's own web terminal.
TERMINAL_ID = "terminal_claude_main"
# A message from the attach (the screen it seeds first can be large); the relay splits them
ATTACH_MAX_BYTES = 16 * 1024 * 1024
# Closing waits this long for Omnigent's close frame, which a relay that stopped reading (its
# browser fell behind) may never see
ATTACH_CLOSE_SECONDS = 2.0
# Messages websockets buffers while the relay is not reading (its browser fell behind)
ATTACH_MAX_QUEUE = 4
# The session's claude: the headless isolation (#239: managed settings only, no repo
# .mcp.json) and the worker skills (#259: `--plugin-dir` is repeatable, so the one Omnigent
# appends loads too). Claude runs in Omnigent's tmux, so a question dialog would park the turn:
# no AskUserQuestion (one token, so the list option cannot swallow what Omnigent appends).
OMNI_LAUNCH_ARGS = (
    *CLAUDE_ISOLATION_ARGS, "--plugin-dir", CLAUDE_SKILLS_PLUGIN_DIR,
    "--permission-mode", "bypassPermissions", "--disallowedTools=AskUserQuestion",
)


def launch_args(plugin_dir: str | None = None) -> list[str]:
    """``OMNI_LAUNCH_ARGS``, with a joined run's own skills plugin when given (#315)."""
    args = list(OMNI_LAUNCH_ARGS)
    if plugin_dir is not None:
        if plugin_dir != run_skills_plugin_dir(Path(plugin_dir).name):
            raise ValueError("not a run's skills plugin dir")
        args[args.index(CLAUDE_SKILLS_PLUGIN_DIR)] = plugin_dir
    return args


def new_host_id() -> str:
    """``OMNIGENT_HOST_ID`` for one attempt's host: PartyFact makes it, one per attempt."""
    return uuid.uuid4().hex


def host_name(sandbox_id: str, host_id: str) -> str:
    """``OMNIGENT_HOST_NAME`` for one attempt's host: its Sandbox plus a piece of its id, so
    hosts sharing a Sandbox never share a name (#315: a host registering a name another host has
    takes that host's row, which then answers 404; live, #311). ``^[a-z][a-z0-9-]{0,62}$``."""
    return f"{sandbox_id[:50]}-{host_id[:12]}"


def _workspace_base(workspace_host: str) -> str | None:
    parts = urlsplit(workspace_host.strip())
    host = parts.hostname or ""
    if parts.scheme != "https" or not _HOSTNAME_RE.fullmatch(host) or parts.port is not None:
        return None
    if parts.username or parts.password or parts.path not in {"", "/"}:
        return None
    return f"https://{host}"


def session_web_url(
    workspace_host: str, workspace_id: str | None, session_id: str | None
) -> str | None:
    """``https://<ws>/omnigent/c/<session>?o=<workspace id>``, or None when a part is unknown or
    not plain. The session stays readable after its Sandbox is deleted (#199)."""
    base = _workspace_base(workspace_host or "")
    if base is None or not isinstance(workspace_id, str):
        return None
    if not WORKSPACE_ID_RE.fullmatch(workspace_id):
        return None
    if not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id):
        return None
    return f"{base}/omnigent/c/{session_id}?o={workspace_id}"


class OmniSessionError(RuntimeError):
    """The app could not open a trusted session. ``failure_reason`` is stable: the agent
    definition is not the pinned one (``omni_agent_untrusted``), or a call failed
    (``omni_session_failed``). Never carries a token."""

    def __init__(self, failure_reason: str, message: str) -> None:
        self.failure_reason = failure_reason
        super().__init__(message)


class OmniCallError(RuntimeError):
    """A call to a run's own session failed (#314). ``kind``: ``signed_out`` (no sign-in, or
    Omnigent refused the owner's token: 401/403), ``gone`` (404), ``unreachable`` (no answer, a
    5xx, or one that is not JSON), ``refused`` (any other answer) or ``invalid`` (an id that is
    not plain: nothing was sent). Never carries a token."""

    def __init__(self, kind: str, status: int | None = None) -> None:
        self.kind = kind
        self.status = status
        super().__init__(f"{kind} (HTTP {status})" if status else kind)


class _NoDebug(logging.LoggerAdapter):  # type: ignore[type-arg]
    """websockets logs every handshake header at DEBUG, the Authorization one included: this
    logger never emits DEBUG, whatever the logging level (#348)."""

    def isEnabledFor(self, level: int) -> bool:  # noqa: N802 - logging's name
        return level > logging.DEBUG and self.logger.isEnabledFor(level)

    def debug(self, *args: Any, **kwargs: Any) -> None:
        return None


_ATTACH_LOG = _NoDebug(logging.getLogger(f"{__name__}.attach"), {})


class _connect_no_redirect(connect):  # noqa: N801 - websockets' own name, subclassed
    """websockets follows up to 10 redirects, with the Authorization header on the same host
    (where a ``Location`` could drop ``read_only=true``): like every Omnigent call here, the
    attach follows none (a 3xx is ``InvalidStatus``)."""

    def process_redirect(self, exc: Exception) -> Exception:
        return exc


def _call_kind(status: int) -> str:
    if status in {401, 403}:
        return "signed_out"
    if status == 404:
        return "gone"
    return "unreachable" if status >= 500 else "refused"


class OmniSessions:
    """The owner's side of an attempt's Omnigent session (#253), on the secure-code credential.

    Every call carries the org id and the host's slice key (the server is host-sharded: 400
    ``wrong_replica`` without it, #199) and follows no redirect.
    """

    def __init__(
        self,
        workspace_host: str,
        workspace_id: str,
        credentials: CredentialProvider,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._root = f"{workspace_host.rstrip('/')}/api/2.0/omnigent"
        self._workspace_id = workspace_id
        self._credentials = credentials
        self._transport = transport
        self._timeout = timeout_seconds

    async def _headers(self, host_id: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {await self._credentials.access_token()}",
            "X-Databricks-Org-Id": self._workspace_id,
            "X-Databricks-Omnigent-Slice-Key": host_id,
        }

    async def _request(
        self, client: httpx.AsyncClient, method: str, path: str, host_id: str,
        body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        headers = await self._headers(host_id)
        return await client.request(method, self._root + path, headers=headers, json=body)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport, follow_redirects=False
        )

    async def signed_in(self) -> bool:
        """The owner's credential for Omnigent is there (the secure-code sign-in, #348)."""
        try:
            return bool(await self._credentials.is_available())
        except Exception:  # noqa: BLE001 - a broken credential store reads as signed out
            return False

    async def attach_terminal(
        self, host_id: str, session_id: str, *, writable: bool = False
    ) -> ClientConnection:
        """Omnigent's own attach for the session's claude pane, **read-only** (#348): the server
        and the runner both drop input on it. ``writable`` (Take control, #350) asks for
        ``read_only=false``: Omnigent types binary frames into that pane with ``send-keys -H``
        (the session's tmux has no prefix bound) and needs the session owner's token. The ids
        pass their strict patterns, or nothing is sent; the owner's token goes only into a
        request header, and the attach's own loopback URL (``direct_attach_url``) is never asked
        for. ``OmniCallError`` otherwise."""
        if not HOST_ID_RE.fullmatch(host_id) or not SESSION_ID_RE.fullmatch(session_id):
            raise OmniCallError("invalid")
        scheme, sep, rest = self._root.partition("://")
        if scheme not in {"https", "http"} or not sep:
            raise OmniCallError("invalid")
        url = (f"{'wss' if scheme == 'https' else 'ws'}://{rest}/v1/sessions/{session_id}"
               f"/resources/terminals/{TERMINAL_ID}/attach"
               f"?read_only={'false' if writable else 'true'}")
        try:
            headers = await self._headers(host_id)
        except CredentialUnavailableError:
            raise OmniCallError("signed_out") from None
        try:
            return await _connect_no_redirect(
                url, additional_headers=headers, max_size=ATTACH_MAX_BYTES,
                max_queue=ATTACH_MAX_QUEUE, open_timeout=self._timeout,
                close_timeout=ATTACH_CLOSE_SECONDS, logger=_ATTACH_LOG,
            )
        except InvalidStatus as exc:
            status = exc.response.status_code
            raise OmniCallError(_call_kind(status), status) from None
        except (OSError, TimeoutError, WebSocketException) as exc:
            logger.info("Omnigent terminal attach failed: %s", type(exc).__name__)
            raise OmniCallError("unreachable") from None

    async def host_online(self, host_id: str) -> bool:
        """The host registered and is online. Signed out, a network error or a host that has not
        registered yet (404) is "not yet": the caller asks again. Omnigent refusing the owner's
        token (401, 403) will not change by waiting: ``OmniSessionError``."""
        if not HOST_ID_RE.fullmatch(host_id):
            return False
        try:
            async with self._client() as client:
                resp = await self._request(client, "GET", f"/v1/hosts/{host_id}", host_id)
            body = resp.json() if resp.status_code == 200 else None
        except (CredentialUnavailableError, httpx.HTTPError, ValueError) as exc:
            logger.info("Omnigent host check failed: %s", type(exc).__name__)
            return False
        if resp.status_code in {401, 403}:
            raise OmniSessionError("omni_session_failed", f"host check: HTTP {resp.status_code}")
        return isinstance(body, dict) and body.get("status") == "online"

    async def _session_call(
        self, method: str, host_id: str, session_id: str, suffix: str = "",
        body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """One call to the session ``session_id`` on ``host_id``: both ids pass their strict
        patterns first, or nothing is sent. ``OmniCallError`` unless Omnigent answers 2xx."""
        if not HOST_ID_RE.fullmatch(host_id) or not SESSION_ID_RE.fullmatch(session_id):
            raise OmniCallError("invalid")
        path = f"/v1/sessions/{session_id}{suffix}"
        try:
            async with self._client() as client:
                resp = await self._request(client, method, path, host_id, body)
        except CredentialUnavailableError:
            raise OmniCallError("signed_out") from None
        except httpx.HTTPError as exc:
            logger.info("Omnigent %s %s failed: %s", method, path, type(exc).__name__)
            raise OmniCallError("unreachable") from None
        if not 200 <= resp.status_code < 300:
            raise OmniCallError(_call_kind(resp.status_code), resp.status_code)
        return resp

    async def session_status(self, host_id: str, session_id: str) -> dict[str, Any]:
        """``GET /v1/sessions/<id>`` (#314): its ``status``, ``runner_online``, ``host_online``
        and ``host_id``, among others. ``OmniCallError`` otherwise."""
        resp = await self._session_call("GET", host_id, session_id)
        try:
            body = resp.json()
        except ValueError:
            raise OmniCallError("unreachable", resp.status_code) from None
        if not isinstance(body, dict):
            raise OmniCallError("unreachable", resp.status_code)
        return body

    async def post_message(self, host_id: str, session_id: str, text: str) -> None:
        """Post ``text`` to the session as the owner, as the wrapper posts the task (#314):
        Omnigent answers 202 and queues it (busy) or starts a turn on it (idle), live in #311.
        ``OmniCallError`` otherwise."""
        await self._session_call("POST", host_id, session_id, "/events", message_event(text))

    async def open_session(
        self, *, host_id: str, workspace: str, title: str, plugin_dir: str | None = None
    ) -> str:
        """Create the session for the pinned agent, check its definition, launch its runner on
        ``host_id`` in ``workspace``; the session id. ``OmniSessionError`` otherwise.
        ``plugin_dir``: the run's own skills plugin, when it joined a shared Sandbox (#315).

        Created without a host, the session has no runner, so nothing runs the definition
        before it is checked (live, #253). A refused definition leaves that empty session in
        the owner's list, with no runner and no task.
        """
        if not HOST_ID_RE.fullmatch(host_id):
            raise OmniSessionError("omni_session_failed", "not an Omnigent host id")
        try:
            async with self._client() as client:
                created = await self._request(client, "POST", "/v1/sessions", host_id, {
                    "agent_id": CLAUDE_NATIVE_AGENT_ID,
                    "title": title,
                    "initial_items": [],
                    "terminal_launch_args": launch_args(plugin_dir),
                })
                body = created.json() if created.status_code in {200, 201} else None
                session_id = body.get("id") if isinstance(body, dict) else None
                if not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id):
                    raise OmniSessionError(
                        "omni_session_failed", f"session create: HTTP {created.status_code}"
                    )
                await self._check_agent(client, session_id, host_id)
                launched = await self._request(
                    client, "POST", f"/v1/hosts/{host_id}/runners", host_id,
                    {"session_id": session_id, "workspace": workspace},
                )
                if launched.status_code != 200:
                    raise OmniSessionError(
                        "omni_session_failed", f"runner launch: HTTP {launched.status_code}"
                    )
        except (CredentialUnavailableError, httpx.HTTPError, ValueError) as exc:
            raise OmniSessionError(
                "omni_session_failed", f"Omnigent call failed: {type(exc).__name__}"
            ) from None
        return session_id

    async def _check_agent(
        self, client: httpx.AsyncClient, session_id: str, host_id: str
    ) -> None:
        """The session's bound agent bundle is the pinned ``claude-native-ui`` definition."""
        path = f"/v1/sessions/{session_id}/agent/contents"
        digest = hashlib.sha256()
        size = 0
        headers = await self._headers(host_id)
        async with client.stream("GET", self._root + path, headers=headers) as resp:
            if resp.status_code != 200:
                raise OmniSessionError(
                    "omni_session_failed", f"agent bundle: HTTP {resp.status_code}"
                )
            async for chunk in resp.aiter_bytes():
                size += len(chunk)
                if size > AGENT_BUNDLE_MAX_BYTES:
                    raise OmniSessionError("omni_agent_untrusted", "agent bundle too large")
                digest.update(chunk)
        observed = digest.hexdigest()
        if observed != CLAUDE_NATIVE_AGENT_BUNDLE_SHA256:
            raise OmniSessionError(
                "omni_agent_untrusted",
                f"the claude-native-ui definition changed (bundle sha256 {observed}, pinned "
                f"{CLAUDE_NATIVE_AGENT_BUNDLE_SHA256})",
            )
