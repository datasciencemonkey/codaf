"""The terminal bearer-mode knob (#122): `obo` plus modes supplied by registered auth plugins.

Core stays neutral: it never names a plugin mode. A plugin (loaded via the `codaf.auth_plugins`
entry point, never in Marketplace builds) registers a `TerminalAuthMode`, and calls
`activate(...)` / `revert_to_obo()` on this controller to swap the one `TerminalBearerSource` seam.
With no plugin registered the knob is absent and OBO is the only mode.

The selected mode id is persisted per owner in `codaf.terminal_auth_mode` (row-HMAC'd like the
other owner rows), so an unattended mode survives restarts and redeploys. A row that fails its HMAC,
or names a mode no installed plugin provides, fails closed to OBO.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Protocol, runtime_checkable

from codaf.auth.cred_store import (
    RowIntegrityError,
    compute_row_hmac_ring,
    verify_row_hmac_ring,
)
from codaf.db.pool import DbTarget, acquire_connection
from codaf.terminal.bearer_source import (
    OBO_MODE,
    OBO_USER_API_SCOPES,
    BearerSource,
    TerminalBearerSource,
)

logger = logging.getLogger(__name__)

OBO_MODE_ID = "obo"
TERMINAL_AUTH_MODE_HMAC_DOMAIN = "codaf.terminal_auth_mode"
_MODE_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")


class TerminalAuthModeError(RuntimeError):
    """A plugin refused an owner action; ``str(exc)`` is a short, owner-facing sentence."""


class UnknownTerminalAuthModeError(LookupError):
    """No registered mode has that id (only this maps to 404, not a plugin's own KeyError)."""


@runtime_checkable
class TerminalAuthMode(Protocol):
    """An alternative terminal bearer mode contributed by an auth plugin."""

    mode_id: str
    label: str

    def bind(self, controller: TerminalAuthModes) -> None: ...

    async def knob_status(self) -> dict[str, Any]: ...

    async def turn_on(self) -> None: ...

    async def turn_off(self) -> None: ...

    async def forget(self) -> None: ...

    async def resume(self) -> None: ...


class TerminalAuthModeStore(Protocol):
    async def get(self, owner_user: str) -> str | None: ...

    async def set(self, owner_user: str, mode_id: str) -> None: ...


class InMemoryTerminalAuthModeStore:
    """Dev/test store (a restart forgets the choice)."""

    def __init__(self) -> None:
        self._rows: dict[str, str] = {}

    async def get(self, owner_user: str) -> str | None:
        return self._rows.get(owner_user)

    async def set(self, owner_user: str, mode_id: str) -> None:
        self._rows[owner_user] = mode_id


class PostgresTerminalAuthModeStore:
    """`codaf.terminal_auth_mode`: one row-HMAC'd row per owner."""

    def __init__(
        self,
        conn: DbTarget,
        *,
        hmac_keys: dict[str, bytes],
        active_hmac_key_id: str,
    ) -> None:
        if active_hmac_key_id not in hmac_keys:
            raise ValueError("active_hmac_key_id must be in hmac_keys")
        self._conn = conn
        self._keys = dict(hmac_keys)
        self._active = active_hmac_key_id

    async def get(self, owner_user: str) -> str | None:
        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                "SELECT mode_id, row_hmac FROM codaf.terminal_auth_mode WHERE owner_user = %s",
                (owner_user,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        mode_id = str(row[0])
        verify_row_hmac_ring(
            self._keys, TERMINAL_AUTH_MODE_HMAC_DOMAIN, (owner_user, mode_id), row[1]
        )
        return mode_id

    async def set(self, owner_user: str, mode_id: str) -> None:
        mac = compute_row_hmac_ring(
            self._active,
            self._keys[self._active],
            TERMINAL_AUTH_MODE_HMAC_DOMAIN,
            (owner_user, mode_id),
        )
        async with acquire_connection(self._conn) as db:
            await db.execute(
                """
                INSERT INTO codaf.terminal_auth_mode (owner_user, mode_id, row_hmac)
                VALUES (%s, %s, %s)
                ON CONFLICT (owner_user) DO UPDATE
                SET mode_id = EXCLUDED.mode_id,
                    row_hmac = EXCLUDED.row_hmac,
                    updated_at = NOW()
                """,
                (owner_user, mode_id, mac),
            )


class TerminalAuthModes:
    """Owns which bearer mode the terminal seam serves, and remembers the owner's choice."""

    def __init__(
        self,
        seam: TerminalBearerSource,
        *,
        obo_source: BearerSource,
        store: TerminalAuthModeStore,
        owner_user: str,
    ) -> None:
        self._seam = seam
        self._obo_source = obo_source
        self._store = store
        self._owner = owner_user
        self._modes: dict[str, TerminalAuthMode] = {}
        self._selected = OBO_MODE_ID

    # ----------------------------------------------------------------- registration
    def register(self, mode: TerminalAuthMode) -> None:
        mode_id = str(getattr(mode, "mode_id", ""))
        if mode_id == OBO_MODE_ID or not _MODE_ID_RE.match(mode_id):
            raise ValueError(f"Invalid terminal auth mode id: {mode_id!r}")
        if mode_id in self._modes:
            raise ValueError(f"Terminal auth mode {mode_id!r} is already registered")
        self._modes[mode_id] = mode
        mode.bind(self)

    @property
    def has_modes(self) -> bool:
        return bool(self._modes)

    @property
    def selected(self) -> str:
        return self._selected

    def _mode(self, mode_id: str) -> TerminalAuthMode:
        mode = self._modes.get(mode_id)
        if mode is None:
            raise UnknownTerminalAuthModeError(f"Unknown terminal auth mode: {mode_id!r}")
        return mode

    # ----------------------------------------------------------------- seam swaps (plugin API)
    async def activate(
        self, mode_id: str, source: BearerSource, *, scopes: tuple[str, ...]
    ) -> None:
        """Serve ``source`` to every terminal consumer and remember the choice."""
        mode = self._mode(mode_id)
        self._selected = mode_id
        self._seam.use(source, mode=mode.label, scopes=tuple(scopes))
        await self._persist(mode_id)

    def use_obo_source(self, source: BearerSource) -> None:
        """Replace what "OBO" serves (e.g. OBO-only once a plugin offers an unattended mode)."""
        self._obo_source = source
        if self._selected == OBO_MODE_ID:
            self._seam.use(source, mode=OBO_MODE, scopes=OBO_USER_API_SCOPES)

    async def revert_to_obo(self) -> None:
        """Back to OBO now; the choice MUST be durable or a reboot would resume the plugin mode."""
        self._selected = OBO_MODE_ID
        self._seam.use(self._obo_source, mode=OBO_MODE, scopes=OBO_USER_API_SCOPES)
        if not await self._persist(OBO_MODE_ID):
            raise TerminalAuthModeError(
                "Switched to OBO, but the choice couldn't be saved. Turn it off again so it "
                "sticks after a restart."
            )

    async def _persist(self, mode_id: str, *, attempts: int = 3) -> bool:
        for attempt in range(attempts):
            try:
                await self._store.set(self._owner, mode_id)
                return True
            except Exception:
                if attempt == attempts - 1:
                    # The live seam already switched; durability across a restart is at stake.
                    logger.exception("Could not persist the terminal auth mode choice")
        return False

    # ----------------------------------------------------------------- owner actions
    async def select(self, mode_id: str) -> None:
        if mode_id == OBO_MODE_ID:
            # OFF reverts to OBO immediately, even if a plugin's teardown misbehaves.
            for mode in self._modes.values():
                try:
                    await mode.turn_off()
                except Exception:
                    logger.exception("Terminal auth mode %s failed to turn off", mode.mode_id)
            await self.revert_to_obo()
            return
        await self._mode(mode_id).turn_on()

    async def forget(self, mode_id: str) -> None:
        mode = self._mode(mode_id)
        try:
            await mode.forget()
        finally:
            if self._selected == mode_id:
                await self.revert_to_obo()

    async def restore(self) -> None:
        """At boot: resume the persisted mode if its plugin is installed, else stay on OBO."""
        try:
            persisted = await self._store.get(self._owner)
        except RowIntegrityError:
            logger.warning("terminal auth mode row failed its HMAC check; staying on OBO")
            return
        except Exception:
            logger.exception("Could not read the persisted terminal auth mode; staying on OBO")
            return
        if not persisted or persisted == OBO_MODE_ID or persisted not in self._modes:
            return
        try:
            await self._modes[persisted].resume()
        except Exception:
            logger.exception("Terminal auth mode %s failed to resume", persisted)

    # ----------------------------------------------------------------- status
    async def knob(self) -> dict[str, Any] | None:
        """The bar's knob, or None when no plugin contributed a mode (Marketplace)."""
        if not self._modes:
            return None
        options: list[dict[str, Any]] = [{"id": OBO_MODE_ID, "label": OBO_MODE}]
        for mode_id, mode in self._modes.items():
            try:
                status = dict(await mode.knob_status())
            except Exception:
                logger.exception("Terminal auth mode %s status failed", mode_id)
                status = {"state": "error", "error": "Status is unavailable right now."}
            options.append({**status, "id": mode_id, "label": mode.label})
        return {"selected": self._selected, "options": options}
