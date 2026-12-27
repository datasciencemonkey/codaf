"""Auto-registered router for the Skills view's reads (``/api/skills``, issue #187, spec §10).

* ``GET /api/skills``: settings, the vendored-skills publish state, the skills in the owner's UC
  schema (when signed in), and added skills with their approval state.
* ``GET /api/skills/additions/{id}``: the approval preview (SKILL.md as plain text).

The writes are in ``codaf.api.skills_write`` (developer mode only, #373).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from codaf.db.pool import request_db_connection
from codaf.editions import readouts
from codaf.skills import store
from codaf.skills.bundle import MAX_ARCHIVE_BYTES, MAX_FILE_BYTES, MAX_FILES, MAX_TOTAL_BYTES
from codaf.skills.service import SIGN_IN_TO_ADD, skills_access
from codaf.skills.uc import UcSkillsError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/skills", tags=["skills"])

# #373: the validation app has no route that adds a skill, so it names no step towards one
SKILLS_READ_ONLY = "Skills can't be added in this app."
_ADDITION_ID = re.compile(r"sa_[0-9a-f]{16}")


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


def _publish_task(request: Request) -> asyncio.Task[Any] | None:
    task = getattr(request.app.state, "skills_publish_task", None)
    return task if isinstance(task, asyncio.Task) else None


@router.get("")
async def skills_page(request: Request) -> dict[str, Any]:
    owner = _owner(request)
    access = skills_access(request.app.state)
    signed_in = await access.signed_in()
    async with request_db_connection(request) as conn:
        assert conn is not None
        settings = await store.get_settings(conn, owner)
        additions = await store.list_additions(conn, owner)
    default_catalog: str | None = None
    published: list[dict[str, Any]] | None = None
    published_error: str | None = None
    if signed_in:
        client = access.client()
        try:
            if settings is None:
                default_catalog = await client.default_catalog()
            else:
                rows = await client.list_skills(settings["catalog"], settings["schema"])
                published = sorted(
                    (
                        {
                            "full_name": str(r.get("name") or "").removeprefix("skills/"),
                            "bundle_name": r.get("bundle_name"),
                            "description": r.get("description"),
                            "finalized": bool(r.get("finalize_time")),
                        }
                        for r in rows
                    ),
                    key=lambda s: s["full_name"],
                )
        except UcSkillsError as exc:
            if exc.status == 404:
                published = []  # the schema is not created yet
            else:
                published_error = str(exc)
        except Exception as exc:  # e.g. the token expired just now: the page still loads
            published_error = f"Couldn't reach Unity Catalog ({type(exc).__name__})"
    if readouts(request.app.state.settings).can_change_skills:
        read_only = None if signed_in else SIGN_IN_TO_ADD
    else:
        read_only = SKILLS_READ_ONLY
    task = _publish_task(request)
    progress = getattr(request.app.state, "skills_publish_progress", None)
    return {
        "signed_in": signed_in,
        "read_only_reason": read_only,
        "settings": (
            {"catalog": settings["catalog"], "schema": settings["schema"]} if settings else None
        ),
        "default_catalog": default_catalog,
        "vendored": {
            "status": settings["vendored_status"] if settings else None,
            "detail": settings["vendored_detail"] if settings else None,
            "at": settings["vendored_at"] if settings else None,
            "running": task is not None and not task.done(),
            "progress": progress if task is not None and not task.done() else None,
        },
        "published": published,
        "published_error": published_error,
        "additions": additions,
        "limits": {
            "max_files": MAX_FILES,
            "max_file_bytes": MAX_FILE_BYTES,
            "max_total_bytes": MAX_TOTAL_BYTES,
            "max_upload_bytes": MAX_ARCHIVE_BYTES,
        },
    }


@router.get("/additions/{addition_id}")
async def addition_preview(addition_id: str, request: Request) -> Any:
    if not _ADDITION_ID.fullmatch(addition_id):
        return _error(404, "not_found", "No such skill")
    async with request_db_connection(request) as conn:
        assert conn is not None
        row = await store.get_addition(conn, _owner(request), addition_id)
    return row if row is not None else _error(404, "not_found", "No such skill")
