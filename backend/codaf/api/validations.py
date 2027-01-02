"""Auto-registered owner routes for partner validations (#374), in both editions.

* ``GET``, ``PUT /api/validations/settings``: the private volume, the outbox and the warehouse.
* ``GET``, ``PUT /api/validations/settings/models``: the model of each job (the demo clips, the
  other files, the check and the double check), the default and the models PartyFact recommends
  for it (#615). ``POST .../models/check`` asks the workspace again which of them it serves. All
  three answer 503 ``not_available_yet`` until the record can do it.
* ``GET /api/validations`` lists the owner's validations; ``POST`` starts one.
* ``GET /api/validations/attempts`` is every validation the owner started, also those deleted
  from the list, and ``DELETE /api/validations/{id}`` takes one off the list and answers with the
  list (#605). Both answer 503 ``not_available_yet`` until the record can do it.
* ``GET /api/validations/{id}`` is one validation with its newest cycle. Every write below it
  answers with the same ``ValidationView`` as it stands after the write.
* ``GET /api/validations/{id}/stream``: a ``changed`` frame when the page connects and whenever
  the validation changes after that (``api/_validation_signals.py``), plus a keepalive. It runs
  no query while it is open. The page reads the validation again on a frame.
* ``POST .../files`` streams the file to the owner's private volume, and only then records it.
  ``GET .../files/{file_id}/content`` plays a checked file back.
* ``GET .../package`` is exactly what would be sent. ``approve`` and ``send`` go through
  ``validation/package.py``, the one door to the outbox; only this module may import it.
* ``GET .../package/content`` is the package that was sent, for the partner to hand over (#515).
* ``POST .../claims`` is one yes to all that the app did not see (``unseen``, #567).
* The interview has its own module, ``api/validation_interview.py`` (#568), and so has the
  demo script, ``api/validation_recording_plan.py``.
* ``POST .../questions`` takes what the partner copied in from Databricks after a send. It opens
  the next check, or adds to the open one. The app itself has no link to Databricks.
* ``POST .../check`` creates work for everything that is not settled. A change that creates work,
  or sets a date, wakes the background runner (``validation/runner.py``) once it is committed.

Volumes are read and written with the owner's own token, from the request.

Every handler passes the signed-in owner to the record (``validation/record.py``), which answers
``not_found`` for anything of anyone else's, exactly as for an id that does not exist. An item's
status, the score, the stage and the next step are computed here on the server; no request sets
one. A refusal is ``{"detail": {"code", "message"}}`` (``ANSWERS``), and never carries a database
error. Guarded like every route by ``TrustBoundaryMiddleware``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from datetime import datetime
from functools import partial
from typing import Annotated, Any, BinaryIO, Final, Literal, TypeVar
from urllib.parse import quote

import psycopg
from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from codaf.api import _validation_signals as signals
from codaf.api.views import (
    AlertView,
    AttemptsView,
    ChecklistItemView,
    CitationView,
    ComparisonView,
    CopiedQuestionView,
    EvidenceView,
    FactView,
    FileView,
    MomentView,
    NextStepView,
    NotComparedView,
    PackageApprovalEndedView,
    PackageChangeView,
    PackageEarlierItemView,
    PackageEarlierView,
    PackageEvidenceView,
    PackageFactView,
    PackageFileView,
    PackageItemView,
    PackageLeftOutPointView,
    PackageManifestView,
    PackageNotAnsweredPointView,
    PackageNotRealView,
    PackagePagesView,
    PackagePageView,
    PackagePointView,
    PackageQuestionView,
    PackageView,
    PointView,
    SeenSecretView,
    Track,
    UnseenItemView,
    ValidationChangedView,
    ValidationCycleView,
    ValidationErrorView,
    ValidationFileKind,
    ValidationModelsView,
    ValidationSettingsView,
    ValidationStage,
    ValidationSummaryView,
    ValidationsView,
    ValidationView,
    ValidationWorkView,
    View,
    WorkItemErrorView,
)
from codaf.db.pool import DbTarget, request_db_connection
from codaf.observability import emit_security_audit
from codaf.tasks import stop_tasks
from codaf.validation import (
    compared,
    log_checks,
    next_step,
    package,
    record,
    rewording,
    volumes,
)
from codaf.validation.file_checks import MAX_BYTES, MAX_DEMO_SECONDS, secret_in, without_secrets
from codaf.validation.gateway import AuthExpired, GatewayError, TemporaryFailure
from codaf.validation.log_checks import USER_AGENT_HELP
from codaf.validation.record import RecordError, Row, Snapshot
from codaf.validation.status import FILE_SOURCES

logger = logging.getLogger(__name__)

# --- The stage and the next step --------------------------------------------------------------


def _question_title(asked: Row) -> str | None:
    item_id = asked["item_id"]
    return package._item_of(asked["checklist"], item_id)["title"] if item_id else None


def has_open_place(now: Snapshot) -> bool:
    """A file seems to show a password or a token, and the partner said nothing about it (#510)."""
    return bool(package.open_places(now))


def stage_and_next_step(
    now: Snapshot, *, package_approved: bool = False
) -> tuple[ValidationStage, NextStepView]:
    """``validation/next_step.py`` with what only the package knows. The screens, the list and the
    agent's state check all call this, so they never disagree."""
    return next_step.stage_and_next_step(
        now, package_approved=package_approved, has_open_place=has_open_place)


def sent_path(now: Snapshot) -> str | None:
    """Where the package that was sent is: a file in the partner's own outbox. An approved row can
    have a path too, from a send that failed."""
    row = now.package
    return row["outbox_path"] if row is not None and row["state"] == "written" else None


def sent_sha256(now: Snapshot) -> str | None:
    """The fingerprint of the file at ``sent_path``, from when it was written."""
    row = now.package
    return row["zip_sha256"] if row is not None and row["state"] == "written" else None


# --- Views ------------------------------------------------------------------------------------

_V = TypeVar("_V", bound=View)
_T = TypeVar("_T")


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
    good = isinstance(value, kind) and (kind is bool or not isinstance(value, bool))
    return value if good else None


def _hidden(value: Any) -> str | None:
    """A reader's words without what looks like a password or a token: the page names the place
    (``package.seen_secrets``) and never the value (#525)."""
    return without_secrets(_one(value, str))


def _moments(value: Any) -> list[MomentView]:
    """The moments that are sent (``package.moment_times``), with what was seen at them."""
    return [
        MomentView(
            **times, what=_hidden(m.get("what")) or "", on_screen=_hidden(m.get("on_screen"))
        )
        for m in (value if isinstance(value, list) else [])
        if (times := package.moment_times(m)) is not None
    ]


def _evidence_view(row: Row) -> EvidenceView:
    source, subject, given = row["source"], row["subject"], row["evidence"]
    return EvidenceView(
        source=source,
        answer=row["observation"],
        observed_at=row["observed_at"].isoformat(),
        file_id=subject if source in FILE_SOURCES else None,
        commit_sha=subject if source == "repo" else None,
        words=_one(given.get("words"), str),
        from_check=_one(given.get("from_check"), int),
        reasoning=_hidden(given.get("reasoning")),
        citations=[c.model_copy(update={"text": _hidden(c.text)})
                   for c in _parts(CitationView, given.get("citations"))],
        not_read=_strings(given.get("not_read")),
        moments=_moments(given.get("moments")),
        sound_read=_one(given.get("sound_read"), bool),
        labels=[_hidden(v) or "" for v in _strings(given.get("labels"))],
        page=_one(given.get("page"), int),
        log_window=subject if source == "log" else None,
        log_rows=_one(given.get("row_count"), int),
    )


def _evidence(now: Snapshot) -> dict[str, list[EvidenceView]]:
    """Per item, the answers its status rests on."""
    shown: dict[str, list[EvidenceView]] = {}
    for row in compared.counting(now):
        shown.setdefault(row["item_id"], []).append(_evidence_view(row))
    return shown


def _progress(now: Snapshot, *, package_approved: bool = False) -> dict[str, Any]:
    stage, next_step = stage_and_next_step(now, package_approved=package_approved)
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
        "score": now.score.total,
        "score_shown": now.score.shown,
        "score_by_word": now.score.by_word,
        "can_send": now.can_send and now.is_open,
        "items_verified": verified,
        "items_total": total,
        "cycle_number": now.cycle["number"],
        "sent_at": _at(now.cycle["sent_at"]),
        "can_delete": None,
    }


