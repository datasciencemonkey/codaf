"""Runtime owner binding (#189, PartyFact spec §4): the app's creator claims the install once.

A Marketplace or Labs install cannot pass variables, so the owner is learned at runtime:

* **Creator.** At boot the app service principal asks the Apps API
  (``GET /api/2.0/apps/{DATABRICKS_APP_NAME}``) for the app's ``creator``, a workspace userName.
* **Claim.** The first request whose *verified* identity (the JWT ``sub`` of
  ``X-Forwarded-Access-Token``, checked against the workspace JWKS) equals the creator, after
  trimming and lowercasing, claims the install. ``codaf.install_owner`` holds the one row; its
  primary key, not app logic, picks the single winner among concurrent claims.
* **Two identity forms.** The row stores both the proxy id the Apps proxy sends in
  ``X-Forwarded-User`` (``<scim_id>@<ws_id>``) and the userName the JWT carries. Every later
  request must match both.
* **Precedence.** ``CODAF_OWNER_USER`` (a DAB deploy, or dev mode) wins: the owner is fixed and
  nothing can be claimed.
* **Fail closed.** If the creator cannot be learned, or there is no database, nobody can claim
  and the claim screen shows an admin-readable reason.

There is deliberately no unclaim or transfer.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from codaf.auth import setup_help
from codaf.auth.setup_help import SetupHelp
from codaf.config import Settings
from codaf.db.pool import DbTarget, acquire_connection
from codaf.observability import emit_security_audit

logger = logging.getLogger(__name__)

# What the Apps proxy sends in X-Forwarded-User: `<scim_user_id>@<workspace_id>`.
PROXY_ID_RE = re.compile(r"^(\d{1,20})@(\d{1,20})$")
# A workspace userName (usually an email). One `@` at most, no spaces or control characters.
_USER_NAME_RE = re.compile(r"^[^\s@]{1,256}(@[^\s@]{1,256})?$")
# A service principal's application id: such a creator can never sign in to claim.
_SP_APPLICATION_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_BOOT_LOOKUP_DELAYS_S = (0.5, 1.5)  # two retries for a transient failure at boot

BindingState = Literal["config", "claimed", "unclaimed", "unavailable"]
ClaimOutcome = Literal["claimed", "already_yours", "not_your_install", "owner_fixed", "unavailable"]
CreatorLookup = Callable[[], Awaitable[str]]


def normalize_identity(raw: object) -> str:
    """Trim and lowercase an identity; anything that is not a string is no identity at all."""
    if not isinstance(raw, str):
        return ""
    return raw.strip().lower()


def identities_equal(a: object, b: object) -> bool:
    """Constant-time equality of two normalised identities; empty never matches."""
    left, right = normalize_identity(a), normalize_identity(b)
    if not left or not right:
        return False
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


class CreatorLookupError(RuntimeError):
    """The Apps API could not say who created this app.

    ``reason`` is the technical detail; ``help`` is what the claim screen says.
    """

    def __init__(self, reason: str, help: SetupHelp = setup_help.CREATOR_UNKNOWN) -> None:
        super().__init__(reason)
        self.reason = reason
        self.help = help


@dataclass(frozen=True, slots=True)
class BoundOwner:
    """The install's owner: X-Forwarded-User must match ``proxy_user``, JWT sub ``user_name``."""

    proxy_user: str
    user_name: str
    source: Literal["config", "claim"]

    def matches_forwarded_user(self, forwarded_user: object) -> bool:
        return identities_equal(forwarded_user, self.proxy_user)

    def matches_subject(self, sub: object) -> bool:
        return identities_equal(sub, self.user_name)


@dataclass(frozen=True, slots=True)
class ClaimResult:
    outcome: ClaimOutcome
    owner: BoundOwner | None = None


