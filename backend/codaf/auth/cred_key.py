"""Credential-encryption key bootstrap (#195, PartyFact spec §6.5, §4 prerequisite 6).

The AEAD key that seals ``codaf.credentials`` (and, through ``derive_keyring``, the row-HMAC keys
that sign MCP write approvals) never lives in Lakebase next to the ciphertext. In order:

1. ``CODAF_CRED_KEY`` when set (a DAB deploy wires it from the bound ``codaf-cred-key`` secret, or
   a test passes it). Development mode without one gets a throwaway key.
2. A secret resource named ``codaf-cred-key`` bound to the app (found through the Apps API, read
   with the Secrets API). A bound resource always wins; if it is bound but unreadable, boot stops
   rather than switch keys.
3. The app's own scope ``partyfact-<app>``, key ``cred-key``: read if it exists. Only a positive
   "not found" lets the app service principal create the scope and generate 32 random bytes there,
   under a Postgres advisory lock so two booting instances cannot write two different keys. The
   key is read back before use.
4. Otherwise :class:`CredKeyUnavailableError`: the claim screen shows its ``reason``, which names
   the missing admin prerequisite. Nothing opens.

When a key from 1 or 2 wins and the app scope also holds a key, that key joins the ring as
``pf1`` (decrypt and verify only), so rows sealed before an admin bound a resource stay readable.

The key value is never logged, returned in an error, or put in a repr.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import logging
import os
import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from codaf.auth import setup_help
from codaf.auth.cred_store import CredentialStoreError, _parse_key_spec, derive_key_checks
from codaf.auth.setup_help import SetupHelp
from codaf.db.pool import DbTarget, acquire_connection

logger = logging.getLogger(__name__)

CRED_KEY_RESOURCE = "codaf-cred-key"
APP_SCOPE_PREFIX = "partyfact-"
APP_SCOPE_KEY = "cred-key"
APP_KEY_ID = "pf1"
KEY_BYTES = 32
# Worker 0x…0001, Omnigent supervisor 0x…0002 (codaf.db.leader); this one serialises key creation.
CRED_KEY_ADVISORY_LOCK_KEY = 0x434F44410003
_RETRY_DELAYS_S = (0.5, 1.5)

KeySource = Literal["explicit", "env", "dev", "bound_resource", "app_scope"]
LockFactory = Callable[[], AbstractAsyncContextManager[Any]]

_ADMIN_FIX = (
    f"A workspace admin can create a secret holding a random key (for example 32 random bytes, "
    f"base64-encoded), add it to this app as the secret resource '{CRED_KEY_RESOURCE}' with Can "
    "read, and restart the app."
)


class CredKeyUnavailableError(RuntimeError):
    """No usable credential-encryption key.

    ``reason`` is the technical detail (key-free); ``help`` is what the claim screen says.
    """

    def __init__(self, reason: str, help: SetupHelp = setup_help.UNKNOWN) -> None:
        super().__init__(reason)
        self.reason = reason
        self.help = help


class SecretNotFound(LookupError):
    """The scope or the key does not exist (a positive answer, not a failure)."""


class SecretForbidden(PermissionError):
    """The app service principal may not do this."""


class SecretsBackend(Protocol):
    """The Secrets API and the one Apps API read the resolver needs, as the app SP."""

    async def bound_resource(self, resource_name: str) -> tuple[str, str] | None: ...

    async def get_secret(self, scope: str, key: str) -> bytes: ...

    async def create_scope(self, scope: str) -> None: ...

    async def put_secret(self, scope: str, key: str, value: bytes) -> None: ...


@dataclass(frozen=True, slots=True)
class ResolvedCredKey:
    spec: str = field(repr=False)
    source: KeySource


def app_scope_name(app_name: str) -> str:
    return f"{APP_SCOPE_PREFIX}{app_name}"


def _describe(exc: BaseException) -> str:
    """The error's type and checked code, never its message (it could echo a request)."""
    code = getattr(exc, "error_code", None)
    if isinstance(code, str) and re.fullmatch(r"[A-Z_]{1,40}", code):
        return f"{type(exc).__name__}, {code}"
    return type(exc).__name__


