"""Owner-facing lines for coding-agent setup failures (#128).

Every failure the owner sees names a next action (missing `uv` / npm, network, TLS, checksum).
Raw stderr and errno text only ever reach the server logs.
"""

from __future__ import annotations

import errno
import re
import socket
import ssl
from collections.abc import Collection, Iterator
from pathlib import Path

import httpx

from codaf.terminal.tool_install import ToolInstallError

MAX_ERROR_CHARS = 160
GENERIC_SETUP_ERROR = "Coding agent setup failed. Retry; details are in the app logs."

_REASONS = {
    "npm": "npm isn't on this app's PATH and the direct download failed. Add Node.js "
    "(with npm), then Retry.",
    "tls": "the download's TLS certificate wasn't trusted. Behind a TLS proxy? Add its CA to "
    "the trust store, then Retry.",
    "network": "the download servers couldn't be reached. Check the app's network egress, "
    "then Retry.",
    "checksum": "a download failed its checksum check and was discarded. Retry; if it "
    "repeats, the network may be altering downloads.",
}
_TLS_MARKERS = (
    "certificate verify failed",
    "certificate_verify_failed",
    "self_signed_cert",
    "self-signed certificate",
    "unable_to_get_issuer_cert",
    "unable to get local issuer",
    "invalid peer certificate",
    "unknownissuer",
    "ssl:",
    "tls handshake",
)
_NETWORK_MARKERS = (
    "dns error",
    "failed to lookup address",
    "name or service not known",
    "temporary failure in name resolution",
    "getaddrinfo",
    "enotfound",
    "econnrefused",
    "econnreset",
    "etimedout",
    "eai_again",
    "connection refused",
    "connection reset",
    "network is unreachable",
    "timed out",
    "could not connect",
    "failed to connect",
    "request failed after",
)
_NETWORK_ERRNOS = frozenset(
    {
        errno.ECONNREFUSED,
        errno.ECONNRESET,
        errno.ENETUNREACH,
        errno.EHOSTUNREACH,
        errno.ETIMEDOUT,
        errno.ECONNABORTED,
    }
)


def _chain(exc: BaseException | None) -> Iterator[BaseException]:
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


_MAX_TOOL_CHARS = 20
_RAW_TEXT = ("[errno", "traceback", "\n")


def missing_tool(exc: BaseException | None) -> str | None:
    """The executable a failed launch says is missing (`uv`, ...). Only the launch error itself:
    a FileNotFoundError deeper in an installer (temp files, archives) is not a missing tool."""
    if isinstance(exc, FileNotFoundError) and exc.filename:
        return Path(str(exc.filename)).name
    return None


def _authored_reason(exc: BaseException | None) -> str | None:
    """A CoDAF-written ToolInstallError sentence (e.g. an unsupported CPU), safe to show."""
    for e in _chain(exc):
        if isinstance(e, ToolInstallError):
            text = " ".join(str(e).split())
            if text and not any(m in str(e).lower() for m in _RAW_TEXT):
                return text
    return None


def classify(exc: BaseException | None, detail: str = "") -> str | None:
    """`tls`, `network`, `checksum` or None, from the exception chain and any raw stderr."""
    texts = [detail.lower()]
    for e in _chain(exc):
        if isinstance(e, ssl.SSLError):
            return "tls"
        texts.append(str(e).lower())
    blob = " ".join(texts)
    if "checksum mismatch" in blob:
        return "checksum"
    if any(m in blob for m in _TLS_MARKERS):
        return "tls"
    for e in _chain(exc):
        if isinstance(e, (httpx.TransportError, socket.gaierror, ConnectionError, TimeoutError)):
            return "network"
        if isinstance(e, OSError) and e.errno in _NETWORK_ERRNOS:
            return "network"
    if any(m in blob for m in _NETWORK_MARKERS):
        return "network"
    return None


class SetupStepError(RuntimeError):
    """One install step failed; ``str(exc)`` is the friendly owner-facing line."""

    def __init__(self, what: str, reason: str | None) -> None:
        self.what = what
        self.reason = reason
        super().__init__(_line(what, reason))

    @classmethod
    def from_failure(
        cls,
        what: str,
        exc: BaseException | None = None,
        *,
        detail: str = "",
        npm_missing: bool = False,
        launching: bool = False,
    ) -> SetupStepError:
        tool = missing_tool(exc) if launching else None
        if tool:
            return cls(what, f"tool:{tool}")
        reason = classify(exc, detail)
        if reason is None and npm_missing:
            reason = "npm"
        if reason is None:
            authored = _authored_reason(exc)
            reason = f"msg:{authored}" if authored else None
        return cls(what, reason)


