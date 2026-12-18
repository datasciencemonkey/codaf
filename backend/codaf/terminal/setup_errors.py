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

MAX_ERROR_CHARS = 160
GENERIC_SETUP_ERROR = "Coding agent setup failed. Retry; details are in the app logs."

_REASONS = {
    "npm": "npm isn't on this app's PATH and the direct download failed. Add Node.js "
    "(with npm), then Retry.",
    "tls": "a download server's TLS certificate wasn't trusted. If egress uses a TLS proxy, "
    "add its CA to the system trust store.",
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


def missing_tool(exc: BaseException | None) -> str | None:
    """The executable a FileNotFoundError says is missing (`uv`, `npm`, ...), if any."""
    for e in _chain(exc):
        if isinstance(e, FileNotFoundError) and e.filename:
            return Path(str(e.filename)).name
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
    ) -> SetupStepError:
        tool = missing_tool(exc)
        if tool:
            return cls(what, f"tool:{tool}")
        reason = classify(exc, detail)
        if reason is None and npm_missing:
            reason = "npm"
        return cls(what, reason)


def _line(what: str, reason: str | None) -> str:
    if reason and reason.startswith("tool:"):
        tool = reason.removeprefix("tool:")
        text = f"Couldn't install {what}: {tool} isn't installed on this app. Add {tool} to the "
        text += "app environment, then Retry."
    elif reason in _REASONS:
        text = f"Couldn't install {what}: {_REASONS[reason]}"
    else:
        text = f"Couldn't install {what}. Retry; details are in the app logs."
    return text[:MAX_ERROR_CHARS]


def combine(errors: list[SetupStepError]) -> SetupStepError:
    """One line for several failed installs: shared reason -> "Couldn't install A and B: ..."."""
    if len({e.reason for e in errors}) == 1:
        names = [e.what for e in errors]
        what = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
        return SetupStepError(what, errors[0].reason)
    return errors[0]


def friendly_setup_error(exc: BaseException) -> str:
    """The one line the bar shows for a failed setup run (never raw errno / stderr)."""
    if isinstance(exc, SetupStepError):
        return str(exc)
    if type(exc) is not RuntimeError:  # OSError, ToolInstallError, httpx errors, bugs...
        tool = missing_tool(exc)
        if tool:
            return _line("the coding agent tools", f"tool:{tool}")
        reason = classify(exc)
        return _line("the coding agent tools", reason) if reason else GENERIC_SETUP_ERROR
    # CoDAF's own RuntimeErrors already carry a short human sentence.
    msg = " ".join(str(exc).split())
    return msg[:MAX_ERROR_CHARS] if msg else GENERIC_SETUP_ERROR