def _kids(spec: str) -> set[str]:
    try:
        return {kid for kid, _ in _parse_key_spec(spec)}
    except CredentialStoreError:
        return set()


def _app_key_spec(raw: bytes, scope: str) -> str:
    if len(raw) != KEY_BYTES:
        raise CredKeyUnavailableError(
            f"The secret '{APP_SCOPE_KEY}' in scope '{scope}' is not a {KEY_BYTES}-byte key. "
            "PartyFact never overwrites an existing key, because that would make its encrypted "
            "data unreadable. Delete that secret only if nothing was encrypted with it, then "
            "restart the app.",
            setup_help.KEY_MALFORMED,
        )
    return f"{APP_KEY_ID}:{raw.hex()}"


async def _read_with_retries(
    backend: SecretsBackend,
    scope: str,
    key: str,
    delays: tuple[float, ...],
    sleep: Callable[[float], Awaitable[None]],
) -> bytes:
    """``SecretNotFound`` and ``SecretForbidden`` are answers; retry only the other failures."""
    for delay in (*delays, None):
        try:
            return await backend.get_secret(scope, key)
        except (SecretNotFound, SecretForbidden):
            raise
        except Exception:
            if delay is None:
                raise
        await sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


async def _with_app_scope_key(
    spec: str, backend: SecretsBackend | None, app_name: str
) -> str:
    """Add the app-scope key (read only, never created) to a winning ring as ``pf1``.

    Only a positive not-found leaves it out: dropping a key that exists would orphan its rows.
    """
    if backend is None or not app_name or APP_KEY_ID in _kids(spec):
        return spec
    scope = app_scope_name(app_name)
    raw = await _read_app_scope(backend, scope, _RETRY_DELAYS_S, asyncio.sleep)
    if raw is None:
        return spec
    return f"{spec},{_app_key_spec(raw, scope)}"