def summary_view(now: Snapshot, *, package_approved: bool = False) -> ValidationSummaryView:
    return ValidationSummaryView(
        **_progress(now, package_approved=package_approved), open_alerts=len(now.alerts)
    )


def _stops(now: Snapshot) -> list[Any]:
    return [*now.stops, *([] if now.is_open else ["already_sent"])]


# The record's own words for the yearly check, as the API says them. The page calls it that (#531),
# and never a renewal
_ALERT_KINDS = {"renewal_started": "new_check_started", "lapsed": "time_to_check_again"}


def _origin(origin: str) -> Literal["first", "repeated"]:
    """What started a repeated check is no part of it: the alert says that it is the yearly one."""
    return "first" if origin == "first" else "repeated"


def validation_view(
    now: Snapshot, *, package_approved: bool = False, leftover: str | None = None
) -> ValidationView:
    said, cycle, checklist = now.validation, now.cycle, now.checklist
    evidence = _evidence(now)
    unanswered: Row = {"value": None, "reason": None, "answered_at": None}
    progress = _progress(now, package_approved=package_approved)
    own_look = record.need_own_look(now.points)
    unseen, left_out = record.unseen(now), record.left_out(now)
    headings = record.headings(unseen)
    seen: dict[str, list[SeenSecretView]] = {}
    for place in package.seen_secrets(now):
        seen.setdefault(place["file_id"], []).append(SeenSecretView(**place))
    return ValidationView(
        **progress,
        track_confirmed_at=_at(said["track_confirmed_at"]),
        proposed_track=said["proposed_track"],
        proposed_track_reason=_hidden(said["proposed_track_reason"]),
        expectations=said["expectations"],
        expectations_confirmed_at=_at(said["expectations_confirmed_at"]),
        user_agent_product=said["user_agent_product"],
        stops=_stops(now),
        comparison=ComparisonView(
            items_compared=now.comparison[0], items_to_compare=now.comparison[1]
        ) if now.comparison else None,
        not_compared=[
            NotComparedView(**n) for n in compared.by_evidence(compared.not_compared(now))
        ],
        check_note=None if next_step.asks_for_check(progress["next_step"])
        else next_step.check_note(now),
        demo_limit_s=MAX_DEMO_SECONDS,
        demo_left_s=now.demo_seconds_left,
        package_path=sent_path(now),
        package_sha256=sent_sha256(now),
        told_databricks_at=_at(cycle["told_at"]),
        outbox_leftover=leftover,
        cycle=ValidationCycleView(
            cycle_id=cycle["cycle_id"],
            number=cycle["number"],
            origin=_origin(cycle["origin"]),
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
                status=r.status, by_word=r.by_word, applies_when=list(r.item.applies_when),
                unmet=[list(group) for group in r.unmet],
                evidence=evidence.get(r.item.id, []),
            )
            for r in now.results
        ],
        unseen=[
            UnseenItemView(
                item_id=i.id, words=record.plain_words(i), group=headings.get(i.id),
                left_out=i.id in left_out,
            ) for i in unseen
        ],
        unseen_digest=record.digest_of(unseen),
        facts=[
            FactView(
                fact_id=f.id, question=f.question, value=answer["value"], reason=answer["reason"],
                answered_at=_at(answer["answered_at"]),
            )
            for f in (checklist.facts if checklist else ())
            for answer in (now.facts.get(f.id, unanswered),)
        ],
        points=[
            PointView(**{
                **{k: p.get(k) for k in PointView.model_fields},
                **({} if package._is_typed(p) else {
                    k: _hidden(p[k]) for k in ("title", "detail")}),
                "evidence_text": _hidden(p["evidence_text"]),
                "edited": record.was_edited(p), "read_as": _hidden(record.read_as(p)),
                "answered": record.was_answered(p),
                "clip_withdrawn": record.clip_withdrawn(p, now.files),
                "own_look": p["point_id"] in own_look,
            })
            for p in now.points
        ],
        questions=[
            CopiedQuestionView(
                title=_question_title(q),
                **{k: q[k] for k in ("question_id", "item_id", "words", "answer", "after_check")},
            )
            for q in now.questions
        ],
        last_sent_check=cycle["last_sent"],
        files=[
            FileView(**{**{k: f.get(k) for k in FileView.model_fields},
                        "received_at": f["received_at"].isoformat(),
                        "seen_secrets": seen.get(f["file_id"])})
            for f in now.files
        ],
        work=[
            ValidationWorkView(
                work_id=w["work_id"], kind=w["kind"], state=w["state"],
                waiting_for=w["waiting_for"], file_id=w["input"].get("file_id"),
                error_code=w["error_code"], updated_at=w["updated_at"].isoformat(),
                needs=(w["input"].get("needs") or {}).get("statement"),
                failed_items=[
                    WorkItemErrorView(item_id=i, error_code=code)
                    for i, code in (w["input"].get("failed_items") or {}).items()
                ] or None,
                tries_again_at=_at(record.tries_again_at(w)),
            )
            for w in now.work
        ],
        alerts=[
            AlertView(
                alert_id=a["alert_id"], item_id=a["item_id"],
                kind=_ALERT_KINDS.get(a["kind"], a["kind"]),
                created_at=a["created_at"].isoformat(),
            )
            for a in now.alerts
        ],
    )


def _manifest_view(manifest: dict[str, Any]) -> PackageManifestView:
    """The manifest itself, for the screen: nothing in here comes from anywhere else."""

    def files(rows: list[Row]) -> list[PackageFileView]:
        return [
            PackageFileView(**{k: f.get(k) for k in PackageFileView.model_fields}) for f in rows
        ]

    claims = {c["item_id"]: c for c in manifest["claims"]}
    return PackageManifestView(
        **{k: manifest[k] for k in (
            "partner_name", "product_name", "track", "cycle_number", "score", "expectations",
            "commit_sha", "app_version", "validation_id", "cycle_id",
        )},
        # Older manifests in the record also say what started a repeated check
        origin=_origin(manifest["origin"]),
        format_version=manifest["format"],
        checklist=manifest["checklist"]["id"],
        checklist_sha256=manifest["checklist"]["sha256"],
        files=files(manifest["files"]),
        removed_files=files(manifest["withdrawn_files"]),
        not_compared=[NotComparedView(**n) for n in manifest["not_compared"]]
        if "not_compared" in manifest else None,
        earlier_contradictions=[
            PackageEarlierView(
                check_number=e["check"],
                items=[
                    PackageEarlierItemView(
                        item_id=i["id"],
                        **{k: i[k] for k in ("title", "must_pass", "moments")},
                    )
                    for i in e["items"]
                ],
                **{k: e[k] for k in ("source", "file_id", "name", "sha256", "commit_sha", "why")},
            )
            for e in manifest["earlier_contradictions"]
        ] if "earlier_contradictions" in manifest else None,
        points=[
            # An older package does not say whether a point was edited
            PackagePointView(**{k: p.get(k) for k in PackagePointView.model_fields})
            for p in manifest["points"]
        ],
        left_out_points=[PackageLeftOutPointView(**p) for p in manifest["left_out_points"]]
        if "left_out_points" in manifest else None,
        points_not_answered=[
            PackageNotAnsweredPointView(**p) for p in manifest["points_not_answered"]
        ] if "points_not_answered" in manifest else None,
        questions=[
            PackageQuestionView(**q) for q in manifest["questions_copied_by_partner"]
        ] if "questions_copied_by_partner" in manifest else None,
        not_real=[
            PackageNotRealView(**r) for r in manifest["partner_says_not_real"]
        ] if "partner_says_not_real" in manifest else None,
        pages=PackagePagesView(**manifest["pages"]) if "pages" in manifest else None,
        facts=[
            PackageFactView(fact_id=f["id"], value=f["value"], reason=f["reason"])
            for f in manifest["facts"]
        ],
        items=[
            PackageItemView(
                item_id=i["id"], title=i["title"], must_pass=i["must_pass"], status=i["status"],
                claim=claims.get(i["id"], {}).get("words"),
                claim_from_check=claims.get(i["id"], {}).get("from_check"),
                unanswered=i.get("unanswered"),
                evidence=[
                    PackageEvidenceView(
                        source=e["source"], answer=e["observation"], file_id=e.get("file_id"),
                        moments=e.get("moments", []), from_check=e.get("from_check"),
                        found_before_rewording=e.get("found_before_rewording"),
                    )
                    for e in i["evidence"]
                ],
            )
            for i in manifest["items"]
        ],
    )


