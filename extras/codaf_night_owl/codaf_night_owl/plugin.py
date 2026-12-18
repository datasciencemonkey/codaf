"""`codaf.auth_plugins` entry point for Night Owl (dev builds only; excluded from Marketplace)."""

from __future__ import annotations

import logging
from typing import Any

from codaf_night_owl.mode import NightOwlMode

logger = logging.getLogger(__name__)

OFFLINE_OAUTH_HINT = (
    "Night Owl needs offline OAuth: set CODAF_ENABLE_OFFLINE_OAUTH=true and "
    "CODAF_OAUTH_CLIENT_ID on the app, then redeploy."
)


class NightOwlAuthPlugin:
    """Implements codaf.protocols.AuthPlugin: registers the Night Owl terminal bearer mode."""

    name = "night-owl"

    def __init__(self) -> None:
        self.mode: NightOwlMode | None = None

    async def start(self, ctx: Any) -> None:
        modes = getattr(ctx, "terminal_modes", None)
        if modes is None:
            return  # Browser Terminal disabled: nothing to drive
        broker = ctx.broker
        device_client = ctx.device_code_client
        reason: str | None = None
        if (
            not getattr(ctx.settings, "enable_offline_oauth", False)
            or device_client is None
            or not callable(getattr(broker, "get_access_bearer", None))
        ):
            reason = OFFLINE_OAUTH_HINT
        self.mode = NightOwlMode(
            broker=None if reason else broker,
            device_client=None if reason else device_client,
            unavailable_reason=reason,
            workspace_host=getattr(ctx, "workspace_host", None),
        )
        modes.register(self.mode)
        logger.info("Night Owl mode registered (%s)", "unavailable" if reason else "available")

    async def aclose(self) -> None:
        if self.mode is not None:
            await self.mode.aclose()
