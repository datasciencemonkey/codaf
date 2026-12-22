"""scripts/check_contract_compat.py (#204): which ``shared/*.json`` changes are additive.

The fixtures are tiny hand-written OpenAPI documents: ``additive.json`` and ``breaking.json``
are each ``base.json`` plus one change of every kind. Prose (``title``, ``description``,
``tags``, ``info``) also moves in ``additive.json`` and must not be reported.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.check_contract_compat import compare

FIXTURES = Path(__file__).parent / "fixtures" / "contract-compat"
RUN = "components.schemas.Run.properties"
STREAM = (
    "paths./api/runs/{run_id}/stream.get.responses.200.content.text/event-stream.itemSchema"
    ".properties.data.contentSchema"
)


def _changes(name: str) -> list[tuple[bool, str]]:
    def load(fixture: str) -> object:
        return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))

    return sorted((c.breaking, str(c)) for c in compare(load("base"), load(name)))


def test_additive_changes_are_not_breaking() -> None:
    assert _changes("additive") == sorted(
        (False, change)
        for change in (
            "paths./api/agent: added",
            "paths./api/runs.post: added",
            "paths./api/runs.get.parameters.cursor (query): added (optional)",
            "components.schemas.Agent: added",
            f'{RUN}.state.enum: added "failed"',
            f'{RUN}.track.anyOf.0.enum: added "c"',
            f"{RUN}.sandbox_url: added (nullable)",
            f"{RUN}.queue_position: added (optional)",
            "components.schemas.TurnRequest.properties.mode: added (optional)",
            # A live stream's union of named schemas gains a frame at its end (#312)
            f"{STREAM}.anyOf: added member #/components/schemas/RunEnd",
        )
    )


def test_every_breaking_change_is_reported() -> None:
    assert _changes("breaking") == sorted(
        (True, change)
        for change in (
            "paths./api/health: removed",
            "paths./api/runs/{run_id}.delete: removed",
            "paths./api/runs.get.parameters.limit (query): removed",
            "paths./api/runs.get.parameters.team (query): added as required",
            f'{RUN}.run_id.type: "string" -> "integer"',
            f"{RUN}.title: removed",
            f"{RUN}.note: now required",
            f"{RUN}.seq: no longer required",
            f'{RUN}.state.enum: removed "done"',
            f"{RUN}.owner: added as required and non-null",
            f"{RUN}.ghost: now required",
            "paths./api/runs/{run_id}.parameters.X-Team (header): added as required",
            # A request body is sent by clients: a new required field breaks them, null or not
            "components.schemas.TurnRequest.properties.surface: added as required",
            # Anything not known to be additive is breaking: here, a new constraint
            f"{RUN}.repo.maxLength: added",
            # A union outside a live stream; a frame not at the end; a member not a named schema
            f"{RUN}.frame.oneOf: changed",
            f"{STREAM}.anyOf: changed",
            f"{STREAM.replace('runs/{run_id}', 'turns/{turn_id}')}.anyOf: changed",
        )
    )


def test_a_frame_appended_to_the_events_root_is_additive() -> None:
    frame = {"$ref": "#/$defs/RunEventFrame"}, {"$ref": "#/$defs/ChatClosedFrame"}
    changes = compare({"oneOf": [frame[0]]}, {"oneOf": list(frame)})
    assert [(c.breaking, str(c)) for c in changes] == [
        (False, "oneOf: added member #/$defs/ChatClosedFrame")
    ]
