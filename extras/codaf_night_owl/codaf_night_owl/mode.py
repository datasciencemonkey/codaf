"""Night Owl: the unattended, auto-refreshing terminal bearer mode (#122).

OFF (the default) the terminal runs on OBO. Turning Night Owl ON (WebAuthn step-up, enforced by
core's default-deny middleware on the knob route) switches every terminal consumer — `databricks`
via metadata-service, and `ug`, Claude Code and Codex via `DATABRICKS_BEARER_COMMAND` — to the
device-code `DatabricksCredentialBroker`. A background rotator refreshes it ahead of expiry with
nobody at the keyboard, and the choice survives restarts and redeploys (core persists it).

If no valid refresh credential exists, ON starts the device-code flow in-app: the bar shows the user
code and verification URL, while `device_code` stays server-side behind an opaque flow id and this
module polls until the owner approves. On IdP `invalid_grant` (or the device-code session ceiling)
the mode goes to PAUSED_AUTH and serves nothing until the owner signs in again: it never falls
back to a stale token. OFF reverts to OBO immediately; Forget wipes the stored refresh-token row.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol
from urllib.parse import urlparse

from codaf.terminal.auth_modes import TerminalAuthModeError, TerminalAuthModes
from codaf.terminal.bearer_source import Bearer
from codaf_night_owl.prerequisites import (
    CODE_EXPIRED_COPY,
    SIGN_IN_ERROR_COPY,
    SIGN_IN_FAILED_COPY,
    SLOW_DOWN_DETAIL,
    START_FAILED_COPY,
    log_fields,
    sign_in_error_copy,
)
from codaf_night_owl.rotator import ProactiveRotator, RotationStopped
from codaf_night_owl.scopes import NIGHT_OWL_SCOPES, SERVED_SCOPES, enforce_scopes

logger = logging.getLogger(__name__)

MODE_ID = "night-owl"
LABEL = "Night Owl"
# Rotate when < 20 min of access-token life remain: longer than every consumer's cache
# (Codex `auth` refresh 15 min, metadata-service lease 10 min, Claude apiKeyHelper 5 min).
REFRESH_LEAD_SECONDS = 1200
SERVE_FLOOR_SECONDS = 60
MAX_LEASE_SECONDS = 600
_NO_SESSION_STATES = frozenset({"UNAUTHENTICATED", "INTERACTIVE_OBO_ONLY"})


class NightOwlState(StrEnum):
    OFF = "off"
    ENABLING = "enabling"
    ACTIVE = "active"
    PAUSED_AUTH = "paused_auth"
    UNAVAILABLE = "unavailable"


_BADGES = {
    NightOwlState.OFF: "Off · agents use your browser session",
    NightOwlState.ENABLING: "Waiting for your Databricks sign-in",
    NightOwlState.ACTIVE: "On · agents keep running while you're away",
    NightOwlState.PAUSED_AUTH: "Paused · Databricks needs you to sign in again",
    NightOwlState.UNAVAILABLE: "Not configured on this app",
}


class _Broker(Protocol):
    async def get_access_bearer(self, *, min_valid_seconds: float = ...) -> tuple[str, float]: ...

    async def auth_state(self) -> str: ...

    async def remaining_ttl_seconds(self) -> int: ...

    async def forget_session(self) -> bool: ...


class _DeviceClient(Protocol):
    async def start_device_login(self, scopes: str = ...) -> dict[str, Any]: ...

    async def poll_device_login(
        self, *, device_code: str, token_endpoint: str | None = None
    ) -> dict[str, Any]: ...


@dataclass(slots=True)
class _Flow:
    flow_id: str
    user_code: str
    verification_uri: str
    expires_at: float
    interval: float
    token_endpoint: str | None
    device_code: str = field(repr=False)  # never leaves this process
    slowed_down: bool = False


_DATABRICKS_SUFFIXES = (".databricks.com", ".azuredatabricks.net")


def _safe_verification_uri(raw: str, *, workspace_host: str | None = None) -> str:
    """Only a link to the workspace or a Databricks host ever reaches the bar.

    https with no userinfo, host == the workspace host or under a Databricks domain; plain http
    only for a loopback mock IdP. Anything else is refused rather than rendered.
    """
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    bad = TerminalAuthModeError("Databricks returned an unexpected sign-in link.")
    if not host or parsed.username is not None or parsed.password is not None or "@" in (
        parsed.netloc
    ):
        raise bad
    if parsed.scheme == "http":
        with contextlib.suppress(ValueError):
            if host == "localhost" or ipaddress.ip_address(host).is_loopback:
                return raw
        raise bad
    if parsed.scheme != "https":
        raise bad
    ws_host = (urlparse(workspace_host).hostname or "").lower() if workspace_host else ""
    if (ws_host and host == ws_host) or host.endswith(_DATABRICKS_SUFFIXES):
        return raw
    raise bad


class NightOwlMode:
    """The `TerminalAuthMode` core's knob drives. See the module docstring."""

    mode_id = MODE_ID
    label = LABEL

    def __init__(
        self,
        *,
        broker: _Broker | None,
        device_client: _DeviceClient | None,
        unavailable_reason: str | None = None,
        workspace_host: str | None = None,
        scopes: tuple[str, ...] = NIGHT_OWL_SCOPES,
        lead_seconds: float = REFRESH_LEAD_SECONDS,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._scopes = enforce_scopes(scopes)
        self._broker = broker
        self._device = device_client
        self._workspace_host = workspace_host
        self._unavailable = unavailable_reason
        if broker is None or device_client is None:
            self._unavailable = unavailable_reason or "Night Owl isn't configured on this app."
        self._lead = float(lead_seconds)
        self._clock = clock or time.time
        self._sleep = sleep or asyncio.sleep
        self._controller: TerminalAuthModes | None = None
        self._lock = asyncio.Lock()
        self._state = NightOwlState.UNAVAILABLE if self._unavailable else NightOwlState.OFF
        self._state_before_flow = NightOwlState.OFF
        self._error: str | None = None
        self._flow: _Flow | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._cached: tuple[str, float] | None = None
        self._activated_at: float | None = None
        self._rotator = ProactiveRotator(
            self._rotate_once, lead_seconds=self._lead, clock=self._clock, sleep=self._sleep
        )

    # ------------------------------------------------------------------ core hooks
    def bind(self, controller: TerminalAuthModes) -> None:
        self._controller = controller

    @property
    def state(self) -> NightOwlState:
        return self._state

    async def turn_on(self) -> None:
        if self._unavailable:
            raise TerminalAuthModeError(self._unavailable)
        async with self._lock:
            if self._state in (NightOwlState.ACTIVE, NightOwlState.ENABLING):
                return
            self._error = None
            assert self._broker is not None
            try:
                token, expires_at = await self._broker.get_access_bearer(
                    min_valid_seconds=self._lead
                )
            except Exception:
                if await self._safe_auth_state() in ("RUNNING", "EXPIRING_SOON"):
                    raise TerminalAuthModeError(
                        "Couldn't reach Databricks to refresh the session. Try again."
                    ) from None
                await self._start_device_flow()
                return
            await self._go_active(token, expires_at)

    async def turn_off(self) -> None:
        await self._stop_background()
        if self._state is not NightOwlState.UNAVAILABLE:
            self._state = NightOwlState.OFF
        self._error = None

    async def forget(self) -> None:
        await self.turn_off()
        if self._broker is not None:
            await self._broker.forget_session()

    async def resume(self) -> None:
        """Boot with Night Owl persisted ON: keep running unattended, or ask for a sign-in."""
        assert self._controller is not None
        if self._unavailable or self._broker is None:
            await self._controller.revert_to_obo()
            return
        try:
            # Same lead as the rotator: a boot validates with the IdP unless the stored token
            # still outlives every consumer cache.
            token, expires_at = await self._broker.get_access_bearer(
                min_valid_seconds=self._lead
            )
        except Exception:
            state = await self._safe_auth_state()
            if state in _NO_SESSION_STATES:
                # The credential is gone (forgotten elsewhere): nothing to resume.
                self._state = NightOwlState.OFF
                await self._controller.revert_to_obo()
                return
            if state == "PAUSED_AUTH":
                await self._pause()
                await self._controller.activate(self.mode_id, self.bearer, scopes=SERVED_SCOPES)
                return
            # Transient (IdP or DB blip at boot): stay ON and let the rotator retry soon.
            self._state = NightOwlState.ACTIVE
            self._activated_at = self._clock()
            await self._controller.activate(self.mode_id, self.bearer, scopes=SERVED_SCOPES)
            self._rotator.retry_soon()
            return
        await self._go_active(token, expires_at)

    async def knob_status(self) -> dict[str, Any]:
        now = self._clock()
        status: dict[str, Any] = {
            "state": self._state.value,
            "badge": _BADGES[self._state],
            "detail": None,
            "error": self._error,
            "scopes": list(SERVED_SCOPES),
            "can_forget": False,
            "flow_id": None,
            "user_code": None,
            "verification_uri": None,
            "code_expires_at": None,
            "token_expires_at": None,
            "last_refresh_at": None,
            "next_refresh_at": None,
            "session_expires_at": None,
        }
        if self._state is NightOwlState.UNAVAILABLE:
            status["detail"] = self._unavailable
            return status
        flow = self._flow
        if self._state is NightOwlState.ENABLING and flow is not None:
            status.update(
                flow_id=flow.flow_id,
                user_code=flow.user_code,
                verification_uri=flow.verification_uri,
                code_expires_at=int(flow.expires_at),
                detail=(
                    SLOW_DOWN_DETAIL
                    if flow.slowed_down
                    else "Open the link, enter the code, and approve. This page updates by itself."
                ),
            )
        if self._state is NightOwlState.ACTIVE:
            status["detail"] = "Refreshes automatically · " + ", ".join(SERVED_SCOPES)
            if self._cached is not None:
                status["token_expires_at"] = int(self._cached[1])
            last = self._rotator.last_refresh_at or self._activated_at
            status["last_refresh_at"] = int(last) if last else None
            nxt = self._rotator.next_refresh_at
            status["next_refresh_at"] = int(nxt) if nxt else None
        if self._broker is not None:
            auth_state = await self._safe_auth_state()
            status["can_forget"] = auth_state not in _NO_SESSION_STATES and auth_state != "ERROR"
            if self._state in (NightOwlState.ACTIVE, NightOwlState.PAUSED_AUTH):
                with contextlib.suppress(Exception):
                    ttl = await self._broker.remaining_ttl_seconds()
                    if ttl > 0:
                        status["session_expires_at"] = int(now + ttl)
        return status

    # ------------------------------------------------------------------ the bearer source
    async def bearer(self) -> Bearer | None:
        """What every terminal consumer gets while Night Owl is selected."""
        if self._state is not NightOwlState.ACTIVE:
            return None
        now = self._clock()
        cached = self._cached
        if cached is None or cached[1] - now < SERVE_FLOOR_SECONDS:
            try:
                await self._rotate_once()
            except Exception:
                return None
            if self._state is not NightOwlState.ACTIVE:
                return None  # OFF / Forget / PAUSED landed while we were refreshing
            cached = self._cached
            if cached is None:
                return None
        token, expires_at = cached
        remaining = expires_at - now
        if remaining < SERVE_FLOOR_SECONDS:
            return None
        lease = min(float(MAX_LEASE_SECONDS), remaining - SERVE_FLOOR_SECONDS / 2)
        return Bearer(token=token, expires_on=int(now + lease), origin="broker")

    # ------------------------------------------------------------------ internals
    async def _safe_auth_state(self) -> str:
        if self._broker is None:
            return "UNAUTHENTICATED"
        try:
            return str(await self._broker.auth_state())
        except Exception:
            return "ERROR"

    async def _go_active(self, token: str, expires_at: float) -> None:
        assert self._controller is not None
        self._cached = (token, expires_at)
        self._flow = None
        self._error = None
        self._state = NightOwlState.ACTIVE
        self._activated_at = self._clock()
        await self._controller.activate(self.mode_id, self.bearer, scopes=SERVED_SCOPES)
        await self._rotator.stop()
        self._rotator.start(access_expires_at=expires_at)

    async def _rotate_once(self) -> float:
        assert self._broker is not None
        try:
            token, expires_at = await self._broker.get_access_bearer(
                min_valid_seconds=self._lead + 60
            )
        except Exception:
            if await self._safe_auth_state() in ("PAUSED_AUTH", *_NO_SESSION_STATES):
                await self._pause()
                raise RotationStopped("PAUSED_AUTH") from None
            raise
        self._cached = (token, expires_at)
        return expires_at

    async def _pause(self) -> None:
        self._cached = None  # never serve the old token again
        self._state = NightOwlState.PAUSED_AUTH
        self._error = "Databricks ended the Night Owl session. Sign in again to keep agents going."
        logger.warning("Night Owl paused: the IdP rejected the refresh token (PAUSED_AUTH)")

    async def _start_device_flow(self) -> None:
        assert self._device is not None
        try:
            started = await self._device.start_device_login(scopes=" ".join(self._scopes))
            verification_uri = _safe_verification_uri(
                str(started["verification_uri"]), workspace_host=self._workspace_host
            )
        except TerminalAuthModeError:
            raise
        except Exception as exc:
            logger.warning(
                "Night Owl device-code start failed: %s (error=%s, description=%s)",
                *log_fields(exc),
            )
            self._error = sign_in_error_copy(exc, START_FAILED_COPY)
            raise TerminalAuthModeError(self._error) from None
        now = self._clock()
        self._flow = _Flow(
            flow_id=secrets.token_urlsafe(12),
            user_code=str(started["user_code"]),
            verification_uri=verification_uri,
            expires_at=now + max(30, int(started.get("expires_in", 600))),
            interval=max(1.0, float(started.get("interval", 5))),
            token_endpoint=started.get("token_endpoint"),
            device_code=str(started["device_code"]),
        )
        # A failed or declined sign-in returns to where it started: OFF, or still PAUSED_AUTH
        # (selected, serving nothing) when this was a re-login.
        self._state_before_flow = (
            NightOwlState.PAUSED_AUTH
            if self._state is NightOwlState.PAUSED_AUTH
            else NightOwlState.OFF
        )
        self._state = NightOwlState.ENABLING
        self._poll_task = asyncio.create_task(self._poll(self._flow), name="night-owl-device")

    async def _poll(self, flow: _Flow) -> None:
        assert self._device is not None and self._broker is not None
        interval = flow.interval
        try:
            while self._clock() < flow.expires_at:
                await self._sleep(interval)
                if self._flow is not flow:
                    return
                try:
                    result = await self._device.poll_device_login(
                        device_code=flow.device_code, token_endpoint=flow.token_endpoint
                    )
                except Exception as exc:
                    self._end_flow(sign_in_error_copy(exc, SIGN_IN_FAILED_COPY))
                    logger.warning(
                        "Night Owl device-code poll ended: %s (error=%s, description=%s)",
                        *log_fields(exc),
                    )
                    return
                if result.get("status") == "pending":
                    # Only the latest reply counts: one early slow_down is not why a code expired.
                    flow.slowed_down = result.get("error") == "slow_down"
                    if flow.slowed_down:
                        interval += 5.0
                    continue
                token, expires_at = await self._broker.get_access_bearer(
                    min_valid_seconds=SERVE_FLOOR_SECONDS
                )
                async with self._lock:
                    if self._flow is flow:
                        await self._go_active(token, expires_at)
                return
            self._end_flow(
                SIGN_IN_ERROR_COPY["slow_down"] if flow.slowed_down else CODE_EXPIRED_COPY
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Night Owl sign-in failed: %s", type(exc).__name__)
            self._end_flow("Couldn't finish the Databricks sign-in. Try again.")

    def _end_flow(self, error: str) -> None:
        self._flow = None
        self._state = self._state_before_flow
        self._error = error

    async def wait_flow(self) -> None:
        """Test/ops helper: wait for an in-flight device-code poll to finish."""
        task = self._poll_task
        if task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _stop_background(self) -> None:
        self._flow = None
        task, self._poll_task = self._poll_task, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self._rotator.stop()
        self._cached = None

    async def aclose(self) -> None:
        """Shutdown: stop background work without changing the persisted choice."""
        await self._stop_background()

    @property
    def rotator(self) -> ProactiveRotator:
        return self._rotator