def _settings_view(row: Row, deploy: dict[str, str | None]) -> ValidationSettingsView:
    private = deploy["private_override"] or row["private_volume"]
    outbox = deploy["outbox_override"] or row["outbox_volume"]
    return ValidationSettingsView(
        private_volume=private,
        outbox_volume=outbox,
        warehouse_id=row["warehouse_id"],
        set_by_deploy=[
            *(["private_volume"] if deploy["private_override"] else []),  # type: ignore[list-item]
            *(["outbox_volume"] if deploy["outbox_override"] else []),  # type: ignore[list-item]
        ],
        ready=bool(private and outbox),
    )


# --- Refusals ---------------------------------------------------------------------------------

_TEXTS = {
    "partner_name": "The partner name",
    "product_name": "The product name",
    "expectations": "The description",
    "reason": "The reason",
    "claim": "The answer",
    "question": "The question",
    "reply": "Your answer",
    "file_name": "The file name",
    "title": "The title",
    "detail": "The detail",
}
_TOO_LARGE = {
    "demo": "Split the video into shorter clips, or export it at a lower resolution.",
    "diagram": "Export it at a lower resolution.",
    "other": "Split it, or export it with smaller pictures.",
    "repo_bundle": "Give the public repository instead.",
}
# Each keeps a copy of the package on the app's disk (``package.MAX_ZIP_BYTES``) until it ends
MAX_DOWNLOADS = 2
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
    **{
        f"{kind}_too_large": (
            422, f"This file is over the limit of {MAX_BYTES[kind] // 1_000_000} MB. {advice}"
        )
        for kind, advice in _TOO_LARGE.items()
    },
    **{code: (422, words) for code, words in USER_AGENT_HELP.items()},
    "not_found": (
        404, "Nothing here has that id. Go back to your validations and open it again."
    ),
    "fact_not_found": (404, "This checklist does not ask that question. Reload the page."),
    "item_not_found": (404, "This checklist has no such item for you to answer. Reload the page."),
    # The outbox is the partner's own, so not "sent" (#464)
    "no_open_cycle": (
        409, "A package of this check is already in your outbox. Start a new check to change"
        " anything."
    ),
    "nothing_sent": (
        409, "No package was put in your outbox yet, so there is nothing for Databricks to ask"
        " about. Do that first."
    ),
    "not_the_last_sent": (
        409, "This page is not about the last package that was put in your outbox. Reload it."
    ),
    "nothing_to_download": (
        409, "No package of this check is in your outbox, so there is nothing to download. Reload"
        " the page."
    ),
    "package_altered": (
        409, "The file in your outbox is not the package you approved any more, so it was not"
        " downloaded. Do not hand it over. Start a new check to make a new package."
    ),
    "package_gone": (
        409, "The package is no longer in your outbox, so it cannot be downloaded. Put it back, or"
        " start a new check to make a new one."
    ),
    "download_busy": (
        409, f"{MAX_DOWNLOADS} downloads are still running. One that broke off can count for up to"
        f" {package.READ_SECONDS / 60:.0f} minutes. Try again after that."
    ),
    "copy_not_stored": (
        503, "The app could not store the copy that it checks first, so nothing was downloaded."
        " Its disk may be full. Try again later."
    ),
    "not_a_package": (
        409, "The app has no valid place for this package in its records, so nothing was"
        " downloaded. Start a new check to make a new package."
    ),
    "too_many_questions": (
        409, f"One check can answer {record.MAX_QUESTIONS} questions. Put some of them together,"
        " or remove one."
    ),
    "track_not_confirmed": (409, "Confirm the partner type first."),
    "validation_exists": (
        409, "There is already a validation for this product and partner type. Open that one."
    ),
    "no_demo_time_left": (
        409, f"Your recordings may be {MAX_DEMO_SECONDS // 60} minutes long together, and they are."
        " Remove one to make room for another."
    ),
    "duplicate_file": (409, "This file is already here. Choose another one."),
    "volumes_not_set": (409, "Choose the private volume and the outbox volume in settings first."),
    "not_private_volume": (409, "Files can only be stored in the private volume. Upload it again."),
    "volume_role_conflict": (
        409, "One of these volumes was already used for the other role. Choose another volume."
    ),
    "outbox_not_empty": (
        409, "The volume for approved packages has something else in it, maybe your uploads, so it"
        " is not used. Choose a new or empty volume for them. If the deployment set it, ask"
        " whoever deployed this app."
    ),
    "outbox_too_full": (
        409, "The volume for approved packages has too many files to look through, so it is not"
        " used. Choose a new or empty volume for them."
    ),
    "outbox_not_listed": (
        409, "The app could not look inside the volume for approved packages, so it is not used."
        " Ask its owner for READ VOLUME and WRITE VOLUME, or choose another volume."
    ),
    "outbox_not_found": (
        409, "The volume for approved packages is not there, or you cannot see it. Create it"
        " first, or choose another volume."
    ),
    "private_not_empty": (
        409, "The volume for your uploads has something else in it, maybe approved packages, so it"
        " is not used. Choose a new or empty volume, or the one your uploads were in before. If"
        " the deployment set it, ask whoever deployed this app."
    ),
    "private_too_full": (
        409, "The app could not look through all of the volume for your uploads, so it is not used."
        " Choose another volume that is new or empty. If the deployment set it, ask whoever"
        " deployed this app."
    ),
    "private_not_listed": (
        409, "The app could not look inside the volume for your uploads, so it is not used. Ask"
        " its owner for READ VOLUME and WRITE VOLUME, or choose another volume."
    ),
    "private_not_found": (
        409, "The volume for your uploads is not there, or you cannot see it. Create it first, or"
        " choose another volume."
    ),
    "private_no_answer": (
        503, "The volume for your uploads did not answer in time, so it is not used yet. Try again"
        " in a minute, or choose another volume."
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
    "source_unchanged": (
        409, "This code is saved already, so nothing changed, and newer commits are not looked at."
        " To have your newest code read, choose \"Check my latest code\". It starts a new check."
    ),
    "bad_commit": (422, "Give the full 40-character commit id."),
    "bad_file_kind": (422, "Choose what the file is: a demo, a diagram, a git bundle or other."),
    "points_changed": (
        409, "Some of these moments changed or were answered since you saw them, so nothing was"
        " saved. Look at the list again."
    ),
    "draft_changed": (
        409, "This list changed since you saw it, so nothing was saved. Look at the list again."
    ),
    "card_changed": (
        409, "This summary changed since you saw it, so nothing was saved. Look at it again."
    ),
    "draft_incomplete": (
        409, "The description or the type of your product is missing. Fill it in and try again."
    ),
    "point_needs_look": (
        409, "One of these moments shows what looks like a password or a token, so nothing was"
        " saved. Answer that one by itself."
    ),
    "bad_start": (422, "Give the start time in seconds, zero or more."),
    "cannot_send": (
        409, "This is not ready to send. It needs your description, your partner type, a recording"
        " and a diagram."
    ),
    # ``package.SecretFound`` has better words: which kind, and where
    "secret_found": (
        409, "Something in the package looks like a password or a token. Take it out, then approve"
        " the package again."
    ),
    "not_approved": (409, "Review the package and approve it before you send it."),
    "package_changed": (
        409, "Something changed since the package was approved. Review it and approve it again."
    ),
    "package_not_named": (
        422, "Nothing was sent, because this page is out of date. Reload it, read the package and"
        " send it again."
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
        409, "The outbox volume changed while this was being sent, so nothing was sent. Send the"
        " package again."
    ),
    "outbox_timeout": (503, "The outbox took too long to answer. Send the package again."),
    "busy": (409, "Another change to this validation is not finished. Try again in a minute."),
    "validation_sent": (409, "A sent validation cannot be deleted."),
    # A write of a send that did not finish may still land, so it can clear by waiting ...
    "package_in_outbox": (
        409, "A package of it may still be in your outbox from a send that did not finish. Try"
        " again in a few minutes."
    ),
    # ... but a package the owner may not remove (403) never does: the refusal carries its path
    "package_left_in_outbox": (
        409, "A package of it is still in your outbox from a send that did not finish, and"
        " PartyFact was not allowed to remove it, so nothing was deleted. Delete that package"
        " yourself, or ask the volume's owner for WRITE VOLUME, then try again."
    ),
    "settings_missing": (500, "The settings could not be read. Restart the app."),
    "set_by_deploy": (
        409, "The deployment sets this volume, so it cannot be changed here."
    ),
    # The models in settings (#615). The owner reads these, in the voice of AGENTS.md rule 20
    "model_not_offered": (
        422, "We only offer models we've tested for this job, and that one isn't one of them."
        " Please pick one from the list."
    ),
    "same_model_twice": (
        422, "The double check needs its own model, not the one that checks the findings, so a"
        " second pair of eyes looks at them. Please pick another one for it."
    ),
    "model_not_served": (
        409, "Your workspace doesn't offer that model right now, so it can't be used. Please pick"
        " another one, or ask a workspace admin for access to it."
    ),
    "model_set_by_deploy": (
        409, "Whoever set up this app chose the model for this job, so it can't be changed here."
        " Ask them if you need a different one."
    ),
    "models_not_listed": (
        503, "We couldn't ask your workspace which models it offers just now. Please try again in"
        " a minute."
    ),
    "upload_timeout": (
        422, "The upload took too long. Use a faster connection, or upload a smaller file."
    ),
    "upload_cut_off": (422, "The upload stopped before its end. Upload the file again."),
    "file_not_checked": (409, "This file cannot be opened, because it did not pass a check yet."),
    "bad_range": (416, "The file is shorter than that. Open it again from the start."),
    "sign_in_expired": (409, "Your sign-in to Databricks has expired. Reload the page."),
    "storage_no_access": (
        409, "You do not have access to this volume. Ask its owner for READ VOLUME and WRITE"
        " VOLUME."
    ),
    "storage_not_found": (
        409, "The volume, or the file in it, is not there. Check the volumes in settings, or"
        " upload the file again."
    ),
    "storage_unavailable": (503, "The volume did not answer. Try again in a minute."),
    "storage_refused": (500, "The volume refused the request. Check the volumes in settings."),
    "invalid_request": (422, "The request could not be read. Check what you entered."),
    "not_available_yet": (503, "This part of the app is not available yet."),
    "database_unavailable": (503, "The database cannot be reached. Try again in a minute."),
    "internal_error": (500, "Something went wrong. Try again."),
}