def _line(what: str, reason: str | None) -> str:
    if reason and reason.startswith("tool:"):
        tool = reason.removeprefix("tool:")[:_MAX_TOOL_CHARS]
        text = f"Couldn't install {what}: {tool} isn't installed on this app. Add {tool} to the "
        text += "app environment, then Retry."
    elif reason and reason.startswith("msg:"):
        msg = reason.removeprefix("msg:").rstrip(".")
        head, sep, tail = msg.partition(": ")
        if sep and head.lower() in what.lower():
            msg = tail  # "Claude Code: bad version" under "Couldn't install Claude Code: ..."
        text = f"Couldn't install {what}: {msg}."
    elif reason in _REASONS:
        text = f"Couldn't install {what}: {_REASONS[reason]}"
    else:
        text = f"Couldn't install {what}. Retry; details are in the app logs."
    return text[:MAX_ERROR_CHARS]


def combine(errors: list[SetupStepError]) -> SetupStepError:
    """One line for several failed installs: shared reason -> "Couldn't install A and B: ..."."""
    names = [e.what for e in errors]
    what = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    if len({e.reason for e in errors}) == 1:
        return SetupStepError(what, errors[0].reason)
    return SetupStepError(what, None)  # different causes: name both, details in the logs


CONFIGURE_FAILED = "Couldn't connect coding agents to Databricks (ug configure failed)."
# #131: the session's OAuth token lacks a scope `ug configure` needs. A new `user_api_scopes`
# entry takes effect only once the owner approves it in Databricks, which a reload of the app
# prompts for. No ASCII hyphens: the bar is plain text and Chrome may wrap after one.
MISSING_UNITY_CATALOG_SCOPE = (
    "Your Databricks session is missing the new Unity Catalog permission. Reload the app to "
    "approve it, then Retry."
)
MISSING_SCOPE = (
    "Your Databricks session is missing a permission coding agents need. Reload the app to "
    "approve it, then Retry."
)
# The missing scope isn't in this deploy's `user_api_scopes`, so no reload can grant it.
MISSING_UNREQUESTED_SCOPE = (
    "Coding agents need a permission this app doesn't request. Add it to user_api_scopes in "
    "databricks.yml and redeploy; details are in the app logs."
)
# An offline (refresh-token) session carries the custom OAuth app's scopes, so reloading the app
# can't add one; the app's scope list needs it and the owner signs in again.
OFFLINE_MISSING_UNITY_CATALOG_SCOPE = (
    "Your offline Databricks session is missing the Unity Catalog permission. Add it to the "
    "custom OAuth app's scopes, then sign in again."
)
OFFLINE_MISSING_SCOPE = (
    "Your offline Databricks session is missing a permission coding agents need. Add it to the "
    "custom OAuth app's scopes, then sign in again."
)
_SCOPE_FAILURE_MARKERS = (
    "missing an oauth scope",
    "does not have required scopes",
)
_HTTP_403 = re.compile(r"\b403\b")
_REQUIRED_SCOPES = re.compile(r"required scopes?:\s*([a-z0-9_-]+(?:\s*,\s*[a-z0-9_-]+)*)")


def configure_failure_line(
    output: str, *, browser_session: bool = True, requested: Collection[str] | None = None
) -> str:
    """The bar line for a failed `ug configure`, from its raw stdout/stderr (logged separately).

    ug 0.2.5 reports a token without a needed OAuth scope as "missing an OAuth scope ... (HTTP
    403 ...: Provided OAuth token does not have required scopes: unity-catalog)". Rich may wrap
    that at the console width, so whitespace is collapsed before matching. ``browser_session``
    is False when the bearer came from an offline session rather than the app's OBO token;
    ``requested`` is the scope set the session can be granted (the deploy's `user_api_scopes`).
    """
    text = " ".join((output or "").split()).lower()
    if not _HTTP_403.search(text) or not any(m in text for m in _SCOPE_FAILURE_MARKERS):
        return CONFIGURE_FAILED
    match = _REQUIRED_SCOPES.search(text)
    scopes = {s.strip() for s in match.group(1).split(",")} if match else set()
    unity_catalog = "unity-catalog" in scopes
    if not browser_session:
        return OFFLINE_MISSING_UNITY_CATALOG_SCOPE if unity_catalog else OFFLINE_MISSING_SCOPE
    if scopes and requested is not None and not scopes <= set(requested):
        return MISSING_UNREQUESTED_SCOPE
    return MISSING_UNITY_CATALOG_SCOPE if unity_catalog else MISSING_SCOPE


def friendly_setup_error(exc: BaseException) -> str:
    """The one line the bar shows for a failed setup run (never raw errno / stderr)."""
    if isinstance(exc, SetupStepError):
        return str(exc)
    if type(exc) is not RuntimeError:  # OSError, ToolInstallError, httpx errors, bugs...
        reason = classify(exc)
        return _line("the coding agent tools", reason) if reason else GENERIC_SETUP_ERROR
    # CoDAF's own RuntimeErrors already carry a short human sentence.
    msg = " ".join(str(exc).split())
    return msg[:MAX_ERROR_CHARS] if msg else GENERIC_SETUP_ERROR
