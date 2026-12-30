"""The route of the partner's demo script (#568), in both editions.

``GET /api/validations/{id}/recording-plan`` reads and stores nothing. The rules are in
``validation/stored_plan.py``; refusals and the owner are as in ``api/validations.py``.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Request

from codaf.api.validations import Id, _owner, _Route
from codaf.api.views import RecordingPlanView, RecordingScriptView, ValidationErrorView
from codaf.db.pool import request_db_connection
from codaf.validation import stored_plan
from codaf.validation.recording_plan import Plan

router = APIRouter(
    prefix="/api/validations/{validation_id}/recording-plan", tags=["validations"],
    route_class=_Route,
    responses={code: {"model": ValidationErrorView} for code in (404, 500, 503)},
)


def _script_view(plan: Plan) -> RecordingScriptView:
    return RecordingScriptView.model_validate(
        {**asdict(plan), "made_on": plan.made_on.isoformat(), "seconds": plan.seconds})


@router.get("", response_model=RecordingPlanView)
async def get_recording_plan(validation_id: Id, request: Request) -> RecordingPlanView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        script = await stored_plan.read(conn, validation_id, owner=_owner(request))
    return RecordingPlanView(
        plan=_script_view(script.plan) if script.plan else None,
        full_checklist=script.full_checklist, changed=script.changed,
    )