class InstallOwnerBinding:
    """Who owns this install, shared by the main TCP app and the Path A socket app."""

    def __init__(
        self,
        *,
        config_owner: BoundOwner | None = None,
        config_workspace_user: str = "",
        db: DbTarget | None = None,
        creator: str | None = None,
        claimed: BoundOwner | None = None,
        claimed_creator: str | None = None,
        unavailable_reason: str | None = None,
        unavailable_help: SetupHelp = setup_help.UNKNOWN,
        workspace_id: str | None = None,
        refresh_interval_s: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config_owner = config_owner
        self._config_workspace_user = config_workspace_user
        self._db = db
        self._creator = creator
        self._claimed = claimed
        self._claimed_creator = claimed_creator
        self._unavailable_reason = unavailable_reason
        self._unavailable_help = unavailable_help
        self._workspace_id = normalize_identity(workspace_id) or None
        self._refresh_interval_s = refresh_interval_s
        self._clock = clock
        self._last_refresh = float("-inf")
        self._refresh_lock = asyncio.Lock()

    # --- construction -------------------------------------------------------------------------

    @staticmethod
    def _config_owner_from(settings: Settings) -> BoundOwner | None:
        if not settings.owner_user:
            return None
        return BoundOwner(
            proxy_user=settings.owner_user.strip(),
            user_name=(settings.jwks_subject or settings.owner_user).strip(),
            source="config",
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> InstallOwnerBinding:
        """The configured owner, or (no database to record a claim in) an unclaimable install."""
        config_owner = cls._config_owner_from(settings)
        if config_owner is not None:
            return cls(
                config_owner=config_owner,
                config_workspace_user=(settings.jwks_subject or settings.owner_user).strip(),
            )
        return cls(
            unavailable_reason=(
                "No database connection is set (no PGHOST from a Lakebase database resource), so "
                "PartyFact cannot record who claimed this install."
            ),
            unavailable_help=setup_help.NO_DATABASE,
            workspace_id=settings.workspace_id,
        )

    @classmethod
    def locked(
        cls, reason: str, settings: Settings, help: SetupHelp = setup_help.UNKNOWN
    ) -> InstallOwnerBinding:
        """Closed to everyone, a configured owner included, showing ``help`` and ``reason``.

        For a boot that cannot run safely at all (#195: no credential-encryption key).
        """
        return cls(
            unavailable_reason=reason, unavailable_help=help, workspace_id=settings.workspace_id
        )

    @classmethod
    async def boot(
        cls,
        settings: Settings,
        *,
        db: DbTarget,
        creator_lookup: CreatorLookup | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> InstallOwnerBinding:
        """Load the binding at boot: configured owner, stored claim, or the creator to claim."""
        if settings.owner_user:
            return cls.from_settings(settings)
        common: dict[str, Any] = {"db": db, "workspace_id": settings.workspace_id}
        row = await _load_row(db)
        if row is not None:
            owner, creator = row
            return cls(claimed=owner, claimed_creator=creator, **common)
        lookup = creator_lookup or apps_api_creator_lookup()
        try:
            creator = await _lookup_with_retries(lookup, sleep)
        except CreatorLookupError as exc:
            # The reason carries an exception type and a checked error code, never a body
            logger.warning("Install owner: creator lookup failed, install locked: %s", exc.reason)
            return cls(unavailable_reason=exc.reason, unavailable_help=exc.help, **common)
        problem = _unclaimable_creator(creator)
        if problem is not None:
            reason, help_ = problem
            return cls(unavailable_reason=reason, unavailable_help=help_, **common)
        return cls(creator=creator.strip(), **common)

    # --- state ---------------------------------------------------------------------------------

    @property
    def state(self) -> BindingState:
        if self._config_owner is not None:
            return "config"
        if self._claimed is not None:
            return "claimed"
        if self._unavailable_reason is not None:
            return "unavailable"
        return "unclaimed"

    @property
    def creator(self) -> str | None:
        """Who may claim (unclaimed), or who did (claimed); None when configured or unknown."""
        return self._claimed_creator or self._creator

    @property
    def unavailable_reason(self) -> str | None:
        return self._unavailable_reason if self.state == "unavailable" else None

    @property
    def unavailable_help(self) -> SetupHelp | None:
        return self._unavailable_help if self.state == "unavailable" else None

    @property
    def workspace_user(self) -> str:
        """The owner's workspace userName as the workspace spells it ('' when unknown)."""
        if self._config_owner is not None:
            return self._config_workspace_user
        return (self.creator or "").strip()

    def cached_owner(self) -> BoundOwner | None:
        return self._config_owner or self._claimed

    async def owner(self) -> BoundOwner | None:
        """The bound owner, or None (fail closed) while unclaimed.

        Before a claim the row is re-read at most once per ``refresh_interval_s``, so a claim
        made by another instance (a redeploy overlap) is seen without a restart.
        """
        cached = self.cached_owner()
        if cached is not None or self._db is None or self.state != "unclaimed":
            return cached
        if self._clock() - self._last_refresh < self._refresh_interval_s:
            return None
        async with self._refresh_lock:
            if self._claimed is None and (
                self._clock() - self._last_refresh >= self._refresh_interval_s
            ):
                self._last_refresh = self._clock()
                try:
                    row = await _load_row(self._db)
                except Exception as exc:  # the DB is down: stay unclaimed, i.e. closed
                    logger.warning("Install owner: refresh failed (%s)", type(exc).__name__)
                    row = None
                if row is not None:
                    self._claimed, self._claimed_creator = row
        return self._claimed

    # --- claim ---------------------------------------------------------------------------------

    def claimant(self, forwarded_user: str, verified_sub: str | None) -> tuple[str, str] | None:
        """``(proxy_user, user_name)`` when this request proves it is the creator, else None.

        Proof is always the verified JWT ``sub``: a header alone never claims. Behind the Apps
        proxy (workspace id known) the header must be a proxy id from this workspace, so a
        creator-token holder inside the container cannot pin a made-up username-form id.
        """
        creator = normalize_identity(self._creator)
        header = normalize_identity(forwarded_user)
        sub = normalize_identity(verified_sub)
        if not creator or not header or not sub:
            return None
        # ASCII only: Python and Postgres lowercase non-ASCII text differently
        if not (header.isascii() and sub.isascii()):
            return None
        if not identities_equal(sub, creator) or not _USER_NAME_RE.match(sub):
            return None
        proxy = PROXY_ID_RE.match(header)
        if self._workspace_id is not None:
            if proxy is None or proxy.group(2) != self._workspace_id:
                return None
        elif proxy is None and not identities_equal(header, sub):
            return None
        return header, sub

    async def claim(self, *, forwarded_user: str, verified_sub: str | None) -> ClaimResult:
        """Claim the install for this request's identity. The database decides who wins."""
        if self._config_owner is not None:
            return ClaimResult("owner_fixed", self._config_owner)
        existing = await self.owner()
        if self.state == "unavailable" or self._db is None:
            return ClaimResult("unavailable")
        claimant = self.claimant(forwarded_user, verified_sub)
        if claimant is None:
            emit_security_audit(
                "install_claim_refused",
                actor=normalize_identity(verified_sub or forwarded_user)[:256] or None,
            )
            return ClaimResult("not_your_install", existing)
        proxy_user, user_name = claimant
        if existing is None:
            async with acquire_connection(self._db) as conn:
                cur = await conn.execute(
                    """
                    INSERT INTO codaf.install_owner (id, proxy_user, user_name, creator)
                    VALUES (1, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    RETURNING proxy_user
                    """,
                    (proxy_user, user_name, self._creator),
                )
                won = await cur.fetchone() is not None
            row = await _load_row(self._db)
            if row is None:  # cannot happen after a committed insert; stay closed if it does
                return ClaimResult("unavailable")
            self._claimed, self._claimed_creator = row
            existing = self._claimed
            if won:
                emit_security_audit(
                    "install_claimed", actor=user_name, details={"proxy_user": proxy_user}
                )
                return ClaimResult("claimed", existing)
        if existing.matches_forwarded_user(proxy_user) and existing.matches_subject(user_name):
            return ClaimResult("already_yours", existing)
        return ClaimResult("not_your_install", existing)


async def _load_row(db: DbTarget) -> tuple[BoundOwner, str] | None:
    async with acquire_connection(db) as conn:
        cur = await conn.execute(
            "SELECT proxy_user, user_name, creator FROM codaf.install_owner WHERE id = 1"
        )
        row = await cur.fetchone()
    if row is None:
        return None
    return BoundOwner(proxy_user=row[0], user_name=row[1], source="claim"), str(row[2])


async def _lookup_with_retries(
    lookup: CreatorLookup, sleep: Callable[[float], Awaitable[None]]
) -> str:
    for delay in (*_BOOT_LOOKUP_DELAYS_S, None):
        try:
            return await lookup()
        except CreatorLookupError:
            if delay is None:
                raise
        await sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


def _unclaimable_creator(creator: object) -> tuple[str, SetupHelp] | None:
    """Why this creator can never claim: the technical reason and the words, or None."""
    value = creator.strip() if isinstance(creator, str) else ""
    if not value:
        return "The Apps API reported no creator for this app.", setup_help.CREATOR_MISSING
    if _SP_APPLICATION_ID_RE.match(value):
        return (
            "The Apps API reported a service principal as this app's creator, and a service "
            "principal cannot sign in to claim it.",
            setup_help.CREATOR_NOT_A_PERSON,
        )
    if not _USER_NAME_RE.match(normalize_identity(value)):
        return (
            "The Apps API reported a creator that is not a workspace user name.",
            setup_help.CREATOR_MISSING,
        )
    return None


# --- The Apps API lookup (app service principal, Databricks SDK) ------------------------------

_LOOKUP_TIMEOUT_S = 20.0


def app_service_principal_client(
    env: Mapping[str, str] | None = None,
) -> Callable[[], Any] | None:
    """A factory for an SDK ``WorkspaceClient`` acting as the app service principal.

    ``None`` when the Apps runtime's SP credentials (``DATABRICKS_HOST``, ``DATABRICKS_CLIENT_ID``,
    ``DATABRICKS_CLIENT_SECRET``) are not all set. The SDK does the OAuth, so no scope string is
    written here.
    """
    source = os.environ if env is None else env
    host = (source.get("DATABRICKS_HOST") or "").strip()
    client_id = (source.get("DATABRICKS_CLIENT_ID") or "").strip()
    client_secret = (source.get("DATABRICKS_CLIENT_SECRET") or "").strip()
    if not (host and client_id and client_secret):
        return None

    def _client() -> Any:
        from databricks.sdk import WorkspaceClient
        from databricks.sdk.config import Config

        # The timeouts are Config fields; WorkspaceClient(...) itself rejects them (TypeError).
        return WorkspaceClient(
            config=Config(
                host=host if host.startswith(("http://", "https://")) else f"https://{host}",
                client_id=client_id,
                client_secret=client_secret,
                auth_type="oauth-m2m",
                http_timeout_seconds=10,
                retry_timeout_seconds=15,
            )
        )

    return _client


def apps_api_creator_lookup(
    env: Mapping[str, str] | None = None,
    *,
    client_factory: Callable[[], Any] | None = None,
) -> CreatorLookup:
    """``GET /api/2.0/apps/{DATABRICKS_APP_NAME}`` as the app service principal -> ``creator``.

    The SDK does the service principal's OAuth (``DATABRICKS_CLIENT_ID`` / ``_SECRET``, set by
    the Apps runtime). Errors become a :class:`CreatorLookupError` whose reason names the
    status, never a token or the response body.
    """
    source = os.environ if env is None else env
    app_name = (source.get("DATABRICKS_APP_NAME") or "").strip()
    factory = client_factory or app_service_principal_client(source)

    async def lookup() -> str:
        if not app_name:
            raise CreatorLookupError(
                "DATABRICKS_APP_NAME is not set, so PartyFact cannot ask the Apps API who "
                "created this app (is it running as a Databricks App?).",
                setup_help.NOT_IDENTIFIED,
            )
        if factory is None:
            raise CreatorLookupError(
                "The app service principal's credentials (DATABRICKS_HOST, DATABRICKS_CLIENT_ID, "
                "DATABRICKS_CLIENT_SECRET) are not set, so PartyFact cannot call the Apps API.",
                setup_help.NOT_IDENTIFIED,
            )

        make_client = factory

        def _get() -> Any:
            return make_client().apps.get(name=app_name).creator

        try:
            creator = await asyncio.wait_for(asyncio.to_thread(_get), _LOOKUP_TIMEOUT_S)
        except TimeoutError as exc:
            raise CreatorLookupError(
                f"The Apps API did not answer within {_LOOKUP_TIMEOUT_S:.0f} s when PartyFact "
                f"asked who created app '{app_name}'."
            ) from exc
        except Exception as exc:
            from databricks.sdk.errors import PermissionDenied

            denied = isinstance(exc, PermissionDenied)
            raise CreatorLookupError(
                _describe_apps_api_error(exc, app_name),
                setup_help.CREATOR_FORBIDDEN if denied else setup_help.CREATOR_UNKNOWN,
            ) from exc
        return creator if isinstance(creator, str) else ""

    return lookup


def _describe_apps_api_error(exc: Exception, app_name: str) -> str:
    from databricks.sdk.errors import DatabricksError, NotFound, PermissionDenied

    if isinstance(exc, PermissionDenied):
        return (
            f"The app's service principal is not allowed to read app '{app_name}' (the Apps API "
            "answered 403 PERMISSION_DENIED). A workspace admin can give the service principal "
            "Can Use on this app."
        )
    if isinstance(exc, NotFound):
        return f"The Apps API has no app named '{app_name}' (404 NOT_FOUND)."
    if isinstance(exc, DatabricksError):
        code = getattr(exc, "error_code", None) or "error"
        safe_code = code if re.fullmatch(r"[A-Z_]{1,40}", str(code)) else "error"
        return (
            f"The Apps API call for app '{app_name}' failed ({type(exc).__name__}, {safe_code})."
        )
    return f"The Apps API call for app '{app_name}' failed ({type(exc).__name__})."