# Pydantic's errors for text that does not match the id pattern, or is not valid Unicode
_NOT_AN_ID = frozenset({"string_pattern_mismatch", "string_unicode"})


def _storage_code(error: GatewayError) -> str:
    """The refusal for a volume that did not do what was asked."""
    if isinstance(error, AuthExpired):
        return "sign_in_expired"
    if isinstance(error, TemporaryFailure):
        return "storage_unavailable"
    # Over its own recorded size: not the file that was checked
    return {"http_403": "storage_no_access", "http_404": "storage_not_found",
            "too_large": "file_changed"}.get(error.code, "storage_refused")


_LOOKING_AGAIN = (
    "Your files, your logs or your code are still being looked at. Approve the package once that is"
    " done. It ends by itself: if it cannot be done, you can go on without it."
)


def _refusal(code: str, *, words: str | None = None, **more: Any) -> JSONResponse:
    if code not in ANSWERS:
        logger.error("No answer for the refusal %s", code)
        code = "internal_error"
    status, message = ANSWERS[code]
    return JSONResponse(
        {"detail": {"code": code, "message": words or message, **more}}, status_code=status
    )


# The database undid the whole change and says so. psycopg files both under ``OperationalError``,
# with the lost connections that leave it open whether the change was stored.
_UNDONE = (psycopg.errors.DeadlockDetected, psycopg.errors.LockNotAvailable)


