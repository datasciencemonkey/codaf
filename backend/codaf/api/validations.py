"""Auto-registered owner routes for partner validations (#374), in both editions.

* ``GET``, ``PUT /api/validations/settings``: the private volume, the outbox and the warehouse.
* ``GET /api/validations`` lists the owner's validations; ``POST`` starts one.
* ``GET /api/validations/{id}`` is one validation with its newest cycle. Every write below it
  answers with the same ``ValidationView`` as it stands after the write.
* ``GET /api/validations/{id}/stream``: a ``changed`` frame when the page connects and whenever
  the validation changes after that (``api/_validation_signals.py``), plus a keepalive. It runs
  no query while it is open. The page reads the validation again on a frame.
* Files, their content, the package and the check answer 503 ``not_available_yet`` until the
  parts that serve them are built. Their shapes are final.

Every handler passes the signed-in owner to the record (``validation/record.py``), which answers
``not_found`` for anything of anyone else's, exactly as for an id that does not exist. An item's
status, the score, the stage and the next step are computed here on the server; no request sets
one. A refusal is ``{"detail": {"code", "message"}}`` (``ANSWERS``), and never carries a database
error. Guarded like every route by ``TrustBoundaryMiddleware``.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from datetime import datetime
from typing import Annotated, Any, Final, Literal, TypeVar

import psycopg
from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from codaf.api import _validation_signals as signals
from codaf.api.views import (
    AlertView,
    ChecklistItemView,
    CitationView,
    EvidenceView,
    FactView,
    FileView,
    MomentView,
    NextStepView,
    PackageView,
    PointView,
    Track,
    ValidationChangedView,
    ValidationCycleView,
    ValidationErrorView,
    ValidationFileKind,
    ValidationSettingsView,
    ValidationStage,
    ValidationSummaryView,
    ValidationsView,
    ValidationView,
    ValidationWorkView,
    View,
)
from codaf.db.pool import request_db_connection
from codaf.observability import emit_security_audit
from codaf.validation import record
from codaf.validation.record import RecordError, Row, Snapshot
from codaf.validation.status import FILE_SOURCES, Basis, Observation, _is_current

logger = logging.getLogger(__name__)

# --- The stage and the next step --------------------------------------------------------------

_PROVE_STOPS = frozenset({"must_pass_failed", "must_pass_conflict", "score_too_low"})
_BAD = frozenset({"failed", "conflict"})
_UNPROVEN = frozenset({"open", "unclear", "claimed", "shown", "partly"})
_STEPS: Final[dict[str, tuple[Literal["you", "app", "databricks"], str]]] = {
    "describe_expectations": ("you", "Say in your own words what the integration should do."),
    "upload_demo": ("you", "Upload a recording that shows the product working with Databricks."),
    "upload_diagram": ("you", "Upload an architecture diagram of the integration."),
    "wait_for_files": ("app", "Your files are being checked."),
    "wait_for_demo": ("app", "Your demo is being read."),
    "confirm_points": ("you", "Confirm what the demo shows, or correct it."),
    "confirm_track": ("you", "Confirm the partner type. It decides which checklist applies."),
    "fix_item": ("you", "The evidence speaks against this item: {title}. Fix it or show more."),
    "prove_item": ("you", "Show more for this item: {title}."),
    "wait_for_checks": ("app", "Your evidence is being compared with the checklist."),
    "check_again": (
        "you",
        "A check did not finish. Check again. If that does not help, show it another way.",
    ),
    "review_facts": (
        "you", "Your answers rule out every item, so nothing can be checked. Go over them again."
    ),
    "review_package": ("you", "Read exactly what will be sent, then approve it."),
    "send_package": ("you", "Send the package you approved."),
    "wait_for_databricks": (
        "databricks",
        "Ready for Databricks to review. A partner engineer makes the final decision.",
    ),
}


def _step(code: Any, item: Any = None) -> NextStepView:
    who, text = _STEPS[code]
    return NextStepView(
        code=code, who=who, text=text.format(title=item.title) if item else text,
        item_id=item.id if item else None,
    )


def _failed_readers(now: Snapshot) -> list[Row]:
    """The reader rows that failed, were not tried again, and read what counts now."""
    cycle = now.cycle
    checked = {f["file_id"] for f in now.files if f["state"] == "checked"}
    latest: dict[tuple[str, str | None], Row] = {}
    for w in now.work:  # oldest first
        given = w["input"]
        if w["kind"] == "repo_review":
            current = all(
                given.get(k) == cycle[c]
                for k, c in (("repo", "repo"), ("file_id", "source_file_id"),
                             ("commit_sha", "commit_sha"), ("checklist", "checklist"))
            )
        elif w["kind"] == "log_check":
            current = (given.get("user_agent"), given.get("checklist")) == (
                now.validation["user_agent_product"], cycle["checklist"]
            )
        elif w["kind"] in ("match_evidence", "read_diagram"):
            current = given.get("file_id") in checked and (
                given.get("checklist") == cycle["checklist"]
            )
        else:
            current = w["kind"] == "read_demo" and given.get("file_id") in checked
        if current:
            latest[w["kind"], given.get("file_id")] = w
    return [w for w in latest.values() if w["state"] == "failed"]


def _missed_items(now: Snapshot, failed: list[Row]) -> set[str]:
    """Items a failed reader was to look at and could still prove, so that Check tries it again."""
    kinds = {f["file_id"]: f["kind"] for f in now.files}
    sources = {"repo_review": "repo", "log_check": "log"}
    unmet = {r.item.id: {s for group in r.unmet for s in group} for r in now.results
             if r.status in _UNPROVEN}
    return {
        item_id
        for w in failed
        for item_id in w["input"].get("item_ids", ())
        if (sources.get(w["kind"]) or record.FILE_SOURCE.get(kinds.get(w["input"]["file_id"], "")))
        in unmet.get(item_id, ())
    }


def stage_and_next_step(
    now: Snapshot, *, package_approved: bool = False
) -> tuple[ValidationStage, NextStepView]:
    """Where a validation stands, and the one thing to do next. Pure.

    The screens and the agent's state check both use this, so they never disagree.
    ``package_approved``: the owner approved the package as it would be built now.
    """
    if not now.is_open:
        return "send", _step("wait_for_databricks")
    if "expectations_not_confirmed" in now.stops:
        return "describe", _step("describe_expectations")

    states: dict[str, set[str]] = {}
    for file in now.files:
        states.setdefault(file["kind"], set()).add(file["state"])
    for kind in ("demo", "diagram"):
        if not states.get(kind, set()) & {"received", "checked"}:
            return "show", _step(f"upload_{kind}")
    # Work that waits for a time can wait for hours, so only this holds the owner up
    busy = {w["kind"] for w in now.work if w["state"] in ("ready", "running")}
    being_checked = {
        w["input"].get("file_id") for w in now.work
        if w["kind"] == "check_file" and w["state"] in ("ready", "running", "waiting")
    }
    unchecked = [kind for kind in ("demo", "diagram") if "checked" not in states[kind]]
    for kind in unchecked:
        if not any(f["file_id"] in being_checked for f in now.files
                   if f["kind"] == kind and f["state"] == "received"):
            return "show", _step("check_again")
    if unchecked:
        return "show", _step("wait_for_files")
    if "read_demo" in busy:
        return "show", _step("wait_for_demo")
    failed = _failed_readers(now)
    # Points added by hand do as well, so an unreadable demo never holds the owner up for good
    if not now.points and not now.can_send and any(w["kind"] == "read_demo" for w in failed):
        return "show", _step("check_again")
    if any(p["state"] == "proposed" for p in now.points):
        return "show", _step("confirm_points")
    if "track_not_confirmed" in now.stops:
        return "show", _step("confirm_track")

    if _PROVE_STOPS & set(now.stops):
        must = [r for r in now.results if r.item.must_pass]
        rest = [r for r in now.results if r.item.proof and not r.item.must_pass]
        for r in must:
            if r.status in _BAD:
                return "prove", _step("fix_item", r.item)
        if busy:
            return "prove", _step("wait_for_checks")
        if _missed_items(now, failed):
            return "prove", _step("check_again")
        for r in must + rest:
            if r.status in _UNPROVEN:
                return "prove", _step("prove_item", r.item)
        # Only a failed item that is not must-pass can still hold the score down, or no item at all
        bad = next((r.item for r in rest if r.status in _BAD), None)
        return "prove", _step("fix_item" if bad else "review_facts", bad)
    if busy:
        return "review", _step("wait_for_checks")
    if package_approved:
        return "send", _step("send_package")
    return "review", _step("review_package")


# --- Views ------------------------------------------------------------------------------------

_V = TypeVar("_V", bound=View)


def _at(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parts(model: type[_V], rows: Any) -> list[_V]:
    """The rows that have the model's shape. Readers write evidence from model output, so one bad
    row must not take the page down."""
    good = []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict):
            try:
                good.append(model.model_validate({k: row.get(k) for k in model.model_fields}))
            except ValidationError:
                continue
    return good


def _strings(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _one(value: Any, kind: type) -> Any:
    # A boolean is an int to Python, but no page number or row count
    return value if isinstance(value, kind) and not isinstance(value, bool) else None


def _evidence_view(row: Row) -> EvidenceView:
    source, subject, given = row["source"], row["subject"], row["evidence"]
    return EvidenceView(
        source=source,
        answer=row["observation"],
        observed_at=row["observed_at"].isoformat(),
        file_id=subject if source in FILE_SOURCES else None,
        commit_sha=subject if source == "repo" else None,
        words=_one(given.get("words"), str),
        reasoning=_one(given.get("reasoning"), str),
        citations=_parts(CitationView, given.get("citations")),
        not_read=_strings(given.get("not_read")),
        moments=_parts(MomentView, given.get("moments")),
        labels=_strings(given.get("labels")),
        page=_one(given.get("page"), int),
        log_window=subject if source == "log" else None,
        log_rows=_one(given.get("row_count"), int),
    )


def _evidence(now: Snapshot) -> dict[str, list[EvidenceView]]:
    """Per item, the newest answer about each subject that still counts, as ``status.py`` picks
    them: a log answer replaces the one before it whatever its window."""
    basis = Basis(
        facts={},  # they decide which items apply, not which answers count
        checked_files=frozenset(f["file_id"] for f in now.files if f["state"] == "checked"),
        commit_sha=now.cycle["commit_sha"],
        user_agent_product=now.validation["user_agent_product"],
    )
    newest: dict[tuple[str, str, str], Row] = {}
    for o in now.observations:  # oldest first
        seen = Observation(o["observation_id"], o["item_id"], o["source"], o["subject"],
                           o["observation"], o["evidence"])
        if _is_current(seen, basis):
            newest[o["item_id"], o["source"], "" if o["source"] == "log" else o["subject"]] = o
    shown: dict[str, list[EvidenceView]] = {}
    for (item_id, _, _), row in newest.items():
        shown.setdefault(item_id, []).append(_evidence_view(row))
    return shown


def _progress(now: Snapshot) -> dict[str, Any]:
    stage, next_step = stage_and_next_step(now)
    verified, total = now.progress
    said = now.validation
    return {
        "validation_id": said["validation_id"],
        "partner_name": said["partner_name"],
        "product_name": said["product_name"],
        "created_at": said["created_at"].isoformat(),
        "track": said["track"],
        "stage": stage,
        "next_step": next_step,
        "score": now.score,
        "can_send": now.can_send and now.is_open,
        "items_verified": verified,
        "items_total": total,
        "cycle_number": now.cycle["number"],
        "sent_at": _at(now.cycle["sent_at"]),
    }


def summary_view(now: Snapshot) -> ValidationSummaryView:
    return ValidationSummaryView(**_progress(now), open_alerts=len(now.alerts))


def validation_view(now: Snapshot) -> ValidationView:
    said, cycle, checklist = now.validation, now.cycle, now.checklist
    evidence = _evidence(now)
    unanswered: Row = {"value": None, "reason": None, "answered_at": None}
    return ValidationView(
        **_progress(now),
        track_confirmed_at=_at(said["track_confirmed_at"]),
        proposed_track=said["proposed_track"],
        proposed_track_reason=said["proposed_track_reason"],
        expectations=said["expectations"],
        expectations_confirmed_at=_at(said["expectations_confirmed_at"]),
        user_agent_product=said["user_agent_product"],
        stops=[*now.stops, *([] if now.is_open else ["already_sent"])],  # type: ignore[list-item]
        cycle=ValidationCycleView(
            cycle_id=cycle["cycle_id"],
            number=cycle["number"],
            origin=cycle["origin"],
            is_open=now.is_open,
            started_at=cycle["started_at"].isoformat(),
            checklist=cycle["checklist"],
            checklist_status=checklist.status if checklist else None,
            checklist_changed=now.checklist_changed,
            repo=cycle["repo"],
            source_file_id=cycle["source_file_id"],
            commit_sha=cycle["commit_sha"],
        ),
        items=[
            ChecklistItemView(
                item_id=r.item.id, title=r.item.title, why=r.item.why, ask=r.item.ask,
                source_url=r.item.source_url, must_pass=r.item.must_pass, who=r.item.who,
                status=r.status, applies_when=list(r.item.applies_when),
                unmet=[list(group) for group in r.unmet],
                evidence=evidence.get(r.item.id, []),
            )
            for r in now.results
        ],
        facts=[
            FactView(
                fact_id=f.id, question=f.question, value=answer["value"], reason=answer["reason"],
                answered_at=_at(answer["answered_at"]),
            )
            for f in (checklist.facts if checklist else ())
            for answer in (now.facts.get(f.id, unanswered),)
        ],
        points=[PointView(**{k: p[k] for k in PointView.model_fields}) for p in now.points],
        files=[
            FileView(**{**{k: f[k] for k in FileView.model_fields},
                        "received_at": f["received_at"].isoformat()})
            for f in now.files
        ],
        work=[
            ValidationWorkView(
                work_id=w["work_id"], kind=w["kind"], state=w["state"],
                waiting_for=w["waiting_for"], file_id=w["input"].get("file_id"),
                error_code=w["error_code"], updated_at=w["updated_at"].isoformat(),
            )
            for w in now.work
        ],
        alerts=[
            AlertView(
                alert_id=a["alert_id"], kind=a["kind"], item_id=a["item_id"],
                created_at=a["created_at"].isoformat(),
            )
            for a in now.alerts
        ],
    )


def _settings_view(row: Row) -> ValidationSettingsView:
    return ValidationSettingsView(
        private_volume=row["private_volume"],
        outbox_volume=row["outbox_volume"],
        warehouse_id=row["warehouse_id"],
        set_by_deploy=[],
        ready=bool(row["private_volume"] and row["outbox_volume"]),
    )


# --- Refusals ---------------------------------------------------------------------------------

_TEXTS = {
    "partner_name": "The partner name",
    "product_name": "The product name",
    "expectations": "The description",
    "reason": "The reason",
    "claim": "The answer",
    "file_name": "The file name",
    "title": "The title",
    "detail": "The detail",
}
# Each code's HTTP status, and what to do about it. The record's codes, then this module's own.
ANSWERS: Final[dict[str, tuple[int, str]]] = {
    **{f"{k}_empty": (422, f"{v} is empty. Fill it in and try again.") for k, v in _TEXTS.items()},
    **{
        f"{k}_too_long": (422, f"{v} is too long. Shorten it and try again.")
        for k, v in _TEXTS.items()
    },
    **{
        f"{k}_invalid": (422, f"{v} has characters that cannot be saved. Type it again.")
        for k, v in _TEXTS.items()
    },
    "not_found": (
        404, "Nothing here has that id. Go back to your validations and open it again."
    ),
    "fact_not_found": (404, "This checklist does not ask that question. Reload the page."),
    "item_not_found": (404, "This checklist has no such item for you to answer. Reload the page."),
    "no_open_cycle": (409, "This was already sent. Start a new check to change anything."),
    "track_not_confirmed": (409, "Confirm the partner type first."),
    "validation_exists": (
        409, "There is already a validation for this product and partner type. Open that one."
    ),
    "duplicate_file": (409, "This file is already here. Choose another one."),
    "volumes_not_set": (409, "Choose the private volume and the outbox volume in settings first."),
    "not_private_volume": (409, "Files can only be stored in the private volume. Upload it again."),
    "volume_role_conflict": (
        409, "One of these volumes was already used for the other role. Choose another volume."
    ),
    "same_volume": (422, "The private volume and the outbox must be two different volumes."),
    "bad_volume_path": (422, "Write the volume as /Volumes/<catalog>/<schema>/<volume>."),
    "unknown_track": (422, "Choose one of the partner types on the screen."),
    "bad_user_agent": (
        422, "Use up to 128 letters, digits, dots, dashes or underscores, without a version."
    ),
    "reason_needed": (422, "Say why this does not apply. The partner engineer will read it."),
    "one_source_needed": (422, "Choose either a repository or an uploaded git bundle."),
    "bad_repo": (422, "Give a public GitHub repository, such as owner/name."),
    "bad_commit": (422, "Give the full 40-character commit id."),
    "bad_file_kind": (422, "Choose what the file is: a demo, a diagram, a git bundle or other."),
    "bad_start": (422, "Give the start time in seconds, zero or more."),
    "cannot_send": (409, "This is not ready to send. Finish what the checklist still needs."),
    "not_approved": (409, "Review the package and approve it before you send it."),
    "package_changed": (
        409, "Something changed since the package was approved. Review it and approve it again."
    ),
    "outbox_changed": (
        409, "The outbox volume changed since the package was approved. Approve it again."
    ),
    "file_changed": (
        409, "A file in the private volume is no longer the one that was checked."
        " Remove it and upload it again."
    ),
    "package_too_large": (
        409, "The files are too large to send together. Remove one, or upload smaller files."
    ),
    "bad_file_id": (409, "A file cannot be packaged. Remove it and upload it again."),
    "duplicate_entry": (
        409, "Two files would have the same name in the package. Remove one and upload it again."
    ),
    "outside_outbox": (
        500, "The package was not sent, because its path is not in the outbox. Check the settings."
    ),
    "outbox_timeout": (503, "The outbox took too long to answer. Send the package again."),
    "settings_missing": (500, "The settings could not be read. Restart the app."),
    "not_available_yet": (503, "This part of the app is not available yet."),
    "invalid_request": (422, "The request could not be read. Check what you entered."),
    "database_unavailable": (503, "The database cannot be reached. Try again in a minute."),
    "internal_error": (500, "Something went wrong. Try again."),
}


# Pydantic's errors for text that does not match the id pattern, or is not valid Unicode
_NOT_AN_ID = frozenset({"string_pattern_mismatch", "string_unicode"})


def _refusal(code: str) -> JSONResponse:
    if code not in ANSWERS:
        logger.error("No answer for the refusal %s", code)
        code = "internal_error"
    status, message = ANSWERS[code]
    return JSONResponse({"detail": {"code": code, "message": message}}, status_code=status)


class _Route(APIRoute):
    """Answers a refusal in this API's one shape, which the app-wide handlers would turn into a
    string. Neither what was sent nor what the database said is repeated."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def answer(request: Request) -> Response:
            try:
                return await handle(request)
            except RecordError as exc:
                return _refusal(exc.code)
            except RequestValidationError as exc:
                # An id no route could have given out is not found, like any other wrong id
                errors = exc.errors()
                wrong_id = any(e["loc"][0] == "path" for e in errors) or all(
                    e["loc"] == ("body", "file_id") and e["type"] in _NOT_AN_ID for e in errors
                )
                return _refusal("not_found" if wrong_id else "invalid_request")
            except psycopg.Error as exc:
                logger.error("Validation request failed in the database (%s)", type(exc).__name__)
                down = isinstance(exc, psycopg.OperationalError)
                return _refusal("database_unavailable" if down else "internal_error")

        return answer


