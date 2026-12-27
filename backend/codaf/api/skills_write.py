"""Auto-registered writes of the Skills view (#187, spec §10), developer mode only.

* ``PUT /api/skills/settings``: pick the catalog (first run; the default is the workspace
  default catalog). The schema is always ``partyfact_<user_short>``.
* ``POST /api/skills/publish-vendored``: publish the 57 vendored skills (background task).
  Optional since #264: the chat agent reads them from the app bundle (``codaf.skills.builtin``)
  and runs get them from the worker archive, so this only shares them into the owner's schema
  for other Skills MCP clients. It no longer changes the Agent view's ``builtin`` state.
* ``POST /api/skills/additions``: validate an upload, a GitHub URL or a UC skill name into a
  **pending** addition. Nothing is published yet.
* ``POST /api/skills/additions/{id}/approve`` (``expected_sha256`` of the reviewed bundle) and
  ``/reject``: the owner's decision; approve publishes to the UC schema. ``/remove`` unpublishes.

Split from ``codaf.api.skills`` (the reads) in #373, so the validation app does not have them.

The schema is used only if the signed-in user owns it (``ensure_owned_schema``).

Every write requires the secure-code sign-in (``codaf.skills.service``) and is refused with 403
``sign_in_required`` before any UC call. Errors are fixed copy plus bundle paths, never UC or
GitHub response text.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from codaf.api.skills import _ADDITION_ID, _error, _owner, _publish_task
from codaf.db.pool import acquire_connection, request_db_connection
from codaf.skills import store
from codaf.skills.bundle import (
    MAX_ARCHIVE_BYTES,
    SkillBundle,
    SkillBundleError,
    bundle_from_files,
    bundle_from_zip,
)
from codaf.skills.publish import SCHEMA_COMMENT, publish_bundle, publish_vendored
from codaf.skills.service import (
    SIGN_IN_TO_ADD,
    SkillsAccess,
    owner_schema,
    reserved_skill_names,
    skills_access,
)
from codaf.skills.sources import fetch_github_skill, fetch_uc_skill
from codaf.skills.uc import UC_NAME_PART, SchemaNotOwnedError, UcSkillsError

logger = logging.getLogger(__name__)
MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(prefix="/api/skills", tags=["skills"])

_TEAM = "default"
# base64 of the largest accepted upload, plus slack for padding
_MAX_B64 = (MAX_ARCHIVE_BYTES * 4) // 3 + 16


def _sign_in_required() -> JSONResponse:
    return _error(403, "sign_in_required", SIGN_IN_TO_ADD)


async def _writer(request: Request) -> SkillsAccess | None:
    access = skills_access(request.app.state)
    return access if await access.signed_in() else None


def _db_target(request: Request) -> Any:
    return getattr(request.app.state, "db_pool", None) or request.app.state.db_conn

class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    catalog: str = Field(min_length=1, max_length=255)


def _uc_failure(exc: Exception) -> JSONResponse:
    if isinstance(exc, SchemaNotOwnedError):
        return _error(409, "schema_not_owned", str(exc))
    reason = str(exc) if isinstance(exc, UcSkillsError) else (
        f"Unity Catalog call failed ({type(exc).__name__})"
    )
    return _error(502, "uc_failed", reason)


@router.put("/settings")
async def save_settings(body: SettingsBody, request: Request) -> Any:
    access = await _writer(request)
    if access is None:
        return _sign_in_required()
    if not UC_NAME_PART.fullmatch(body.catalog):
        return _error(
            422, "invalid_catalog", "Use a Unity Catalog catalog name (letters, digits, _)"
        )
    owner = _owner(request)
    schema = owner_schema(request.app.state.settings)
    try:
        # Create it now, or accept an existing one only if it is ours (#187 review B1)
        await access.client().ensure_owned_schema(body.catalog, schema, comment=SCHEMA_COMMENT)
    except Exception as exc:
        return _uc_failure(exc)
    async with request_db_connection(request) as conn:
        assert conn is not None
        await store.save_settings(
            conn, owner=owner, team_id=_TEAM, catalog=body.catalog, schema=schema
        )
    return {"settings": {"catalog": body.catalog, "schema": schema}}


@router.post("/publish-vendored", status_code=202)
async def start_vendored_publish(request: Request) -> Any:
    access = await _writer(request)
    if access is None:
        return _sign_in_required()
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        settings = await store.get_settings(conn, owner)
    if settings is None:
        return _error(409, "no_catalog", "Choose a catalog first")
    running = _publish_task(request)
    if running is not None and not running.done():
        return _error(409, "already_running", "The bundled skills are already being published")
    state = request.app.state
    db = _db_target(request)
    state.skills_publish_progress = {"done": 0, "total": 0}

    def _progress(done: int, total: int, _skill: str) -> None:
        state.skills_publish_progress = {"done": done, "total": total}

    async def _run() -> None:
        try:
            result = await publish_vendored(
                access.client(),
                catalog=settings["catalog"],
                schema=settings["schema"],
                on_progress=_progress,
            )
            status = "published"
            detail = f"{result['published']} published, {result['unchanged']} unchanged"
        except Exception as exc:  # UC error text never stored: type and status only
            status = "failed"
            detail = str(exc) if isinstance(exc, UcSkillsError) else type(exc).__name__
            logger.warning("Vendored skills publish failed (%s)", detail)
        async with acquire_connection(db) as conn:
            await store.set_vendored_result(conn, owner=owner, status=status, detail=detail)

    state.skills_publish_task = asyncio.create_task(_run())
    return {"status": "started"}


class AddBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["upload", "git", "uc"]
    filename: str | None = Field(default=None, max_length=200)
    content_base64: str | None = Field(default=None, max_length=_MAX_B64)
    url: str | None = Field(default=None, max_length=500)
    name: str | None = Field(default=None, max_length=800)


async def _bundle_for(body: AddBody, access: SkillsAccess) -> tuple[SkillBundle, str]:
    if body.source == "upload":
        try:
            data = base64.b64decode(body.content_base64 or "", validate=True)
        except (binascii.Error, ValueError):
            raise SkillBundleError("the upload is not valid base64") from None
        filename = (body.filename or "upload").strip()[:200]
        if filename.lower().endswith(".md"):
            return bundle_from_files([("SKILL.md", data)]), filename
        return bundle_from_zip(data), filename
    if body.source == "git":
        return await fetch_github_skill(body.url or ""), (body.url or "").strip()
    return await fetch_uc_skill(access.client(), body.name or ""), (body.name or "").strip()


@router.post("/additions", status_code=201)
async def add_skill(body: AddBody, request: Request) -> Any:
    access = await _writer(request)
    if access is None:
        return _sign_in_required()
    try:
        bundle, ref = await _bundle_for(body, access)
    except SkillBundleError as exc:
        return _error(422, "invalid_skill", str(exc))
    if bundle.name in reserved_skill_names():
        return _error(
            422, "invalid_skill", f"{bundle.name} is a bundled PartyFact skill; rename yours"
        )
    async with request_db_connection(request) as conn:
        assert conn is not None
        added = await store.create_addition(
            conn, owner=_owner(request), team_id=_TEAM, source_kind=body.source,
            source_ref=ref, bundle=bundle,
        )
    return {"addition": added}


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post("/additions/{addition_id}/approve")
async def approve_addition(addition_id: str, body: ApproveBody, request: Request) -> Any:
    access = await _writer(request)
    if access is None:
        return _sign_in_required()
    if not _ADDITION_ID.fullmatch(addition_id):
        return _error(404, "not_found", "No such skill")
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        settings = await store.get_settings(conn, owner)
        if settings is None:
            return _error(409, "no_catalog", "Choose a catalog first")
        bundle = await store.claim_for_publish(
            conn, owner=owner, addition_id=addition_id, expected_sha256=body.expected_sha256
        )
        if bundle is None:
            return _error(
                409, "not_pending", "This skill changed or was already decided; reload it"
            )
        client = access.client()
        full = f"{settings['catalog']}.{settings['schema']}.{bundle.name}"
        try:
            if bundle.name in reserved_skill_names():  # an upgrade may have added it since
                raise SkillBundleError(f"{bundle.name} is now a bundled PartyFact skill")
            await client.ensure_owned_schema(
                settings["catalog"], settings["schema"], comment=SCHEMA_COMMENT
            )
            await publish_bundle(
                client, catalog=settings["catalog"], schema=settings["schema"],
                skill_id=bundle.name, bundle=bundle,
            )
        except Exception as exc:  # never leave a claimed row in 'publishing' (#187 review S2)
            failure = _uc_failure(exc)
            reason = (
                str(exc) if isinstance(exc, UcSkillsError | SkillBundleError)
                else f"Publish failed ({type(exc).__name__})"
            )
            await store.finish_addition(
                conn, addition_id=addition_id, status="failed", reason=reason
            )
            if isinstance(exc, SchemaNotOwnedError):
                return failure
            return _error(502, "publish_failed", reason)
        await store.finish_addition(
            conn, addition_id=addition_id, status="published", published_name=full
        )
        row = await store.get_addition(conn, owner, addition_id)
    return {"addition": row}


@router.post("/additions/{addition_id}/reject")
async def reject_addition(addition_id: str, request: Request) -> Any:
    if await _writer(request) is None:
        return _sign_in_required()
    if not _ADDITION_ID.fullmatch(addition_id):
        return _error(404, "not_found", "No such skill")
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        if not await store.reject_addition(conn, owner=owner, addition_id=addition_id):
            return _error(409, "not_pending", "This skill was already decided")
        row = await store.get_addition(conn, owner, addition_id)
    return {"addition": row}


@router.post("/additions/{addition_id}/remove")
async def remove_addition(addition_id: str, request: Request) -> Any:
    """Unpublish an added skill: delete it from UC and keep it out of later worker runs."""
    access = await _writer(request)
    if access is None:
        return _sign_in_required()
    if not _ADDITION_ID.fullmatch(addition_id):
        return _error(404, "not_found", "No such skill")
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        full = await store.published_name(conn, owner=owner, addition_id=addition_id)
        if full is None:
            return _error(409, "not_published", "Only a published skill can be removed")
        try:
            await access.client().delete_skill(full)
        except Exception as exc:
            return _uc_failure(exc)
        await store.mark_removed(conn, owner=owner, addition_id=addition_id)
        row = await store.get_addition(conn, owner, addition_id)
    return {"addition": row}