class _Route(APIRoute):
    """Answers a refusal in this API's one shape, which the app-wide handlers would turn into a
    string. Neither what was sent nor what the database said is repeated."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def answer(request: Request) -> Response:
            try:
                return await handle(request)
            except package.CannotSend as exc:
                words = _LOOKING_AGAIN if exc.stops == ["still_checking"] else None
                return _refusal(exc.code, words=words, stops=exc.stops)
            except package.SecretFound as exc:
                return _refusal(exc.code, words=exc.words)
            except RecordError as exc:
                return _refusal(exc.code)
            except GatewayError as exc:
                logger.warning("A volume request failed: %s", exc.code)
                return _refusal(_storage_code(exc))
            except RequestValidationError as exc:
                # An id no route could have given out is not found, like any other wrong id
                errors = exc.errors()
                wrong_id = any(e["loc"][0] == "path" for e in errors) or all(
                    e["loc"] == ("body", "file_id") and e["type"] in _NOT_AN_ID for e in errors
                )
                return _refusal("not_found" if wrong_id else "invalid_request")
            except _UNDONE as exc:
                logger.warning("A validation request lost its lock (%s)", type(exc).__name__)
                return _refusal("busy")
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
UPLOAD_SECONDS = 900.0  # for a whole file: the largest needs about 1 Mbit/s
_BINARY: Final = {"schema": {"type": "string", "format": "binary"}}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ValidationSettingsBody(_Body):
    private_volume: str
    outbox_volume: str
    warehouse_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


_CHOICE = "Left out: unchanged. Null: back to the default"


class ValidationModelsBody(_Body):
    """The owner's choice for each job (#615): one of its options that is available, and for
    double_check never the model that check then uses. Only what is sent changes."""

    clip_reader: str | None = Field(default=None, max_length=200, description=_CHOICE)
    file_reader: str | None = Field(default=None, max_length=200, description=_CHOICE)
    check: str | None = Field(default=None, max_length=200, description=_CHOICE)
    double_check: str | None = Field(default=None, max_length=200, description=_CHOICE)


class NewValidationBody(_Body):
    partner_name: str = Field(description="At most 80 characters")
    product_name: str = Field(description="At most 120 characters")


class ExpectationsBody(_Body):
    text: str = Field(description="At most 8000 characters")


class TrackBody(_Body):
    track: Track


class UserAgentBody(_Body):
    product: str = Field(description="The User-Agent as it is sent, such as Acme_Sync/1.2")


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
    detail: str | None = Field(
        default=None,
        description="Left out: unchanged, but a new title for what a demo shows also replaces the"
        " longer text of the demo's reader",
    )


class PointAnswersBody(_Body):
    """The points that were on the screen and had no answer. All of them are saved, or none."""

    state: Literal["confirmed", "proposed"] = Field(
        description="proposed: take it back, for those not answered otherwise since"
    )
    point_ids: list[Annotated[str, Field(pattern=_ID)]] = Field(min_length=1, max_length=1000)


class SourceBody(_Body):
    """A public GitHub repo, or an uploaded git bundle. One of the two."""

    repo: str | None = None
    commit_sha: str | None = Field(default=None, description="Left out: the repo's newest commit")
    file_id: str | None = Field(default=None, pattern=_ID)


class ClaimBody(_Body):
    words: str = Field(description="At most 4000 characters")


class ClaimsBody(_Body):
    """The list ``unseen`` as it was on the screen: each of its lines is in one of the two."""

    listed: list[Annotated[str, Field(pattern=_ID)]] = Field(
        max_length=1000, description="item_id of each line that the partner says yes to")
    left_out: list[Annotated[str, Field(pattern=_ID)]] = Field(
        max_length=1000, description="item_id of each line that they took out. It stays open")
    digest: str = Field(
        max_length=64, description="unseen_digest of the view that the list was drawn from")


class CopiedQuestionBody(_Body):
    words: str = Field(description="As the partner pasted it. At most 4000 characters")
    item_id: str | None = Field(default=None, description="Left out: not about one item")


class CopiedQuestionsBody(_Body):
    questions: list[CopiedQuestionBody] = Field(description="At most 20 for one check")


class QuestionAnswerBody(_Body):
    answer: str = Field(description="At most 4000 characters")


class ToldBody(_Body):
    check: int = Field(description="cycle_number of the validation on the screen", ge=1, le=10**6)
    told: bool = Field(description="False takes it back")


class ApprovePackageBody(_Body):
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class SeenSecretBody(_Body):
    """One row of ``seen_secrets``, as it was shown, and what the partner says about it."""

    file_id: str = Field(pattern=_ID)
    start_s: int | None = Field(ge=0, le=2**31 - 1)
    page: int | None = Field(ge=1, le=2**31 - 1)
    kinds: list[Annotated[str, Field(max_length=64)]] = Field(min_length=1, max_length=50)
    not_real: bool = Field(description="False takes it back")


class SendPackageBody(_Body):
    manifest_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$",
        description="Always send it: the hash of the package on the screen. Another approval may"
        " have replaced that one, and without it the send is refused",
    )


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


async def _owned(validation_id: Id, request: Request) -> None:
    """Refuses a validation that is not the owner's, for routes that call no record function."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await record.get_validation(conn, validation_id, owner=_owner(request))


def _deploy(request: Request) -> dict[str, str | None]:
    """The volumes the deployment set, which win over the saved settings."""
    settings = request.app.state.settings
    return {
        "private_override": settings.validation_private_volume,
        "outbox_override": settings.validation_outbox_volume,
    }


def _access(request: Request) -> dict[str, str]:
    """The workspace, and the owner's own token for it. Without one a volume says "sign in"."""
    host = (os.environ.get("DATABRICKS_HOST") or "").strip()
    return {
        "host": host if "://" in host else f"https://{host}",
        "token": request.headers.get("x-forwarded-access-token", "").strip(),
    }


async def _outbox(db: DbTarget, request: Request) -> str | None:
    """The outbox in use, or None while none is set."""
    return _deploy(request)["outbox_override"] or (await record.get_settings(db))["outbox_volume"]


async def _package_approved(db: DbTarget, now: Snapshot, request: Request) -> bool:
    """For ``stage_and_next_step``. ``now`` must hold what each observation cites."""
    if now.package is None or now.package["state"] != "approved":
        return False
    return package.is_approved(
        now, await _outbox(db, request), await package.approved_manifest(db, now)
    )


async def _view(db: DbTarget, validation_id: str, request: Request) -> ValidationView:
    now = await record.get_validation(db, validation_id, owner=_owner(request))
    unsent = await record.unsent_packages(db, validation_id, owner=_owner(request))
    left = package.leftover_packages(
        now, unsent, await _outbox(db, request), await package.approved_manifest(db, now)
    ) if unsent else []
    return validation_view(
        now, package_approved=await _package_approved(db, now, request),
        leftover=left[0]["outbox_path"] if left else None,
    )


# Changes that neither create work nor set a date, so they give the runner no reason to look
_NO_WORK = frozenset({
    record.mark_alert_seen, record.add_claim, record.answer_question, record.remove_question,
    record.set_told, record.claim_all,
})


def _wake_runner(request: Request, reason: str) -> None:
    """Call it after the commit: the runner looks at once, and must find what was written."""
    runner = getattr(request.app.state, "validation_runner", None)
    if runner is not None:
        runner.kick(reason)


async def _changed(request: Request, validation_id: str) -> None:
    """After every committed change: tell the open pages, and take back a package that a failed
    send may have left in the outbox, if it is no longer what the owner approved.

    The change itself stands whatever happens here. What could not be removed shows in the view.
    """
    signals.changed(validation_id)
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        if not await record.unsent_packages(conn, validation_id, owner=owner):
            return
        outbox = await _outbox(conn, request)
    try:
        cleared = await package.take_back(
            request.app.state.db_pool, validation_id, owner=owner, outbox=outbox,
            remove=partial(package.remove_from_outbox, **_access(request)),
        )
    except (RecordError, psycopg.Error) as exc:
        logger.warning("Unsent packages were not looked at: %s", type(exc).__name__)
        return
    if cleared:
        emit_security_audit(
            "validation_package_taken_back", actor=owner, details={"validation_id": validation_id}
        )


