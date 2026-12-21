"""Omnigent ids and links for Omnigent-session runs (#217; live facts in #199).

The app stores ids only, per Sandbox attempt (``codaf.sandbox_attempts.omni_host_id`` and
``omni_session_id``), never URLs: the owner's link is built here from a fixed template and ids
that pass strict patterns. The session id comes from the run folder's ``omni.json``, which the
wrapper writes but the agent could rewrite, so it counts only for the host this attempt made.
"""

from __future__ import annotations

import json
import re
import uuid
from urllib.parse import urlsplit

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
    if parts.scheme != "https" or not _HOSTNAME_RE.match(host) or parts.port is not None:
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
    if base is None or not isinstance(workspace_id, str) or not WORKSPACE_ID_RE.match(workspace_id):
        return None
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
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
    return session_id if isinstance(session_id, str) and SESSION_ID_RE.match(session_id) else None
