"""Omnigent ids and links for Omnigent-session runs (#217; live facts in #199).

The app stores ids only, per Sandbox attempt (``codaf.sandbox_attempts.omni_host_id`` and
``omni_session_id``), never URLs: the owner's link is built here from a fixed template and ids
that pass strict patterns (``fullmatch``: Python's ``$`` also matches before a trailing newline,
which the database CHECK refuses). The session id comes from the run folder's ``omni.json``,
which the wrapper writes but the agent could rewrite (it knows the host id), so it counts only
when it names this attempt's host **and** the owner's Omnigent API says the session is on that
host (``OmniSessionVerifier``).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from urllib.parse import urlsplit

import httpx

from codaf.interfaces.credentials import CredentialProvider, CredentialUnavailableError

logger = logging.getLogger(__name__)

WORKER_MODES = ("headless", "omni")
OMNI_FILE = "omni.json"
OMNI_FILE_MAX_BYTES = 4096

HOST_ID_RE = re.compile(r"^[0-9a-f]{32}$")  # a bare uuid4 hex: what Omnigent accepts (#199)
SESSION_ID_RE = re.compile(r"^[0-9]{1,32}$")  # numeric strings, e.g. 2191518998662205 (#199)
WORKSPACE_ID_RE = re.compile(r"^[0-9]{1,20}$")
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def new_host_id() -> str:
    """``OMNIGENT_HOST_ID`` for one attempt's host: PartyFact makes it, one per Sandbox."""
    return uuid.uuid4().hex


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


def session_id_from_omni_file(raw: bytes | None, host_id: str | None) -> str | None:
    """The session id in ``omni.json`` when it names ``host_id`` (this attempt's host)."""
    if not raw or not host_id:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("host_id") != host_id:
        return None
    session_id = data.get("session_id")
    if isinstance(session_id, str) and SESSION_ID_RE.fullmatch(session_id):
        return session_id
    return None


class OmniSessionVerifier:
    """``await verify(host_id, session_id)``: True when the owner's Omnigent API puts the session
    on that host, False when it does not (or there is no such session), None when it cannot tell
    yet (signed out, a network error): the caller asks again on its next poll."""

    def __init__(
        self,
        workspace_host: str,
        workspace_id: str,
        credentials: CredentialProvider,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._root = f"{workspace_host.rstrip('/')}/api/2.0/omnigent"
        self._workspace_id = workspace_id
        self._credentials = credentials
        self._transport = transport
        self._timeout = timeout_seconds

    async def __call__(self, host_id: str, session_id: str) -> bool | None:
        if not HOST_ID_RE.fullmatch(host_id) or not SESSION_ID_RE.fullmatch(session_id):
            return False
        try:
            token = await self._credentials.access_token()
        except CredentialUnavailableError:
            return None
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Databricks-Org-Id": self._workspace_id,
            "X-Databricks-Omnigent-Slice-Key": host_id,
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport, follow_redirects=False
            ) as client:
                resp = await client.get(f"{self._root}/v1/sessions/{session_id}", headers=headers)
            body = resp.json() if resp.status_code == 200 else None
        except (httpx.HTTPError, ValueError) as exc:
            logger.info("Omnigent session check failed: %s", type(exc).__name__)
            return None
        if resp.status_code in {403, 404}:
            return False
        if not isinstance(body, dict):
            return None
        return body.get("host_id") == host_id