async def _write(
    request: Request, change: Callable[..., Awaitable[Any]], validation_id: str,
    *args: Any, **given: Any,
) -> ValidationView:
    """Make one change as the owner, and return the validation after it."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await change(conn, validation_id, *args, **given, owner=_owner(request))
    if change not in _NO_WORK:
        _wake_runner(request, "the owner changed something")
    await _changed(request, validation_id)
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _view(conn, validation_id, request)


async def _after_the_description(request: Request, validation_id: str) -> ValidationView:
    """After a commit that may have changed the description: wake the runner once, tell the pages,
    and let the judge say if the change is a small one (#514). It can take some seconds, so what
    was saved is told before that, and told again if there is a verdict."""
    _wake_runner(request, "the owner changed something")
    await _changed(request, validation_id)
    if await rewording.judge_saved(
        partial(request_db_connection, request), validation_id, owner=_owner(request),
        ask=partial(rewording.judge, **_access(request)),
    ):
        await _changed(request, validation_id)
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _view(conn, validation_id, request)


@router.get("/settings", response_model=ValidationSettingsView)
async def get_settings(request: Request) -> ValidationSettingsView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return _settings_view(await record.get_settings(conn), _deploy(request))


@router.put("/settings", response_model=ValidationSettingsView)
async def put_settings(body: ValidationSettingsBody, request: Request) -> ValidationSettingsView:
    owner, deploy = _owner(request), _deploy(request)
    for asked, fixed in (
        (body.private_volume, deploy["private_override"]),
        (body.outbox_volume, deploy["outbox_override"]),
    ):
        if fixed is not None and record.parse_volume(asked) != fixed:
            raise RecordError("set_by_deploy")
    async with request_db_connection(request) as conn:
        assert conn is not None
        await record.check_volume_roles(conn, body.private_volume, body.outbox_volume)
        in_use = await record.is_private(conn, body.private_volume)
        known = await record.is_outbox(conn, body.outbox_volume)
    if not in_use:
        await volumes.check_private(body.private_volume, **_access(request))
    if not known:
        await volumes.check_outbox(body.outbox_volume, **_access(request))
    async with request_db_connection(request) as conn:
        assert conn is not None
        saved = await record.put_settings(conn, **body.model_dump(), updated_by=owner)
    emit_security_audit("validation_settings_changed", actor=owner)
    return _settings_view(saved, deploy)


# The models have their own routes (#615): the volumes' PUT replaces every volume and looks at
# them first. Before ``/{validation_id}``, like ``/settings``.
@router.get("/settings/models", response_model=ValidationModelsView)
async def get_models() -> ValidationModelsView:
    """What each job uses and could use. It never asks the workspace: the check below does."""
    raise RecordError("not_available_yet")


@router.put("/settings/models", response_model=ValidationModelsView)
async def put_models(body: ValidationModelsBody) -> ValidationModelsView:
    """Refuses a model outside a job's options (``model_not_offered``; for clip_reader, one that
    cannot read video is never an option), one the workspace did not serve at the last check
    (``model_not_served``), another model for a job the deployment set (``model_set_by_deploy``),
    and the model that check then uses as the double check (``same_model_twice``), also when
    either is the default. Nothing is saved then."""
    raise RecordError("not_available_yet")


@router.post("/settings/models/check", response_model=ValidationModelsView)
async def check_models() -> ValidationModelsView:
    """Asks the workspace again which models it serves, and answers the same view. Its refusal
    when the workspace does not say: ``models_not_listed``."""
    raise RecordError("not_available_yet")


@router.get("", response_model=ValidationsView)
async def list_validations(request: Request) -> ValidationsView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        found = await record.list_validations(conn, owner=_owner(request))
        cards = []
        for now in found:
            approved = False
            if now.package is not None and now.package["state"] == "approved":
                # The list leaves out what each observation cites, which an approval covers
                now = await record.get_validation(
                    conn, now.validation["validation_id"], owner=_owner(request)
                )
                approved = await _package_approved(conn, now, request)
            cards.append(summary_view(now, package_approved=approved))
    return ValidationsView(validations=cards)


@router.post("", response_model=ValidationView, status_code=201)
async def create_validation(body: NewValidationBody, request: Request) -> ValidationView:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        new = await record.create_validation(conn, **body.model_dump(), launched_by=owner)
        return validation_view(await record.get_validation(conn, new, owner=owner))


# Before ``/{validation_id}``, like ``/settings``: ``Id`` would take "attempts" for an id
@router.get("/attempts", response_model=AttemptsView)
async def list_attempts() -> AttemptsView:
    """Every validation the owner started, deleted ones too, each with when it was started."""
    raise RecordError("not_available_yet")


@router.get("/{validation_id}", response_model=ValidationView)
async def get_validation(validation_id: Id, request: Request) -> ValidationView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _view(conn, validation_id, request)


@router.delete(
    "/{validation_id}", response_model=ValidationsView, dependencies=[Depends(_owned)]
)
async def delete_validation(validation_id: Id) -> ValidationsView:
    """Take it off the list and every screen; its records and files stay. A sent one cannot be."""
    raise RecordError("not_available_yet")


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
async def open_cycle(
    validation_id: Id, request: Request,
    everything: Annotated[
        bool, Query(description="Compare all evidence again, also what did not change")
    ] = False,
) -> ValidationView:
    """What a "Check my latest code" button calls: start a new round of checking.

    Saving the same repo again keeps the commit that was reviewed, so this is how a newer commit is
    looked at. The new cycle keeps the files, confirmed points, facts, repo, what the partner said,
    and the answers that count. The logs are searched again and the newest commit is looked up, and
    nothing can be sent before that. An unsent cycle is closed.
    """
    return await _write(request, record.open_resubmit, validation_id, everything=everything)


@router.post("/{validation_id}/questions", response_model=ValidationView, status_code=201)
async def add_questions(
    validation_id: Id, body: CopiedQuestionsBody, request: Request
) -> ValidationView:
    """What Databricks asked after a send, as the partner copied it in. Opens a new check for it,
    or adds to the open one."""
    return await _write(
        request, record.add_questions, validation_id,
        [q.model_dump() for q in body.questions],
    )


@router.put("/{validation_id}/questions/{question_id}", response_model=ValidationView)
async def answer_question(
    validation_id: Id, question_id: Id, body: QuestionAnswerBody, request: Request
) -> ValidationView:
    return await _write(request, record.answer_question, validation_id, question_id, body.answer)


@router.delete("/{validation_id}/questions/{question_id}", response_model=ValidationView)
async def remove_question(
    validation_id: Id, question_id: Id, request: Request
) -> ValidationView:
    return await _write(request, record.remove_question, validation_id, question_id)


@router.put("/{validation_id}/told", response_model=ValidationView)
async def tell_databricks(
    validation_id: Id, body: ToldBody, request: Request
) -> ValidationView:
    """The partner's own word that they told Databricks of the package in their outbox. The app
    tells nobody, and cannot see if it is so."""
    return await _write(request, record.set_told, validation_id, body.check, body.told)


@router.post("/{validation_id}/alerts/{alert_id}/seen", response_model=ValidationView)
async def mark_alert_seen(
    validation_id: Id, alert_id: AlertId, request: Request
) -> ValidationView:
    return await _write(request, record.mark_alert_seen, validation_id, alert_id)


@router.put("/{validation_id}/expectations", response_model=ValidationView)
async def confirm_expectations(
    validation_id: Id, body: ExpectationsBody, request: Request
) -> ValidationView:
    """A small change keeps the answers that are settled (#514)."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await record.confirm_expectations(conn, validation_id, body.text, owner=_owner(request))
    return await _after_the_description(request, validation_id)


@router.put("/{validation_id}/track", response_model=ValidationView)
async def confirm_track(validation_id: Id, body: TrackBody, request: Request) -> ValidationView:
    """Changing it once evidence was read closes the cycle and opens one on the new checklist."""
    return await _write(request, record.confirm_track, validation_id, body.track)


@router.put("/{validation_id}/user-agent", response_model=ValidationView)
async def set_user_agent(
    validation_id: Id, body: UserAgentBody, request: Request
) -> ValidationView:
    """Takes the whole User-Agent and answers with the product found in it, for the owner to see."""
    try:
        product, _ = log_checks.parse_user_agent(body.product)
    except log_checks.PermanentFailure as exc:
        raise RecordError(exc.code) from None
    return await _write(request, record.set_user_agent, validation_id, product)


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
    request: Request,
) -> ValidationView:
    """The body is the file itself. It goes straight to the private volume, never to this app's
    disk, and is recorded once all of it is there."""
    owner, deploy, access = _owner(request), _deploy(request), _access(request)
    cap = MAX_BYTES[kind]
    # Only to answer sooner: what counts is the bytes that arrive
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared[:20]) > cap:
        raise RecordError(f"{kind}_too_large")
    if found := secret_in(name):  # the name is stored and sent too (#444)
        raise package.SecretFound(
            found, "The file's name", "Rename the file and upload it again."
        )
    volumes.check_access(**access)
    # The settings route looked at a saved volume. This is the only look at a deployment's own
    fixed = deploy["private_override"]
    if fixed and not await record.is_private(request.app.state.db_pool, fixed):
        await volumes.check_private(fixed, **access)
    async with request_db_connection(request) as conn:
        assert conn is not None
        # The last refusal that leaves both volumes free to change roles
        private, stored_id = await record.before_upload(
            conn, validation_id, name=name, owner=owner, **deploy
        )
    file_id = uuid.uuid4().hex
    path = volumes.private_path(private, stored_id, file_id)
    try:
        async with asyncio.timeout(UPLOAD_SECONDS):
            size, sha256 = await volumes.upload(
                request.stream(), private_volume=private, path=path, cap=cap, **access
            )
    except TimeoutError:
        raise RecordError("upload_timeout") from None
    except ClientDisconnect:
        raise RecordError("upload_cut_off") from None  # nobody is left to read this
    except GatewayError as exc:
        if exc.code == "too_large":
            raise RecordError(f"{kind}_too_large") from None
        raise
    try:
        async with request_db_connection(request) as conn:
            assert conn is not None
            await record.receive_file(
                conn, validation_id, file_id=file_id, kind=kind, name=name, media_type=None,
                size_bytes=size, sha256=sha256, volume_path=path, owner=owner, **deploy,
            )
    except (RecordError, psycopg.Error) as exc:
        # After a lost connection the row may be there, and it must not point at nothing
        if isinstance(exc, _UNDONE) or not isinstance(exc, psycopg.OperationalError):
            await volumes.remove(path, **access)
        raise
    # The file has its row now, so nothing below may remove it
    _wake_runner(request, "a file arrived")
    await _changed(request, validation_id)
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _view(conn, validation_id, request)