# --- Routes -----------------------------------------------------------------------------------

router = APIRouter(
    prefix="/api/validations", tags=["validations"], route_class=_Route,
    responses={code: {"model": ValidationErrorView} for code in (404, 409, 422, 500, 503)},
)
_ID = r"^[A-Za-z0-9._-]{1,128}$"
Id = Annotated[str, Path(pattern=_ID)]
AlertId = Annotated[int, Path(ge=1, le=2**63 - 1)]
_BINARY: Final = {"schema": {"type": "string", "format": "binary"}}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ValidationSettingsBody(_Body):
    private_volume: str
    outbox_volume: str
    warehouse_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


class NewValidationBody(_Body):
    partner_name: str = Field(description="At most 80 characters")
    product_name: str = Field(description="At most 120 characters")


class ExpectationsBody(_Body):
    text: str = Field(description="At most 8000 characters")


class TrackBody(_Body):
    track: Track


class UserAgentBody(_Body):
    product: str = Field(description="The User-Agent's product name, without a version")


class FactBody(_Body):
    value: bool
    reason: str | None = Field(default=None, description="Needed when value is false")


class PointBody(_Body):
    title: str = Field(description="At most 200 characters")
    detail: str | None = Field(default=None, description="At most 2000 characters")
    file_id: str | None = Field(
        default=None, pattern=_ID, description="The demo that shows it"
    )
    start_s: float | None = None


