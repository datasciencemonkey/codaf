"""The developer app's rows in the agent and connections views (#394)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from codaf.api.attention import latest_worker_heartbeat
from codaf.api.sandboxes import settings_view
from codaf.api.views import DatabricksBackground, SandboxSettingsView, WorkerView
from codaf.auth.secure_code import SecureCodeError, SecureCodeSignIn, sign_in_for
from codaf.part import Readouts


class DeveloperReadouts(Readouts):
    can_change_skills = True

    def sign_in(self, broker: Any) -> SecureCodeSignIn | None:
        return sign_in_for(broker)

    async def background(self, sign_in: SecureCodeSignIn) -> DatabricksBackground:
        try:
            status = await sign_in.status()
        except SecureCodeError as exc:
            return DatabricksBackground(
                state="unavailable", expires_at=None, unavailable_reason=exc.message
            )
        if status["state"] == "signed_in":
            expires = datetime.fromtimestamp(float(status["renews_until"]), UTC).isoformat()
            return DatabricksBackground(state="on", expires_at=expires, unavailable_reason=None)
        state = "expired" if status["state"] == "sign_in_again" else "off"
        return DatabricksBackground(state=state, expires_at=None, unavailable_reason=None)

    async def worker(self, request: Any, conn: Any) -> WorkerView:
        heartbeat = await latest_worker_heartbeat(conn)
        return WorkerView(
            paused=bool(getattr(getattr(request.app.state, "worker", None), "paused", False)),
            online=heartbeat.online if heartbeat else None,
            last_seen_at=heartbeat.last_seen.isoformat() if heartbeat else None,
        )

    async def sandboxes(self, request: Any, conn: Any, owner: str) -> SandboxSettingsView:
        return await settings_view(request, conn, owner)