@router.delete("/{validation_id}/files/{file_id}", response_model=ValidationView)
async def remove_file(validation_id: Id, file_id: Id, request: Request) -> ValidationView:
    """Withdraw a file: it stays listed as removed, and stops counting."""
    return await _write(request, record.remove_file, validation_id, file_id)


# What the page itself may show. Everything else is a download.
_INLINE = frozenset({"video/mp4", "video/quicktime", "video/webm", "image/png", "image/jpeg"})
_RANGE_RE = re.compile(r"bytes=([0-9]*)-([0-9]*)")


def _span(asked: str | None, size: int) -> tuple[int, int] | None:
    """The first and last byte of a Range header; None for the whole file, which is also the
    answer to anything that is not one well-formed range. ``bad_range`` past the file's end."""
    match = _RANGE_RE.fullmatch((asked or "").strip())
    if match is None or match.group(0) == "bytes=-":
        return None
    # A number this long is past any file, and int() refuses a longer one
    first, last = (int(n[:20]) if n else None for n in match.groups())
    if first is None:
        assert last is not None
        first, last = max(size - last, 0) if last else size, None
    if last is not None and last < first:
        return None
    if first >= size:
        raise RecordError("bad_range")
    return first, size - 1 if last is None else min(last, size - 1)


@router.get(
    "/{validation_id}/files/{file_id}/content", response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": _BINARY}},
        206: {"description": "Partial Content",
              "content": {"application/octet-stream": _BINARY}},
        416: {"model": ValidationErrorView},
    },
)
async def get_file_content(
    validation_id: Id,
    file_id: Id,
    request: Request,
    range_header: Annotated[
        str | None, Header(alias="Range", description="One range, to seek in a video")
    ] = None,
) -> Response:
    """A checked file, from the private volume. A long range is answered with its first part."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        file = await record.get_file(conn, validation_id, file_id, owner=_owner(request))
    if file["state"] != "checked":
        raise RecordError("file_not_checked")
    path, size, media_type = file["volume_path"], file["size_bytes"], file["media_type"]
    shown = "inline" if media_type in _INLINE else "attachment"
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
        "Content-Disposition": f"{shown}; filename*=UTF-8''{quote(file['name'], safe='')}",
        "X-Content-Type-Options": "nosniff",
    }
    try:
        span = _span(range_header, size)
    except RecordError as exc:
        refused = _refusal(exc.code)
        refused.headers["Content-Range"] = f"bytes */{size}"
        return refused
    if span is not None:
        part = await volumes.read_range(path, *span, **_access(request))
        headers["Content-Range"] = f"bytes {span[0]}-{span[0] + len(part) - 1}/{size}"
        return Response(part, status_code=206, media_type=media_type, headers=headers)
    chunks = volumes.download(path, cap=size, **_access(request))
    first = await anext(chunks, b"")  # so that a refusal is still an answer

    async def body() -> AsyncIterator[bytes]:
        async with contextlib.aclosing(chunks):
            yield first
            async for chunk in chunks:
                yield chunk

    headers["Content-Length"] = str(size)
    return StreamingResponse(body(), media_type=media_type, headers=headers)


@router.post("/{validation_id}/points", response_model=ValidationView, status_code=201)
async def add_point(validation_id: Id, body: PointBody, request: Request) -> ValidationView:
    return await _write(request, record.add_point, validation_id, **body.model_dump())


@router.put("/{validation_id}/points", response_model=ValidationView)
async def answer_points(
    validation_id: Id, body: PointAnswersBody, request: Request
) -> ValidationView:
    """Confirm several points at once, or take that back. ``points_changed``: nothing was saved."""
    return await _write(request, record.answer_points, validation_id, **body.model_dump())


@router.put("/{validation_id}/points/{point_id}", response_model=ValidationView)
async def answer_point(
    validation_id: Id, point_id: Id, body: PointAnswerBody, request: Request
) -> ValidationView:
    return await _write(
        request, record.update_point, validation_id, point_id, **body.model_dump()
    )


@router.post("/{validation_id}/points/{point_id}/back", response_model=ValidationView)
async def put_back_point(validation_id: Id, point_id: Id, request: Request) -> ValidationView:
    """Take back a "left out": the partner's own words or point come back as theirs, the reader's
    words with no answer (#567). ``points_changed``: nothing was saved."""
    return await _write(request, record.put_back_point, validation_id, point_id)


@router.put("/{validation_id}/source", response_model=ValidationView)
async def set_source(validation_id: Id, body: SourceBody, request: Request) -> ValidationView:
    """Saving the same repo again changes nothing, and is refused as ``source_unchanged`` so that
    the owner hears it. To review newer code, open a new cycle."""

    async def change(*args: Any, **given: Any) -> None:
        if not await record.set_source(*args, **given):
            raise RecordError("source_unchanged")

    return await _write(request, change, validation_id, **body.model_dump())


@router.post("/{validation_id}/items/{item_id}/claim", response_model=ValidationView)
async def add_claim(
    validation_id: Id, item_id: Id, body: ClaimBody, request: Request
) -> ValidationView:
    """What the partner says about an item. It earns half the points, marked as their word."""
    return await _write(request, record.add_claim, validation_id, item_id, body.words)


@router.post("/{validation_id}/claims", response_model=ValidationView)
async def claim_all(validation_id: Id, body: ClaimsBody, request: Request) -> ValidationView:
    """The partner's yes to what the app did not see, in one press. ``draft_changed``: the list is
    another one now, and nothing was saved."""
    return await _write(request, record.claim_all, validation_id, **body.model_dump())


@router.post(
    "/{validation_id}/check", response_model=ValidationView, dependencies=[Depends(_owned)]
)
async def check(validation_id: Id, request: Request) -> ValidationView:
    """Check everything in the open cycle that is not settled yet. It runs in the background; work
    that paused after an error is tried now."""
    return await _write(request, record.request_check, validation_id)


async def _package_view(db: DbTarget, validation_id: str, request: Request) -> PackageView:
    owner = _owner(request)
    now = await record.get_validation(db, validation_id, owner=owner)
    row, state, ended = now.package, "draft", None
    if row is not None and row["state"] == "written":
        state = "written"
        manifest = await record.get_manifest(db, row["package_id"], owner=owner)
        sha256 = row["manifest_sha256"]
    else:
        if now.checklist is None or now.validation["expectations"] is None:
            raise package.CannotSend(now.stops)
        manifest, sha256 = package.build_manifest(now)
        approved = await package.approved_manifest(db, now)
        if approved is not None and await _package_approved(db, now, request):
            state = "approved"
            manifest, sha256 = package.as_approved(now, approved)
        elif approved is not None:
            # With what describes the app as it was, or an update would be named for nothing
            changed = package.changes(approved, package.as_approved(now, approved)[0])
            moved = package.outbox_changed(now, await _outbox(db, request))
            if changed or moved:
                ended = PackageApprovalEndedView(
                    app_version=approved["app_version"], outbox_changed=moved,
                    changes=[
                        PackageChangeView(**{"hides_secret": False, **change}) for change in changed
                    ],
                )
    settled = row if row is not None and state != "draft" else {}
    return PackageView(
        state=state,  # type: ignore[arg-type]
        manifest=_manifest_view(manifest),
        manifest_sha256=sha256,
        can_send=now.can_send and now.is_open,
        stops=_stops(now),
        approval_ended=ended,
        seen_secrets=None if state == "written" else [
            SeenSecretView(**seen) for seen in package.seen_secrets(now)
        ],
        pages=[PackagePageView(entry=name, html=page) for name, page in pages.items()]
        if (pages := package.pages_of(manifest)) is not None else None,
        summary=package.summary_of(manifest),  # type: ignore[arg-type]
        approved_at=_at(settled.get("approved_at")),
        # On an approved row it is when a write began that did not end well
        written_at=_at(settled.get("written_at")) if state == "written" else None,
        package_path=sent_path(now),
        package_sha256=sent_sha256(now),
    )


async def _after_package(
    validation_id: str, event: str, request: Request, **details: str
) -> PackageView:
    await _changed(request, validation_id)
    emit_security_audit(
        event, actor=_owner(request), details={"validation_id": validation_id, **details})
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _package_view(conn, validation_id, request)


@router.get("/{validation_id}/package", response_model=PackageView)
async def get_package(validation_id: Id, request: Request) -> PackageView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _package_view(conn, validation_id, request)


DOWNLOAD_SECONDS = 1800.0  # for the way to the browser: the largest needs about 1.4 Mbit/s
DOWNLOAD_NAME = "validation-package.zip"  # the screen's message names it (``HandOver.tsx``)
_downloads = 0


class _Download(StreamingResponse):
    """A checked copy, on its way to the browser. However that ends, the copy goes, and the place
    is free again."""

    def __init__(self, copy: BinaryIO) -> None:
        async def pieces() -> AsyncIterator[bytes]:
            while piece := await package._in_thread(copy.read, package.WRITE_CHUNK_BYTES):
                yield piece

        self._copy = copy
        size = os.fstat(copy.fileno()).st_size
        super().__init__(pieces(), media_type="application/zip", headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{DOWNLOAD_NAME}"',
            "Content-Length": str(size),
            "X-Content-Type-Options": "nosniff",
        })

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        global _downloads
        try:
            async with asyncio.timeout(DOWNLOAD_SECONDS):
                await super().__call__(scope, receive, send)
        except TimeoutError:
            # The server closes the connection, so the browser knows that it is not all of it
            logger.warning("A download took too long and was stopped")
        finally:
            _downloads -= 1
            self._copy.close()


