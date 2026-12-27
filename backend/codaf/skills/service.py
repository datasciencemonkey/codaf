"""Who may write skills, and with which credential (issue #187, PartyFact spec §10).

Every UC call from the Skills view runs as the owner through the **secure-code credential**
(the developer app's sign-in; never OBO, never the app service principal), so no new app
scope is added. While signed out (or with no secure-code broker at all) the view is read-only and
every write answers 403 ``sign_in_required`` with ``SIGN_IN_TO_ADD``, before any UC call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

from codaf.editions import readouts
from codaf.interfaces.credentials import CredentialProvider
from codaf.skills.builtin import builtin_names
from codaf.skills.uc import UcSkillsClient

SIGN_IN_TO_ADD = "Sign in with secure code to add skills"
SCHEMA_PREFIX = "partyfact_"


@dataclass(frozen=True, slots=True)
class SkillsAccess:
    """The secure-code provider and workspace host (``transport`` is a test seam)."""

    provider: CredentialProvider | None
    workspace_host: str | None
    transport: httpx.AsyncBaseTransport | None = None

    async def signed_in(self) -> bool:
        if self.provider is None or not self.workspace_host:
            return False
        try:
            return bool(await self.provider.is_available())
        except Exception:
            return False

    def client(self) -> UcSkillsClient:
        assert self.provider is not None and self.workspace_host
        return UcSkillsClient(
            workspace_host=self.workspace_host,
            token_source=self.provider.access_token,
            transport=self.transport,
        )


def skills_access(app_state: Any) -> SkillsAccess:
    override = getattr(app_state, "skills_access", None)
    if isinstance(override, SkillsAccess):
        return override
    sign_in = readouts(getattr(app_state, "settings", None)).sign_in
    service = sign_in(getattr(app_state, "broker", None))
    if service is None:
        return SkillsAccess(provider=None, workspace_host=None)
    return SkillsAccess(
        provider=service.credential_provider, workspace_host=service.workspace_host
    )


def user_short(email: str) -> str:
    local = (email or "").split("@", 1)[0].lower()
    return re.sub(r"[^a-z0-9]", "_", local) or "owner"


def skills_schema_name(email: str) -> str:
    return f"{SCHEMA_PREFIX}{user_short(email)}"


def owner_email(settings: Any) -> str:
    """The owner's workspace user name (the DAB binds ``jwks_subject`` to ``userName``)."""
    return str(
        getattr(settings, "jwks_subject", None) or getattr(settings, "owner_user", None) or "owner"
    ).strip()


def owner_schema(settings: Any) -> str:
    return skills_schema_name(owner_email(settings))


def reserved_skill_names() -> frozenset[str]:
    """Vendored skill ids and their SKILL.md names: an added skill may not replace one."""
    return builtin_names()
