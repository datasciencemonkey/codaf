"""The validation API (#374): the stage and next step, the routes, their errors, the live signal."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from codaf.api.validations import stage_and_next_step
from codaf.validation import record
from codaf.validation.checklist import load_ref

NOW = datetime(2026, 12, 27, tzinfo=UTC)
REF = "connected_isv@1"
COMMIT = "c" * 40


# --- The stage and the next step (pure) -------------------------------------------------------


def _snapshot(
    *,
    said: bool = True,
    track: bool = True,
    files: dict[str, str] | None = None,
    points: tuple[str, ...] = (),
    work: tuple[tuple[str, str], ...] = (),
    answers: dict[str, str] | None = None,
    sent: bool = False,
) -> record.Snapshot:
    """A snapshot as the record builds it. ``answers``: item id to what its first source says."""
    items = {i.id: i for i in load_ref(REF)[0].items}
    observations = []
    for n, (item_id, answer) in enumerate((answers or {}).items()):
        proof = items[item_id].proof
        source = next((s for s in ("demo", "diagram", "document") if s in proof[0]), "repo")
        subject = {"demo": "demo", "diagram": "diagram", "document": "other"}.get(source, COMMIT)
        observations.append({
            "observation_id": n, "item_id": item_id, "source": source, "subject": subject,
            "observation": answer, "evidence": {},
        })
    if files is None:
        files = {"demo": "checked", "diagram": "checked", "other": "checked"}
    return record._snapshot(
        {
            "validation_id": "v", "user_agent_product": None,
            "track_confirmed_at": NOW if track else None,
            "expectations_confirmed_at": NOW if said else None,
        },
        {
            "cycle_id": "c", "checklist": REF if track else None,
            "checklist_sha256": load_ref(REF)[1] if track else None, "commit_sha": COMMIT,
            "sent_at": NOW if sent else None, "closed_at": None,
        },
        [],
        [{"file_id": kind, "kind": kind, "state": state} for kind, state in files.items()],
        [{"state": state} for state in points],
        observations,
        [{"kind": kind, "state": state} for kind, state in work],
        [],
    )


ALL = {i.id: "supports" for i in load_ref(REF)[0].items if i.proof}
MUST = {i.id: "supports" for i in load_ref(REF)[0].items if i.must_pass}
STAGES: list[tuple[str, dict[str, Any], tuple[str, str, str | None]]] = [
    ("new", {"said": False, "track": False, "files": {}},
     ("describe", "describe_expectations", None)),
    ("described", {"track": False, "files": {}}, ("show", "upload_demo", None)),
    ("rejected demo", {"files": {"demo": "rejected"}}, ("show", "upload_demo", None)),
    ("only a demo", {"files": {"demo": "received"}}, ("show", "upload_diagram", None)),
    ("not checked yet", {"files": {"demo": "checked", "diagram": "received"}},
     ("show", "wait_for_files", None)),
    ("demo being read", {"track": False, "work": (("read_demo", "running"),)},
     ("show", "wait_for_demo", None)),
    ("points to confirm", {"track": False, "points": ("confirmed", "proposed")},
     ("show", "confirm_points", None)),
    ("no track", {"track": False, "points": ("confirmed",)}, ("show", "confirm_track", None)),
    ("nothing proven", {}, ("prove", "prove_item", "connected.demo")),
    ("being checked", {"work": (("match_evidence", "ready"),)},
     ("prove", "wait_for_checks", None)),
    # Waiting on the clock can take hours, so it does not hold the owner up
    ("logs come later", {"work": (("log_check", "waiting"),)},
     ("prove", "prove_item", "connected.demo")),
    ("a failure comes first", {"answers": {**ALL, "connected.docs": "contradicts"},
                               "work": (("match_evidence", "ready"),)},
     ("prove", "fix_item", "connected.docs")),
    ("enough", {"answers": MUST}, ("review", "review_package", None)),
    ("enough, still checking", {"answers": MUST, "work": (("log_check", "running"),)},
     ("review", "wait_for_checks", None)),
    ("sent", {"answers": MUST, "sent": True}, ("send", "wait_for_databricks", None)),
]


@pytest.mark.parametrize(("given", "expected"), [s[1:] for s in STAGES], ids=[s[0] for s in STAGES])
def test_the_stage_and_the_one_next_step(
    given: dict[str, Any], expected: tuple[str, str, str | None]
) -> None:
    stage, step = stage_and_next_step(_snapshot(**given))
    assert (stage, step.code, step.item_id) == expected


def test_an_approved_package_is_ready_to_send() -> None:
    stage, step = stage_and_next_step(_snapshot(answers=MUST), package_approved=True)
    assert (stage, step.code, step.who) == ("send", "send_package", "you")
    # Something changed after the approval: back to what stops it, never on to Send
    stage, _ = stage_and_next_step(_snapshot(), package_approved=True)
    assert stage == "prove"
