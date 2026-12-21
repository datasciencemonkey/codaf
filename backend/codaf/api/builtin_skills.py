"""Auto-registered owner switch for the built-in skill pack (#280).

* ``PUT /api/agent/builtin-skills`` with ``{"enabled": bool}`` → ``{"enabled": bool}``: turn all
  57 built-in skills off, or back on, at once. On by default (no row). Off, the chat agent's
  ``list_skills``, ``load_skill`` and ``read_skill_files`` serve none of them
  (``codaf.skills.mcp``), and a run prepared after it unpacks none (the app reads the switch at
  Sandbox prepare, ``codaf.execution.worker_bootstrap``); a run already going keeps what it was
  prepared with. ``GET /api/agent`` reports it in ``builtin``. Idempotent: the same value again
  changes nothing.

Guarded like every mutating route by ``TrustBoundaryMiddleware`` (owner + JWKS + Origin + CSRF);
the Path A socket never mounts registry routers. It is a Lakebase setting only, so it needs no
secure-code sign-in and makes no Unity Catalog call.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, StrictBool

from codaf.api.views import BuiltinSkillsSetting
from codaf.db.pool import request_db_connection
from codaf.observability import emit_security_audit
from codaf.skills import store

router = APIRouter(prefix="/api/agent", tags=["floorplan"])

_TEAM = "default"


class BuiltinSkillsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


@router.put("/builtin-skills", response_model=BuiltinSkillsSetting)
async def set_builtin_skills(body: BuiltinSkillsBody, request: Request) -> BuiltinSkillsSetting:
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        enabled = await store.set_builtin_skills_enabled(
            conn, owner=owner, team_id=_TEAM, enabled=body.enabled
        )
    emit_security_audit("builtin_skills_set", actor=owner, details={"enabled": enabled})
    return BuiltinSkillsSetting(enabled=enabled)
