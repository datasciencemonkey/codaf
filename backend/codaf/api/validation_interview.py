"""The routes of the interview (#568), in both editions. They work with no talk and no model.

* ``GET /api/validations/{id}/interview`` is the card: what the partner would confirm.
* ``POST .../interview`` starts the talk, or starts it again. What is stored stays.
* ``PUT .../interview`` saves what the partner changed on the card. It counts for nothing yet.
* ``POST .../interview/confirm`` is their press: all of the card is stored, or nothing.

A save and a press name the card that was on the screen, by its ``digest``. The rules are in
``validation/interview_store.py``; refusals and the owner are as in ``api/validations.py``. Each
change of the draft tells the open pages. Only a press wakes the runner.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from codaf.api import _validation_signals as signals
from codaf.api.validations import (
    Id,
    _after_the_description,
    _at,
    _Body,
    _owner,
    _refusal,
    _Route,
    _view,
    _wake_runner,
)
from codaf.api.views import (
    InterviewLineView,
    InterviewView,
    Track,
    ValidationErrorView,
    ValidationView,
)
from codaf.db.pool import request_db_connection
from codaf.validation import interview_store
from codaf.validation.file_checks import TAKEN_OUT
from codaf.validation.interview import Line
from codaf.validation.interview_store import Card, Interview
from codaf.validation.record import RecordError

router = APIRouter(
    prefix="/api/validations/{validation_id}/interview", tags=["validations"], route_class=_Route,
    responses={code: {"model": ValidationErrorView} for code in (404, 409, 422, 500, 503)},
)
Digest = Annotated[str, Field(max_length=64, description="Of the card that was on the screen")]
# The body's field, the record's name for it, and its longest text
_TEXTS = (
    ("partner_name", "partner_name", 80), ("product_name", "product_name", 120),
    ("description", "expectations", 8000),
)


class InterviewCardBody(_Body):
    """What the partner changed on the card. A field that is left out or null stays as it is."""

    digest: Digest
    partner_name: str | None = Field(default=None, description="At most 80 characters")
    product_name: str | None = Field(default=None, description="At most 120 characters")
    description: str | None = Field(default=None, description="At most 8000 characters")
    track: Track | None = None
    user_agent: str | None = Field(
        default=None,
        description="The User-Agent as it is sent, such as Acme_Sync/1.2. An empty one also stays"
        " as it is",
    )
    choices: dict[str, Literal["yes", "no", "unclear"]] = Field(
        default_factory=dict,
        description="By fact id. Without a talk send one for every line: what has none can stay"
        " open",
    )


class InterviewConfirmBody(_Body):
    digest: Digest
    new_check: bool = Field(
        default=False,
        description="After a send: open a new check with this card. What was sent stays as it is",
    )


def _line(line: Line) -> InterviewLineView:
    return InterviewLineView(
        fact_ids=list(line.fact_ids),
        **{k: getattr(line, k) for k in (
            "words", "group", "source", "quote", "file_id", "at_s")},
    )


def _interview_view(now: Interview) -> InterviewView:
    draft, card = now.talk.draft, now.summary
    return InterviewView(
        **{k: getattr(draft, k) for k in (
            "partner_name", "product_name", "description", "track", "user_agent")},
        does=[_line(line) for line in card.does],
        does_not=[_line(line) for line in card.does_not],
        not_clear=[_line(line) for line in card.not_clear],
        # The fields are named here as everywhere in this API
        missing=["track" if name == "type" else name for name in card.missing],  # type: ignore[misc]
        state=now.state, digest=now.digest, changes=list(now.changes),
        confirmed_at=_at(now.confirmed_at),
    )


def _card(body: InterviewCardBody) -> Card:
    """A text that was emptied is refused: kept without a word, it would look as if it was saved.
    One that is too long is refused before all of it is searched for tokens."""
    for name, what, limit in _TEXTS:
        text = getattr(body, name)
        if text is not None and not text.strip():
            raise RecordError(f"{what}_empty")
        if text is not None and len(text.strip()) > limit:
            raise RecordError(f"{what}_too_long")
    return Card(**body.model_dump(exclude={"digest"}))


def _token_in_a_name(card: Interview) -> str:
    """The words of the code are about a package, and there is none here. The card has the name
    already masked."""
    draft = card.talk.draft
    names = [what for what, name in (
        ("the partner name", draft.partner_name), ("the product name", draft.product_name),
    ) if TAKEN_OUT in (name or "")]
    where = " and ".join(names) or "a name"
    return (f"{where[0].upper()}{where[1:]} {'have' if len(names) > 1 else 'has'} what looks like a"
            " password or a token, so nothing was saved. Take it out, then accept again.")


@router.get("", response_model=InterviewView)
async def get_interview(validation_id: Id, request: Request) -> InterviewView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return _interview_view(
            await interview_store.read(conn, validation_id, owner=_owner(request)))


@router.post("", response_model=InterviewView)
async def start_interview(validation_id: Id, request: Request) -> InterviewView:
    """An empty talk, also when there was one. What was confirmed stays, and is on the card."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        started = await interview_store.start(conn, validation_id, owner=_owner(request))
    signals.changed(validation_id)
    return _interview_view(started)


@router.put("", response_model=InterviewView)
async def save_card(
    validation_id: Id, body: InterviewCardBody, request: Request
) -> InterviewView:
    """Answers with the card as it is now, for the partner to look at and accept.
    ``card_changed``: it was another one, and nothing was saved."""
    card = _card(body)
    async with request_db_connection(request) as conn:
        assert conn is not None
        saved = await interview_store.edit(
            conn, validation_id, body.digest, card, owner=_owner(request))
    signals.changed(validation_id)
    return _interview_view(saved)


@router.post("/confirm", response_model=ValidationView)
async def confirm_card(
    validation_id: Id, body: InterviewConfirmBody, request: Request
) -> ValidationView | JSONResponse:
    """The same press again, as after a reply that was lost, succeeds and changes nothing."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        try:
            stored = await interview_store.confirm(
                conn, validation_id, body.digest, new_check=body.new_check, owner=_owner(request))
        except RecordError as exc:
            if exc.code != "secret_found":
                raise
            card = await interview_store.read(conn, validation_id, owner=_owner(request))
            return _refusal(exc.code, words=_token_in_a_name(card))
        if not stored:
            # The wake of the first press can be lost with its reply, and then the work would wait
            _wake_runner(request, "the owner pressed again")
            return await _view(conn, validation_id, request)
    return await _after_the_description(request, validation_id)