async def _while_there(request: Request, work: Coroutine[Any, Any, _T]) -> _T | None:
    """What ``work`` gives, or None if the browser, or the proxy for it, went away first. Then
    ``work`` is stopped, so that a new try does not wait for it."""

    async def gone() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    working, leaving = asyncio.create_task(work), asyncio.create_task(gone())
    try:
        await asyncio.wait({working, leaving}, return_when=asyncio.FIRST_COMPLETED)
        return working.result() if working.done() else None
    finally:
        await stop_tasks((working, leaving))


@router.get(
    "/{validation_id}/package/content", response_class=Response,
    responses={200: {"content": {"application/zip": _BINARY}}},
)
async def download_package(
    validation_id: Id,
    request: Request,
    sha256: Annotated[
        str, Query(pattern=r"^[0-9a-f]{64}$", description="package_sha256 of the page. It only"
                   " refuses: what is read is the package of this validation's newest check")
    ],
) -> Response:
    """The package that was sent, for the partner to hand over. It is read as the owner, and all
    of it is compared with what was approved before the browser gets any of it."""
    global _downloads
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        now = await record.get_validation(conn, validation_id, owner=owner)
    path, sent = sent_path(now), sent_sha256(now)
    if path is None or sent is None or now.package is None:
        raise RecordError("nothing_to_download")
    if sha256 != sent:
        raise RecordError("not_the_last_sent")
    if _downloads >= MAX_DOWNLOADS:
        raise RecordError("download_busy")
    _downloads += 1
    details = {"validation_id": validation_id, "package_id": now.package["package_id"]}
    try:
        copy = await _while_there(request, package.read_sent(path, sent, **_access(request)))
        if copy is None:
            _downloads -= 1
            return Response(status_code=503)  # nobody is left to read this
    except BaseException as exc:
        _downloads -= 1
        if isinstance(exc, RecordError):
            emit_security_audit(
                "validation_package_download_refused", actor=owner,
                details={**details, "reason": exc.code},
            )
        raise
    emit_security_audit("validation_package_download", actor=owner, details=details)
    return _Download(copy)


@router.put(
    "/{validation_id}/package/seen-secret", response_model=PackageView,
    dependencies=[Depends(_owned)],
)
async def answer_seen_secret(
    validation_id: Id, body: SeenSecretBody, request: Request
) -> PackageView:
    """The partner looked at what reads like a token in a file, and says it is not a real one. The
    package says that they did. For this file and this place only."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await package.answer_seen(
            conn, validation_id, **body.model_dump(), owner=_owner(request), **_deploy(request)
        )
    return await _after_package(
        validation_id, "validation_seen_secret_answered", request, file_id=body.file_id,
        answer="not_real" if body.not_real else "taken_back",
    )


@router.post(
    "/{validation_id}/package/approve", response_model=PackageView, dependencies=[Depends(_owned)]
)
async def approve_package(
    validation_id: Id, body: ApprovePackageBody, request: Request
) -> PackageView:
    """Approve the manifest that was shown; refused if it is no longer the same."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await package.approve(
            conn, validation_id, body.manifest_sha256, owner=_owner(request), **_deploy(request)
        )
    return await _after_package(validation_id, "validation_package_approved", request)


@router.post(
    "/{validation_id}/package/send", response_model=PackageView, dependencies=[Depends(_owned)]
)
async def send_package(
    validation_id: Id, request: Request, body: SendPackageBody | None = None
) -> PackageView:
    """Write the approved package to the outbox, if it is the one the caller names."""
    if body is None or body.manifest_sha256 is None:
        raise RecordError("package_not_named")
    pool, deploy, access = request.app.state.db_pool, _deploy(request), _access(request)
    await _changed(request, validation_id)  # what an earlier try left, before the new one goes out
    # The writer is bound to the outbox in use now; ``send`` holds and checks its own reading of it
    outbox = await _outbox(pool, request)
    if outbox is None:
        raise RecordError("volumes_not_set")
    # Before the first write there: the deployment may have set it, or files came since it was saved
    if not await record.is_outbox(pool, outbox):
        await volumes.check_outbox(outbox, **access)
    await package.send(
        pool, validation_id, body.manifest_sha256, owner=_owner(request), **deploy,
        read_private=partial(volumes.download, **access),
        write_outbox=partial(package.write_outbox, outbox=outbox, **access),
    )
    _wake_runner(request, "a package was sent")  # it set the dates of the next check
    return await _after_package(validation_id, "validation_package_sent", request)
