"""Owner-facing lines for coding-agent setup failures (#128).

Every failure the owner sees names a next action (missing `uv` / npm, network, TLS, checksum).
Raw stderr and errno text only ever reach the server logs.
"""

from __future__ import annotations

import errno
import socket
import ssl
from collections.abc import Iterator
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