async def resolve_cred_key(
    *,
    app_name: str,
    backend: SecretsBackend | None,
    explicit: str | None = None,
    env: Mapping[str, str] | None = None,
    dev_mode: bool = False,
    lock: LockFactory | None = None,
    retry_delays_s: tuple[float, ...] = _RETRY_DELAYS_S,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> ResolvedCredKey:
    """Find (or, on first boot, create) the credential-encryption key. See the module doc."""
    source_env = os.environ if env is None else env
    if explicit:
        return ResolvedCredKey(explicit, "explicit")
    from_env = (source_env.get("CODAF_CRED_KEY") or "").strip()
    if from_env:
        spec = await _with_app_scope_key(from_env, backend, app_name)
        return ResolvedCredKey(spec, "env")
    if dev_mode:
        return ResolvedCredKey(secrets.token_hex(32), "dev")
    if backend is None or not app_name:
        raise CredKeyUnavailableError(
            "CODAF_CRED_KEY is not set and PartyFact is not running as a Databricks App (no "
            "DATABRICKS_APP_NAME or service principal credentials), so it cannot set up its "
            "credential-encryption key. " + _ADMIN_FIX,
            setup_help.NOT_IDENTIFIED,
        )

    # 2. A bound resource always wins.
    try:
        bound = await backend.bound_resource(CRED_KEY_RESOURCE)
    except Exception as exc:
        raise CredKeyUnavailableError(
            f"PartyFact could not ask the Apps API whether a secret resource '{CRED_KEY_RESOURCE}' "
            f"is bound to app '{app_name}' ({_describe(exc)}). A workspace admin can give the "
            "app's service principal Can use on this app, then restart it.",
            setup_help.KEY_LOOKUP_FAILED,
        ) from exc
    if bound is not None:
        b_scope, b_key = bound
        try:
            raw = await _read_with_retries(backend, b_scope, b_key, retry_delays_s, sleep)
            bound_spec = raw.decode("utf-8").strip()
            _parse_key_spec(bound_spec)
        except Exception as exc:
            raise CredKeyUnavailableError(
                f"The secret resource '{CRED_KEY_RESOURCE}' is bound to this app, but PartyFact "
                f"could not read a key from it ({_describe(exc)}). Give the app's service "
                "principal Can read on that secret and check it is not empty, then restart the "
                "app. PartyFact does not use another key while one is bound, so no encrypted data "
                "is lost.",
                setup_help.KEY_RESOURCE_UNREADABLE,
            ) from exc
        logger.info("Credential key: bound secret resource %s", CRED_KEY_RESOURCE)
        spec = await _with_app_scope_key(bound_spec, backend, app_name)
        return ResolvedCredKey(spec, "bound_resource")

    # 3. The app's own scope.
    scope = app_scope_name(app_name)
    existing = await _read_app_scope(backend, scope, retry_delays_s, sleep)
    if existing is not None:
        logger.info("Credential key: app secret scope %s", scope)
        return ResolvedCredKey(_app_key_spec(existing, scope), "app_scope")

    async with lock() if lock is not None else contextlib.nullcontext():
        # Re-read under the lock: another instance may have just created it.
        existing = await _read_app_scope(backend, scope, retry_delays_s, sleep)
        if existing is None:
            try:
                await backend.create_scope(scope)
                await backend.put_secret(scope, APP_SCOPE_KEY, secrets.token_bytes(KEY_BYTES))
            except Exception as exc:
                raise CredKeyUnavailableError(
                    f"PartyFact has no credential-encryption key. Its service principal could "
                    f"not create the secret scope '{scope}' and generate a key there "
                    f"({_describe(exc)}), and no secret resource named '{CRED_KEY_RESOURCE}' is "
                    f"bound to the app. {_ADMIN_FIX}",
                    setup_help.KEY_NOT_CREATED,
                ) from exc
            # Read back: the stored value, not our copy, is the key.
            existing = await _read_app_scope(backend, scope, retry_delays_s, sleep)
            if existing is None:
                raise CredKeyUnavailableError(
                    f"PartyFact wrote a key to secret scope '{scope}' but could not read it back. "
                    f"Restart the app. If this repeats: {_ADMIN_FIX}",
                    setup_help.KEY_NOT_READ_BACK,
                )
            logger.info("Credential key: created app secret scope %s", scope)
    return ResolvedCredKey(_app_key_spec(existing, scope), "app_scope")


async def _read_app_scope(
    backend: SecretsBackend,
    scope: str,
    delays: tuple[float, ...],
    sleep: Callable[[float], Awaitable[None]],
) -> bytes | None:
    """The stored key, or None only when the API says it does not exist."""
    try:
        return await _read_with_retries(backend, scope, APP_SCOPE_KEY, delays, sleep)
    except SecretNotFound:
        return None
    except Exception as exc:
        raise CredKeyUnavailableError(
            f"PartyFact could not read its credential-encryption key from secret scope '{scope}' "
            f"({_describe(exc)}). It will not generate a new key, because that would make its "
            f"encrypted data unreadable. Give the app's service principal Can read on '{scope}' "
            f"(its key is '{APP_SCOPE_KEY}'), then restart the app.",
            setup_help.KEY_NOT_READABLE,
        ) from exc


async def verify_key_checks(db: DbTarget, spec: str) -> None:
    """Refuse a key ring that cannot open the data already sealed in this install's database.

    ``codaf.cred_key_checks`` keeps, per key id, an HKDF check value of the key (never the key;
    it reveals no more than the ciphertext rows already do). Every recorded id must be in the
    ring with the same key: a replaced secret, an added, changed or removed ``codaf-cred-key``
    binding, or a second instance that booted with another key all lock the install instead of
    silently orphaning rows. New ids are recorded; the database picks one winner per id.
    """
    checks = derive_key_checks(spec)
    async with acquire_connection(db) as conn:
        _raise_on_mismatch(checks, await _recorded_key_checks(conn))  # record nothing if wrong
        for kid, kcv in checks.items():
            await conn.execute(
                "INSERT INTO codaf.cred_key_checks (key_id, kcv) VALUES (%s, %s) "
                "ON CONFLICT (key_id) DO NOTHING",
                (kid, kcv),
            )
        # Again after inserting: a concurrent first boot with another key may have won an id
        _raise_on_mismatch(checks, await _recorded_key_checks(conn))


async def _recorded_key_checks(conn: Any) -> dict[str, str]:
    cur = await conn.execute("SELECT key_id, kcv FROM codaf.cred_key_checks")
    return {str(kid): str(kcv) for kid, kcv in await cur.fetchall()}


def _raise_on_mismatch(checks: dict[str, str], recorded: dict[str, str]) -> None:
    bad = sorted(
        kid
        for kid, kcv in recorded.items()
        if kid not in checks or not hmac.compare_digest(checks[kid], kcv)
    )
    if bad:
        ids = ", ".join(f"'{kid}'" for kid in bad)
        raise CredKeyUnavailableError(
            f"The credential-encryption key for key id {ids} is missing or is not the key that "
            "sealed this install's data: a secret was replaced, or the "
            f"'{CRED_KEY_RESOURCE}' binding was added, changed or removed. PartyFact stays locked "
            "rather than lose that data. Restore the original key and restart the app. If it is "
            "gone for good, support can accept the loss of what it sealed by deleting those rows "
            "from codaf.cred_key_checks as the app's service principal, then restarting.",
            setup_help.KEY_CHANGED,
        )


@contextlib.asynccontextmanager
async def postgres_advisory_lock(
    db: DbTarget, key: int = CRED_KEY_ADVISORY_LOCK_KEY, *, timeout_s: int = 60
) -> AsyncIterator[None]:
    """Hold a transaction-scoped advisory lock; it is released at commit or on a dropped link."""
    async with acquire_connection(db) as conn, conn.transaction():
        await conn.execute(f"SET LOCAL lock_timeout = '{int(timeout_s)}s'")
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
        yield


# --- The SDK backend (app service principal) ----------------------------------------------------


class SdkSecretsBackend:
    """Secrets API + ``apps.get`` through the Databricks SDK as the app service principal."""

    def __init__(
        self, client_factory: Callable[[], Any], app_name: str, *, read_timeout_s: float = 30.0
    ) -> None:
        self._factory = client_factory
        self._app_name = app_name
        self._read_timeout_s = read_timeout_s
        self._client: Any = None

    def _w(self) -> Any:
        if self._client is None:
            self._client = self._factory()
        return self._client

    async def _call(self, fn: Callable[[], Any], *, write: bool = False) -> Any:
        """Run one SDK call in a thread.

        Reads give up after ``read_timeout_s``. Writes are awaited until the SDK returns (its
        own HTTP timeouts bound them): abandoning an in-flight ``put_secret`` would release the
        creation lock while the write could still land over another instance's key.
        """
        from databricks.sdk.errors import PermissionDenied, ResourceDoesNotExist

        try:
            if write:
                return await asyncio.to_thread(fn)
            return await asyncio.wait_for(asyncio.to_thread(fn), self._read_timeout_s)
        except ResourceDoesNotExist as exc:
            # Only RESOURCE_DOES_NOT_EXIST means "absent"; another 404 (ENDPOINT_NOT_FOUND, a
            # proxy) is a failure, so it can never lead to a new key
            raise SecretNotFound(_describe(exc)) from exc
        except PermissionDenied as exc:
            raise SecretForbidden(_describe(exc)) from exc

    async def bound_resource(self, resource_name: str) -> tuple[str, str] | None:
        app = await self._call(lambda: self._w().apps.get(name=self._app_name))
        for res in getattr(app, "resources", None) or []:
            secret = getattr(res, "secret", None)
            if getattr(res, "name", None) == resource_name and secret is not None:
                return str(secret.scope), str(secret.key)
        return None

    async def get_secret(self, scope: str, key: str) -> bytes:
        resp = await self._call(lambda: self._w().secrets.get_secret(scope=scope, key=key))
        return base64.b64decode(resp.value or "")

    async def create_scope(self, scope: str) -> None:
        from databricks.sdk.errors import ResourceAlreadyExists

        try:
            await self._call(lambda: self._w().secrets.create_scope(scope=scope), write=True)
        except ResourceAlreadyExists:
            pass

    async def put_secret(self, scope: str, key: str, value: bytes) -> None:
        encoded = base64.b64encode(value).decode("ascii")
        await self._call(
            lambda: self._w().secrets.put_secret(scope=scope, key=key, bytes_value=encoded),
            write=True,
        )
