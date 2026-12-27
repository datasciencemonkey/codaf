"""Which token a Unity Gateway call is made with."""

from __future__ import annotations

from codaf.protocols import CredentialBroker


async def resolve_token(obo_token: str | None, broker: CredentialBroker | None) -> str:
    """The request's OBO token, else the broker's (secure-code) token; never neither."""
    tok = (obo_token or "").strip()
    if tok:
        return tok
    if broker is not None:
        return await broker.get_access_token()
    raise RuntimeError("No OBO token or CredentialBroker available")