class PointAnswerBody(_Body):
    state: Literal["confirmed", "dismissed"]
    title: str | None = Field(default=None, description="Left out: unchanged")
    detail: str | None = Field(default=None, description="Left out: unchanged")


class SourceBody(_Body):
    """A public GitHub repo, or an uploaded git bundle. One of the two."""

    repo: str | None = None
    commit_sha: str | None = Field(default=None, description="Left out: the repo's newest commit")
    file_id: str | None = Field(default=None, pattern=_ID)


class ClaimBody(_Body):
    words: str = Field(description="At most 4000 characters")


class ApprovePackageBody(_Body):
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


async def _owned(validation_id: Id, request: Request) -> None:
    """Refuses a validation that is not the owner's, for routes that call no record function."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await record.get_validation(conn, validation_id, owner=_owner(request))


async def _write(
    request: Request, change: Callable[..., Awaitable[Any]], validation_id: str,
    *args: Any, **given: Any,
) -> ValidationView:
    """Make one change as the owner, tell the open pages, and return the validation after it."""
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        await change(conn, validation_id, *args, **given, owner=owner)
        signals.changed(validation_id)
        return validation_view(await record.get_validation(conn, validation_id, owner=owner))


@router.get("/settings", response_model=ValidationSettingsView)
async def get_settings(request: Request) -> ValidationSettingsView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return _settings_view(await record.get_settings(conn))


@router.put("/settings", response_model=ValidationSettingsView)
async def put_settings(body: ValidationSettingsBody, request: Request) -> ValidationSettingsView:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        saved = await record.put_settings(conn, **body.model_dump(), updated_by=owner)
    emit_security_audit("validation_settings_changed", actor=owner)
    return _settings_view(saved)


@router.get("", response_model=ValidationsView)
async def list_validations(request: Request) -> ValidationsView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        found = await record.list_validations(conn, owner=_owner(request))
    return ValidationsView(validations=[summary_view(now) for now in found])


@router.post("", response_model=ValidationView, status_code=201)
async def create_validation(body: NewValidationBody, request: Request) -> ValidationView:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        new = await record.create_validation(conn, **body.model_dump(), launched_by=owner)
        return validation_view(await record.get_validation(conn, new, owner=owner))


@router.get("/{validation_id}", response_model=ValidationView)
async def get_validation(validation_id: Id, request: Request) -> ValidationView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return validation_view(
            await record.get_validation(conn, validation_id, owner=_owner(request))
        )


@router.get(
    "/{validation_id}/stream", response_class=EventSourceResponse, dependencies=[Depends(_owned)]
)
async def stream_validation(validation_id: Id) -> AsyncIterator[ValidationChangedView]:
    """FastAPI adds the keepalive, so this only ever wakes for a change."""
    frame = ServerSentEvent(
        data=ValidationChangedView(validation_id=validation_id), event="changed"
    )
    with signals.listen(validation_id) as change:
        # The first frame covers whatever changed between the page's read and this connection
        while True:
            yield frame  # type: ignore[misc]
            await change.wait()
            change.clear()


@router.post("/{validation_id}/cycles", response_model=ValidationView, status_code=201)
async def open_cycle(validation_id: Id, request: Request) -> ValidationView:
    """What a "Check my latest code" button calls: start a new round of checking.

    Saving the same repo again keeps the commit that was reviewed, so this is how a newer commit is
    looked at. The new cycle keeps the files, confirmed points, facts and repo; every item is
    checked again, and an unsent cycle is closed.
    """
    return await _write(request, record.open_resubmit, validation_id)


@router.post("/{validation_id}/alerts/{alert_id}/seen", response_model=ValidationView)
async def mark_alert_seen(
    validation_id: Id, alert_id: AlertId, request: Request
) -> ValidationView:
    return await _write(request, record.mark_alert_seen, validation_id, alert_id)


@router.put("/{validation_id}/expectations", response_model=ValidationView)
async def confirm_expectations(
    validation_id: Id, body: ExpectationsBody, request: Request
) -> ValidationView:
    return await _write(request, record.confirm_expectations, validation_id, body.text)


@router.put("/{validation_id}/track", response_model=ValidationView)
async def confirm_track(validation_id: Id, body: TrackBody, request: Request) -> ValidationView:
    """Changing it once evidence was read closes the cycle and opens one on the new checklist."""
    return await _write(request, record.confirm_track, validation_id, body.track)


@router.put("/{validation_id}/user-agent", response_model=ValidationView)
async def set_user_agent(
    validation_id: Id, body: UserAgentBody, request: Request
) -> ValidationView:
    return await _write(request, record.set_user_agent, validation_id, body.product)


@router.put("/{validation_id}/facts/{fact_id}", response_model=ValidationView)
async def set_fact(
    validation_id: Id, fact_id: Id, body: FactBody, request: Request
) -> ValidationView:
    return await _write(
        request, record.set_fact, validation_id, fact_id, body.value, body.reason
    )


@router.post(
    "/{validation_id}/files", response_model=ValidationView, status_code=201,
    dependencies=[Depends(_owned)],
    openapi_extra={
        "requestBody": {"required": True, "content": {"application/octet-stream": _BINARY}}
    },
)
async def upload_file(
    validation_id: Id,
    kind: Annotated[ValidationFileKind, Query()],
    name: Annotated[str, Query(description="At most 255 characters")],
) -> ValidationView:
    """The body is the file itself."""
    raise RecordError("not_available_yet")


@router.delete("/{validation_id}/files/{file_id}", response_model=ValidationView)
async def remove_file(validation_id: Id, file_id: Id, request: Request) -> ValidationView:
    """Withdraw a file: it stays listed as removed, and stops counting."""
    return await _write(request, record.remove_file, validation_id, file_id)


@router.get(
    "/{validation_id}/files/{file_id}/content", response_class=Response,
    dependencies=[Depends(_owned)],
    responses={
        200: {"content": {"application/octet-stream": _BINARY}},
        206: {"description": "Partial Content",
              "content": {"application/octet-stream": _BINARY}},
    },
)
async def get_file_content(
    validation_id: Id,
    file_id: Id,
    range_header: Annotated[
        str | None, Header(alias="Range", description="One range, to seek in a video")
    ] = None,
) -> Response:
    raise RecordError("not_available_yet")


@router.post("/{validation_id}/points", response_model=ValidationView, status_code=201)
async def add_point(validation_id: Id, body: PointBody, request: Request) -> ValidationView:
    return await _write(request, record.add_point, validation_id, **body.model_dump())


@router.put("/{validation_id}/points/{point_id}", response_model=ValidationView)
async def answer_point(
    validation_id: Id, point_id: Id, body: PointAnswerBody, request: Request
) -> ValidationView:
    return await _write(
        request, record.update_point, validation_id, point_id, **body.model_dump()
    )


@router.put("/{validation_id}/source", response_model=ValidationView)
async def set_source(validation_id: Id, body: SourceBody, request: Request) -> ValidationView:
    """Saving the same repo again changes nothing. To review newer code, open a new cycle."""
    return await _write(request, record.set_source, validation_id, **body.model_dump())


@router.post("/{validation_id}/items/{item_id}/claim", response_model=ValidationView)
async def add_claim(
    validation_id: Id, item_id: Id, body: ClaimBody, request: Request
) -> ValidationView:
    """What the partner says about an item. It earns no points; Databricks will check it."""
    return await _write(request, record.add_claim, validation_id, item_id, body.words)


@router.post(
    "/{validation_id}/check", response_model=ValidationView, dependencies=[Depends(_owned)]
)
async def check(validation_id: Id) -> ValidationView:
    """Check everything in the open cycle that is not settled yet."""
    raise RecordError("not_available_yet")


@router.get(
    "/{validation_id}/package", response_model=PackageView, dependencies=[Depends(_owned)]
)
async def get_package(validation_id: Id) -> PackageView:
    raise RecordError("not_available_yet")


@router.post(
    "/{validation_id}/package/approve", response_model=PackageView, dependencies=[Depends(_owned)]
)
async def approve_package(validation_id: Id, body: ApprovePackageBody) -> PackageView:
    """Approve the manifest that was shown; refused if it is no longer the same."""
    raise RecordError("not_available_yet")


@router.post(
    "/{validation_id}/package/send", response_model=PackageView, dependencies=[Depends(_owned)]
)
async def send_package(validation_id: Id) -> PackageView:
    """Write the approved package to the outbox."""
    raise RecordError("not_available_yet")
