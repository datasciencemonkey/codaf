"""The validation API (#374): the stage and next step, the routes, their errors, the live signal."""

from __future__ import annotations

import ast
import asyncio
import contextlib
import dataclasses
import inspect
import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest

from codaf.api import _validation_signals as signals
from codaf.api import validations
from codaf.api.validations import _progress, stage_and_next_step
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.validation import compared, next_step, package, record
from codaf.validation.checklist import load_ref
from codaf.validation.next_step import _STEPS

NOW = datetime(2026, 12, 27, tzinfo=UTC)
REF = "connected_isv@1"
COMMIT = "c" * 40


# --- The stage and the next step (pure) -------------------------------------------------------

OWNER_WAITS = {"waiting_for": "owner", "error_code": "http_401"}
TIME_WAITS = {"waiting_for": "time", "error_code": "http_503"}


def _snapshot(
    *,
    said: bool = True,
    track: bool = True,
    files: dict[str, str] | None = None,
    points: tuple[str, ...] = (),
    work: tuple[tuple[Any, ...], ...] = (),
    answers: dict[str, str] | None = None,
    sent: bool = False,
    not_yet: tuple[str, ...] | None = None,
    facts: dict[str, bool] | None = None,
) -> record.Snapshot:
    """A snapshot as the record builds it. ``answers``: item id to what its first source says.
    ``not_yet``: the sources that were not compared; all others were, and found nothing more.
    ``work``, oldest first: kind, state and, where it matters, what the row reads."""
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
    now = record._snapshot(
        {
            "validation_id": "v", "partner_name": "Acme", "product_name": "Sync",
            "created_at": NOW, "track": "connected_isv" if track else None,
            "user_agent_product": "Acme",
            "track_confirmed_at": NOW if track else None,
            "expectations_confirmed_at": NOW if said else None,
        },
        {
            "cycle_id": "c", "number": 1, "checklist": REF if track else None,
            "checklist_sha256": load_ref(REF)[1] if track else None, "commit_sha": COMMIT,
            "repo": "acme/sync", "source_file_id": None,
            "sent_at": NOW if sent else None, "closed_at": None, "last_sent": 1 if sent else None,
            "told_at": None,
        },
        [{"fact_id": fact, "value": value} for fact, value in (facts or {}).items()],
        [{"file_id": kind, "kind": kind, "state": state, "name": f"{kind}.bin",
          "reject_code": "broken_file" if state == "rejected" else None}
         for kind, state in files.items()],
        [{"state": state} for state in points],
        observations,
        [{"work_id": f"{kind} {state} {given}", "kind": kind, "state": state,
          "input": given[0] if given else {},
          "waiting_for": None, "error_code": None, **(given[1] if len(given) > 1 else {})}
         for kind, state, *given in work],
        [],
    )
    if not_yet is None:
        return now
    more = [
        {"observation_id": 1000 + n, "item_id": m["item_id"], "source": m["source"],
         "subject": m["file_id"] or COMMIT, "observation": "not_found", "evidence": {}}
        for n, m in enumerate(compared.not_compared(now)) if m["source"] not in not_yet
    ]
    return dataclasses.replace(now, observations=[*now.observations, *more])


ALL = {i.id: "supports" for i in load_ref(REF)[0].items if i.proof}
DEMO, DIAGRAM = {"file_id": "demo"}, {"file_id": "diagram"}
MATCH = {**DEMO, "checklist": REF, "item_ids": ["connected.demo"]}
LOGS = {"user_agent": "Acme", "checklist": REF, "item_ids": ["connected.telemetry.sql"]}
REVIEW = {"repo": "acme/sync", "file_id": None, "commit_sha": COMMIT, "checklist": REF,
          "item_ids": ["connected.telemetry.sql"]}
UNCHECKED = {"demo": "checked", "diagram": "received"}
MUST = {i.id: "supports" for i in load_ref(REF)[0].items if i.must_pass}
READ_FAILED = ("read_diagram", "failed", {"file_id": "other", "checklist": REF, "item_ids": [*ALL]})
REVIEWED = ("review", "review_package")
WAITS = ("review", "wait_for_checks")
#: By name: what is given, and the stage and step it leads to
STAGES: dict[str, tuple[dict[str, Any], tuple[str, str]]] = {
    "new": ({"said": False, "track": False, "files": {}}, ("describe", "describe_expectations")),
    "described": ({"track": False, "files": {}}, ("show", "upload_demo")),
    "rejected demo": ({"files": {"demo": "rejected"}}, ("show", "upload_demo")),
    "only a demo": ({"files": {"demo": "received"}}, ("show", "upload_diagram")),
    "being checked first": ({"files": UNCHECKED, "work": (("check_file", "ready", DIAGRAM),)},
                            ("show", "wait_for_files")),
    "file check waits": ({"files": UNCHECKED, "work": (("check_file", "waiting", DIAGRAM),)},
                         ("show", "wait_for_files")),
    "file check failed": ({"files": UNCHECKED, "work": (("check_file", "failed", DIAGRAM),)},
                          ("show", "check_again")),
    "nothing checks the file": ({"files": UNCHECKED}, ("show", "check_again")),
    "file check failed, another file's runs": (
        {"files": UNCHECKED, "work": (("check_file", "failed", DIAGRAM),
                                      ("check_file", "running", {"file_id": "x"}))},
        ("show", "check_again")),
    "file check failed, then retried": (
        {"files": UNCHECKED,
         "work": (("check_file", "failed", DIAGRAM), ("check_file", "ready", DIAGRAM))},
        ("show", "wait_for_files")),
    "demo being read": ({"track": False, "work": (("read_demo", "running"),)},
                        ("show", "wait_for_demo")),
    "demo not read, then retried": (
        {"track": False, "work": (("read_demo", "failed", DEMO), ("read_demo", "ready", DEMO))},
        ("show", "wait_for_demo")),
    # The rest does not need its moments
    "demo not read": ({"track": False, "work": (("read_demo", "failed", DEMO),)},
                      ("show", "confirm_track")),
    "moments without an answer": ({"track": False, "points": ("confirmed", "proposed")},
                                  ("show", "confirm_track")),
    "the same with a type": ({"points": ("proposed",)}, REVIEWED),
    "no track": ({"track": False, "points": ("confirmed",)}, ("show", "confirm_track")),
    "being compared": ({"work": (("match_evidence", "ready", MATCH),)}, WAITS),
    "code being read": ({"work": (("repo_review", "running", REVIEW),)}, WAITS),
    "logs being searched": ({"work": (("log_check", "running", LOGS),)}, WAITS),
    # From here on nothing more is needed, whatever failed, waits, speaks against it or is missing
    "nothing shown": ({}, REVIEWED),
    "one failed file beside a good one": (
        {"files": {"demo": "checked", "diagram": "checked", "other": "received"},
         "work": (("check_file", "failed", {"file_id": "other"}),)}, REVIEWED),
    "reader failed": ({"work": (("match_evidence", "failed", MATCH),)}, REVIEWED),
    "log search failed": ({"work": (("log_check", "failed", LOGS),)}, REVIEWED),
    "code review failed": ({"work": (("repo_review", "failed", REVIEW),)}, REVIEWED),
    "logs come later": ({"work": (("log_check", "waiting", LOGS),)}, REVIEWED),
    "comparison paused": ({"work": (("match_evidence", "waiting", MATCH, TIME_WAITS),)}, REVIEWED),
    "a must-have speaks against it": ({"answers": {**ALL, "connected.demo": "contradicts"}},
                                      REVIEWED),
    "all shown": ({"answers": ALL, "not_yet": ()}, REVIEWED),
    "sent": ({"answers": MUST, "sent": True}, ("send", "wait_for_databricks")),
}


@pytest.mark.parametrize("name", STAGES)
def test_the_stage_and_the_one_next_step(name: str) -> None:
    given, expected = STAGES[name]
    stage, step = stage_and_next_step(_snapshot(**given))
    assert (stage, step.code) == expected
    assert (step.item_id, step.fact_id, step.question_id) == (None, None, None)


@pytest.mark.parametrize("kind", ["demo", "diagram"])
def test_a_refused_file_is_named_until_a_good_one_is_there(kind: str) -> None:
    """#511: its name only as a field, because the agent reads the words of the step."""
    now = _snapshot(files={"demo": "checked", "diagram": "checked"})
    good = [f for f in now.files if f["kind"] != kind]
    old, new = (
        {"file_id": n, "kind": kind, "state": "rejected", "name": f"{n}.bin", "reject_code": n}
        for n in ("old", "new"))

    def step_with(*files: dict[str, Any]) -> tuple[Any, str]:
        step = stage_and_next_step(dataclasses.replace(now, files=[*good, *files]))[1]
        return step.refused_file, f"{step.code}: {step.text}"

    refused, said = step_with(old, new)
    assert refused.model_dump() == {
        "file_id": "new", "name": "new.bin", "reject_code": "new", "demo_limit_s": 900}
    assert said.startswith(f"upload_{kind}: Your ") and "could not be used. Upload another" in said
    assert "new.bin" not in said
    # Not once it is removed, nor for a file of the other kind, nor beside a good one
    for files in ((), ({**new, "state": "removed"},), ({**new, "kind": "other"},)):
        assert step_with(*files) == (None, f"upload_{kind}: {_STEPS[f'upload_{kind}'][1]}")
    for state in ("received", "checked"):
        refused, said = step_with({**new, "file_id": "ok", "state": state}, new)
        assert refused is None and not said.startswith("upload")


def test_after_a_send_the_words_stay_true_whatever_the_partner_did_since() -> None:
    """Nothing tells the app if Databricks was told (#438, #511). By the partner's own word nobody
    here acts next, and it is still not said that Databricks has it, before a receipt (#381)."""
    now = _snapshot(answers=MUST, sent=True)
    step = stage_and_next_step(now)[1]
    assert (step.who, step.text) == (
        "you", "Your package was put in your outbox. Tell your Databricks partner contact that it"
        " is ready, if you have not yet.")
    now.cycle["told_at"] = NOW
    step = stage_and_next_step(now)[1]
    assert (step.code, step.who) == ("wait_for_databricks", "databricks")
    assert step.text.startswith("You said that you told Databricks about your package.")


@pytest.mark.parametrize(("state", "shown"), [("written", True), ("approved", False)])
def test_the_view_has_the_path_of_a_sent_package_only(state: str, shown: bool) -> None:
    """From the row, so a package sent before #438 has it, also under its older name."""
    path = f"{OUTBOX}/c.zip"  # a send that failed leaves its path on the approved row
    now = dataclasses.replace(
        _snapshot(answers=MUST, sent=shown),
        package={"state": state, "outbox_path": path, "zip_sha256": "f" * 64},
    )
    now.validation.update(
        proposed_track=None, proposed_track_reason=None, expectations="x",
        track_confirmed_at=NOW,
    )
    now.cycle.update(origin="first", started_at=NOW)
    now = dataclasses.replace(now, files=[], work=[], observations=[])
    view = validations.validation_view(now)
    assert (view.package_path, view.package_sha256) == ((path, "f" * 64) if shown else (None, None))


def _paused(seconds: int, *, since: int = 0) -> dict[str, Any]:
    start = NOW + timedelta(seconds=since)
    return {**TIME_WAITS, "updated_at": start, "due_at": start + timedelta(seconds=seconds)}


@pytest.mark.parametrize(
    ("given", "code", "who", "words"),
    [
        ({"files": UNCHECKED, "work": (("check_file", "waiting", DIAGRAM, OWNER_WAITS),)},
         "wait_for_files", "you", "Reload the page"),
        ({"files": UNCHECKED, "work": (("check_file", "waiting", DIAGRAM, TIME_WAITS),)},
         "wait_for_files", "app", "tries it again by itself"),
        ({"files": UNCHECKED, "work": (("check_file", "running", DIAGRAM),)},
         "wait_for_files", "app", "being checked"),
        # Two are paused: the one that goes on first counts, although its pause is the longer one
        ({"files": {"demo": "received", "diagram": "received"},
          "work": (("check_file", "waiting", DEMO, _paused(60)),
                   ("check_file", "waiting", DIAGRAM, _paused(300, since=-280)))},
         "wait_for_files", "app", "within 5 minutes"),
        ({"work": (("match_evidence", "running", MATCH),)},
         "wait_for_checks", "app", "0 of 1 item done."),
        ({"files": UNCHECKED,
          "work": (("check_file", "failed", DIAGRAM, {"error_code": "needs_grant"}),)},
         "check_again", "you", "Ask an admin"),
        ({"track": False, "work": (("read_demo", "waiting", DEMO, OWNER_WAITS),)},
         "wait_for_demo", "you", "Reload the page"),
        ({"track": False, "points": ("confirmed",), "work": (("propose_track", "running"),)},
         "confirm_track", "you", "A suggestion will be here"),
        ({"work": (("match_evidence", "waiting", MATCH, OWNER_WAITS),)},
         "wait_for_checks", "you", "Reload the page"),
        # A pause holds nobody, and the review says how long it is
        ({"work": (("match_evidence", "waiting", MATCH, _paused(300)),)},
         "review_package", "you", "tries again by itself within 5 minutes"),
        ({"work": (("read_demo", "waiting", DEMO, _paused(900)),)},
         "review_package", "you", "tries again by itself within 15 minutes"),
        ({"work": (("match_evidence", "failed", MATCH, {"error_code": "needs_grant"}),)},
         "review_package", "you", "You can check again, or go on"),
    ],
)
def test_a_wait_or_a_failure_says_why(
    given: dict[str, Any], code: str, who: str, words: str
) -> None:
    _, step = stage_and_next_step(_snapshot(**given))
    assert (step.code, step.who) == (code, who) and words in step.text


@pytest.mark.parametrize(
    ("product", "partner", "points", "asks"),
    [
        ("DataHop", "Acme", [("Loads a table", "Globex Loader")], True),
        ("DataHop", "Acme", [("Loads a table", "DATAHOP 2.1")], False),
        ("Data Hop", "Acme", [("Loads a table", "DataHop")], False),
        ("DataHop Cloud", "Acme", [("It signs in", "acme-hop.example")], False),
        ("Acme Sync", "Acme", [("Loads a table", "Globex Sync for Databricks")], True),
        ("Sync", "Acme", [("The user opens Sync", "")], False),  # a name of common words only
        ("数据桥", "Acme", [("Opens 数据桥", "")], False),
        ("DataHop", "Acme", [("Loads", "Globex"), ("Reads", "DataHop")], False),  # one is enough
        ("DataHop", "Acme", [("", "")], False),  # nothing was read, so nothing can be said
    ],
)
def test_a_demo_that_never_names_the_product_is_asked_about_and_never_failed(
    product: str, partner: str, points: list[tuple[str, str]], asks: bool
) -> None:
    now = _snapshot(track=False)
    read = [{"state": "proposed", "source": "demo", "file_id": "demo", "title": title,
             "detail": None, "evidence_text": seen} for title, seen in points]
    names = {"product_name": product, "partner_name": partner}

    def step(*more: dict[str, Any], **changed: Any) -> Any:
        return stage_and_next_step(dataclasses.replace(
            now, validation={**now.validation, **names},
            points=[*({**p, **changed} for p in read), *more]))[1]

    assert ("If a recording shows another product, remove it" in step().text) is asks
    assert step().code == "confirm_track" and product not in step().text
    # To confirm them is the answer: a product with two names goes on as any other
    assert step(state="confirmed").code == "confirm_track"
    # What was read in a clip that was removed says nothing about the one that is there
    left = {**read[0], "file_id": "gone", "title": product}
    assert ("another product" in step(left).text) is asks
    # Any answer ends it: neither for the next moment, nor for a clip that comes later
    for state in ("confirmed", "dismissed"):
        assert "another product" not in step({**read[0], "state": state}).text
    assert ("another product" in step({**left, "state": "confirmed", "title": ""}).text) is asks


def test_what_failed_twice_is_not_offered_again_and_logs_and_code_are_never_asked_for() -> None:
    """The check may never work, and nobody has to start a warehouse or show code (#480, #567)."""
    def said(*work: tuple[Any, ...], not_yet: tuple[str, ...]) -> str:
        _, step = stage_and_next_step(_snapshot(answers=MUST, not_yet=not_yet, work=work))
        assert step.code == "review_package"
        return step.text

    plain = said(not_yet=())
    assert plain == "Read exactly what will be sent, then approve it."
    assert "You can check again" in said(READ_FAILED, not_yet=("document",))
    assert said(READ_FAILED, READ_FAILED, not_yet=("document",)) == plain
    logs = {**LOGS, "item_ids": [*ALL]}
    for state, wait in (("waiting", _paused(900)), ("ready", {}), ("failed", {})):
        row = ("log_check", state, logs, {**wait, "error_code": "no_running_warehouse"})
        assert said(row, not_yet=("log",)) == plain, state


def test_logs_that_look_again_by_themselves_are_nothing_that_check_would_do() -> None:
    logs = (("log_check", "waiting", {**LOGS, "target": f"{REF}|Acme", "item_ids": [*ALL]}),)
    for work, kinds in (((), {"log_check"}), (logs, set())):
        now = _snapshot(answers=ALL, not_yet=("log",), work=work)
        told = [{**o, "evidence": {"asked_with": compared.asked_with(
            now, o["source"], o["subject"])}} for o in now.observations]
        now = dataclasses.replace(now, observations=told)
        assert (record.check_would(now) or set()) & {"log_check"} == kinds
    for state, wait in (("running", {}), ("waiting", TIME_WAITS), ("waiting", OWNER_WAITS)):
        assert record.check_would(_snapshot(work=(("read_diagram", state, {}, wait),))) is None


@pytest.mark.parametrize(
    ("state", "more", "says"),
    [
        ("waiting", {}, "Nothing changed since the last check"),
        ("waiting", {"failed_items": {}}, "Nothing changed since the last check"),
        ("waiting", {"failed_items": {"connected.telemetry.sql": "needs_grant"}}, None),
        ("failed", {}, None),
        ("done", {}, "only searches your logs again"),
        # It failed for a name that is not searched for any more
        ("failed", {"user_agent": "Old"}, "only searches your logs again"),
    ],
)
def test_the_note_never_hides_a_check_that_could_help(
    state: str, more: dict[str, Any], says: str | None
) -> None:
    logs = {**LOGS, "target": f"{REF}|Acme", "item_ids": [*ALL], **more}
    now = _snapshot(answers=ALL, not_yet=("log",), work=(
        ("read_demo", "done", DEMO), ("log_check", state, logs)))
    now = dataclasses.replace(now, observations=[
        {**o, "evidence": {"asked_with": compared.asked_with(now, o["source"], o["subject"])}}
        for o in now.observations])
    note = next_step.check_note(now)
    assert note is None if says is None else says in (note or "")
    assert bool(record.check_would(now)) is (says != "Nothing changed since the last check")


def test_an_approved_package_is_ready_to_send() -> None:
    """Also with moments that nobody confirmed. Not one whose diagram is gone."""
    for given in ({"answers": MUST}, {"points": ("proposed",)}):
        stage, step = stage_and_next_step(_snapshot(**given), package_approved=True)
        assert (stage, step.code, step.who) == ("send", "send_package", "you")
    now = _snapshot(files={"demo": "checked"})
    assert stage_and_next_step(now, package_approved=True)[1].code == "upload_diagram"


# --- The routes, on real Postgres -------------------------------------------------------------

BASE_URL = "http://localhost:8000"
OWNER, OTHER = "dev-owner", "someone-else"
PRIVATE, OUTBOX = "/Volumes/main/pf/private", "/Volumes/main/pf/outbox"
ROOT = "/api/validations"
NOT_FOUND = "Nothing here has that id. Go back to your validations and open it again."
# Every route that names a validation, with a body it accepts
OF_ONE: list[tuple[str, str, Any]] = [
    ("GET", "", None),
    ("DELETE", "", None),
    ("GET", "/stream", None),
    ("POST", "/cycles", None),
    ("POST", "/alerts/{alert_id}/seen", None),
    ("PUT", "/expectations", {"text": "Reads tables"}),
    ("PUT", "/track", {"track": "connected_isv"}),
    ("PUT", "/user-agent", {"product": "Acme_Sync"}),
    ("PUT", "/facts/{fact_id}", {"value": True}),
    ("POST", "/files?kind=demo&name=demo.mp4", None),
    ("DELETE", "/files/{file_id}", None),
    ("GET", "/files/{file_id}/content", None),
    ("POST", "/points", {"title": "Reads a table"}),
    ("PUT", "/points/{point_id}", {"state": "confirmed"}),
    ("POST", "/points/{point_id}/back", None),
    ("PUT", "/points", {"state": "confirmed", "point_ids": ["p1"]}),
    ("PUT", "/source", {"repo": "acme/sync"}),
    ("POST", "/items/{item_id}/claim", {"words": "We do"}),
    ("POST", "/claims", {"listed": [], "left_out": [], "digest": record.digest_of([])}),
    ("POST", "/questions", {"questions": [{"words": "How?", "item_id": "connected.docs"}]}),
    ("PUT", "/questions/{question_id}", {"answer": "Like this"}),
    ("DELETE", "/questions/{question_id}", None),
    ("PUT", "/told", {"check": 1, "told": True}),
    ("POST", "/check", None),
    ("GET", "/package", None),
    ("GET", f"/package/content?sha256={'0' * 64}", None),
    ("POST", "/package/approve", {"manifest_sha256": "a" * 64}),
    ("POST", "/package/send", {"manifest_sha256": "a" * 64}),
    ("PUT", "/package/seen-secret", {"file_id": "demo1", "start_s": 1, "page": None,
                                     "kinds": ["databricks_pat"], "not_real": True}),
]
# They need a volume: tests/test_validation_file_routes_w7.py
WITH_VOLUMES = {"/files", "/package/approve", "/package/send", "/package/seen-secret"}


@pytest.fixture(autouse=True)
def empty_volumes(monkeypatch: pytest.MonkeyPatch) -> None:
    """There is no workspace here to list a volume (#445): test_validation_file_routes_w7.py."""
    async def looked(_volume: str, **_access: str) -> None: ...

    monkeypatch.setattr(validations.volumes, "check_outbox", looked)
    monkeypatch.setattr(validations.volumes, "check_private", looked)


def _app(db: psycopg.AsyncConnection) -> Any:
    settings = load_settings({"CODAF_DEV_MODE": "true"})  # the validation edition
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_conn = db
    return app


def _client(app: Any) -> httpx.AsyncClient:
    csrf = issue_csrf_token(app.state.settings.csrf_secret, OWNER)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url=BASE_URL,
        headers={"X-Forwarded-User": OWNER, "Origin": BASE_URL, "X-CoDAF-CSRF": csrf},
    )


async def _ok(
    client: httpx.AsyncClient, method: str, path: str, body: Any = None, status: int = 200
) -> Any:
    reply = await client.request(method, ROOT + path, json=body)
    assert reply.status_code == status, (method, path, reply.text)
    return reply.json()


async def _refused(
    client: httpx.AsyncClient, method: str, path: str, body: Any = None
) -> tuple[int, str, str]:
    """Status, code and message, from a body that holds nothing else."""
    # Escaped to ASCII, so that a body can carry a lone surrogate
    sent = {} if body is None else {"content": json.dumps(body)}
    reply = await client.request(
        method, ROOT + path, headers={"Content-Type": "application/json"}, **sent
    )
    assert set(reply.json()) == {"detail"}, reply.text
    assert set(reply.json()["detail"]) == {"code", "message"}
    return reply.status_code, reply.json()["detail"]["code"], reply.json()["detail"]["message"]


async def _upload(
    db: psycopg.AsyncConnection, vid: str, file_id: str, kind: str = "demo", owner: str = OWNER
) -> None:
    """What W7's upload and W9's file check will do."""
    await db.execute(
        "UPDATE codaf.validation_settings SET private_volume = %s, outbox_volume = %s",
        (PRIVATE, OUTBOX),
    )
    await record.receive_file(
        db, vid, file_id=file_id, kind=kind, name=f"{file_id}.bin", media_type=None, size_bytes=1,
        sha256=(file_id.encode().hex() * 64)[:64], volume_path=f"{PRIVATE}/{vid}/{file_id}",
        owner=owner,
    )
    assert await record.mark_file_checked(db, file_id, media_type="video/mp4", duration_s=9.5)
    await db.execute("UPDATE codaf.validation_work SET state = 'done' WHERE state = 'ready'")


def _item(view: Any, item_id: str) -> Any:
    return next(i for i in view["items"] if i["item_id"] == item_id)


async def test_the_owner_takes_a_validation_through_every_working_route(
    db_conn: psycopg.AsyncConnection,
) -> None:
    async with _client(_app(db_conn)) as client:
        empty = await _ok(client, "GET", "/settings")
        assert (empty["ready"], empty["private_volume"]) == (False, None)
        saved = await _ok(client, "PUT", "/settings", {
            "private_volume": PRIVATE.replace("main", "Main"), "outbox_volume": OUTBOX,
            "warehouse_id": "abc123",
        })
        assert saved == {"private_volume": PRIVATE, "outbox_volume": OUTBOX,
                         "warehouse_id": "abc123", "set_by_deploy": [], "ready": True}
        assert await _ok(client, "GET", "/settings") == saved

        new = await _ok(client, "POST", "", {"partner_name": "Acme", "product_name": "Sync"}, 201)
        at = "/" + new["validation_id"]
        assert (new["stage"], new["items"], new["cycle"]["number"]) == ("describe", [], 1)
        view = await _ok(client, "PUT", f"{at}/expectations", {"text": "Reads tables"})
        assert (view["expectations"], view["stage"]) == ("Reads tables", "show")
        view = await _ok(client, "PUT", f"{at}/user-agent", {"product": "Acme_Sync"})
        assert view["user_agent_product"] == "Acme_Sync"
        assert view["work"] == []  # no checklist yet, so nothing to search the logs for
        view = await _ok(client, "PUT", f"{at}/track", {"track": "connected_isv"})
        assert (view["track"], view["cycle"]["checklist"]) == ("connected_isv", "connected_isv@1")
        assert [w["kind"] for w in view["work"]] == ["log_check"]

        view = await _ok(client, "PUT", f"{at}/facts/uses_jdbc",
                         {"value": False, "reason": "Python only"})
        fact = next(f for f in view["facts"] if f["fact_id"] == "uses_jdbc")
        assert (fact["value"], fact["reason"]) == (False, "Python only")
        assert _item(view, "connected.jdbc.driver")["status"] == "not_applicable"
        view = await _ok(client, "POST", f"{at}/items/connected.docs/claim", {"words": "We do"})
        docs = _item(view, "connected.docs")
        assert (docs["status"], docs["evidence"][0]["words"]) == ("claimed", "We do")
        view = await _ok(client, "PUT", f"{at}/source", {"repo": "https://github.com/acme/sync"})
        assert (view["cycle"]["repo"], view["cycle"]["commit_sha"]) == ("acme/sync", None)

        await _upload(db_conn, new["validation_id"], "demo1")
        view = await _ok(client, "POST", f"{at}/points",
                         {"title": "Reads a table", "file_id": "demo1", "start_s": 2.5}, 201)
        point = view["points"][0]
        assert (point["title"], point["start_s"], point["state"]) == (
            "Reads a table", 2.5, "confirmed",
        )
        view = await _ok(client, "PUT", f"{at}/points/{point['point_id']}",
                         {"state": "dismissed", "title": "Writes a table"})
        assert (view["points"][0]["title"], view["points"][0]["state"]) == (
            "Writes a table", "dismissed",
        )
        view = await _ok(client, "DELETE", f"{at}/files/demo1")
        assert view["files"][0]["state"] == "removed"

        await record.raise_alert(db_conn, view["cycle"]["cycle_id"], "lapsed")
        (card,) = (await _ok(client, "GET", ""))["validations"]
        assert (card["open_alerts"], card["stage"], card["items_verified"]) == (1, "show", 0)
        alert = (await _ok(client, "GET", at))["alerts"][0]
        view = await _ok(client, "POST", f"{at}/alerts/{alert['alert_id']}/seen")
        assert view["alerts"] == []

        view = await _ok(client, "POST", f"{at}/cycles?everything=true", status=201)
        assert (view["cycle"]["number"], view["cycle"]["origin"]) == (2, "repeated")
        docs = _item(view, "connected.docs")
        assert (docs["status"], docs["evidence"][0]["from_check"]) == ("claimed", 1)
        assert _item(view, "connected.jdbc.driver")["status"] == "not_applicable"
        assert await _ok(client, "GET", at) == view

        # The yearly check opens the next one. The page calls it that, and never a renewal (#531)
        cycle = view["cycle"]["cycle_id"]
        assert await record.mark_sent(db_conn, cycle, owner=OWNER)
        await db_conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
        assert await record.open_renewal(db_conn, new["validation_id"])
        view = await _ok(client, "GET", at)
        assert (view["cycle"]["number"], view["cycle"]["origin"]) == (3, "repeated")
        assert [a["kind"] for a in view["alerts"]] == ["new_check_started"]
        # A month later the one that was sent has run out. That was told already
        await db_conn.execute("UPDATE codaf.validations SET valid_until = NOW()")
        assert await record.raise_alert(db_conn, view["cycle"]["cycle_id"], "lapsed")
        reply = json.dumps(view := await _ok(client, "GET", at)).lower()
        assert [a["kind"] for a in view["alerts"]] == ["new_check_started"]
        for word in ("renewal", "resubmit", "lapsed", "expire", "valid_until"):
            assert word not in reply


async def test_someone_elses_validation_is_not_found_on_every_route(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """The same answer as for an id that does not exist, and nothing changes."""
    theirs = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Theirs", launched_by=OTHER
    )
    mine = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Mine", launched_by=OWNER
    )
    for vid, owner in ((theirs, OTHER), (mine, OWNER)):
        await record.confirm_track(db_conn, vid, "connected_isv", owner=owner)
    await _upload(db_conn, theirs, "demo1", owner=OTHER)
    await record.add_point(db_conn, theirs, title="Theirs", owner=OTHER)
    snap = await record.get_validation(db_conn, theirs, owner=OTHER)
    await record.raise_alert(db_conn, snap.cycle["cycle_id"], "lapsed")
    before = await record.get_validation(db_conn, theirs, owner=OTHER)
    ids = {
        "file_id": "demo1", "point_id": before.points[0]["point_id"],
        "alert_id": str(before.alerts[0]["alert_id"]), "item_id": "connected.docs",
        "fact_id": "uses_jdbc", "question_id": "q1",
    }
    app = _app(db_conn)
    listed = {
        (m, r.path.removeprefix(ROOT + "/{validation_id}"))
        for r in validations.router.routes for m in r.methods if "{validation_id}" in r.path
    }
    assert listed == {(method, path.partition("?")[0]) for method, path, _ in OF_ONE}
    async with _client(app) as client:
        for method, path, body in OF_ONE:
            for vid in (theirs, "missing"):
                answer = await _refused(client, method, f"/{vid}{path.format(**ids)}", body)
                assert answer == (404, "not_found", NOT_FOUND), (method, path, vid)
        # Their ids inside a validation of mine
        for method, path, body in (
            ("DELETE", "/files/demo1", None),
            ("PUT", f"/points/{ids['point_id']}", {"state": "dismissed"}),
            ("POST", f"/alerts/{ids['alert_id']}/seen", None),
            ("PUT", "/source", {"file_id": "demo1"}),
            ("POST", "/points", {"title": "x", "file_id": "demo1"}),
            # Ids no route could have given out
            ("POST", "/alerts/first/seen", None),
            ("POST", f"/alerts/{2**70}/seen", None),
            ("DELETE", "/files/a%00b", None),
            ("PUT", "/source", {"file_id": "a\x00b"}),
            ("PUT", "/source", {"file_id": "\ud800"}),
            ("POST", "/points", {"title": "x", "file_id": "a\x00b"}),
            ("POST", "/points", {"title": "x", "file_id": "\ud800"}),
        ):
            assert await _refused(client, method, f"/{mine}{path}", body) == (
                404, "not_found", NOT_FOUND
            ), path
        cards = (await _ok(client, "GET", ""))["validations"]
        assert [c["validation_id"] for c in cards] == [mine]
    assert await record.get_validation(db_conn, theirs, owner=OTHER) == before


class Runner:
    """Stands in for the background runner: what it would find when it is woken."""

    def __init__(self, dsn: str) -> None:
        self.dsn, self.found = dsn, []

    def kick(self, reason: str) -> None:
        with psycopg.connect(self.dsn) as other:  # sees only what is committed
            self.found.append({
                str(kind) for (kind,) in other.execute(
                    "SELECT kind FROM codaf.validation_work WHERE state = 'ready'").fetchall()})


async def test_a_change_wakes_the_runner_after_its_commit_and_check_starts_what_is_left(
    db_conn: psycopg.AsyncConnection, pg_dsn: str
) -> None:
    app = _app(db_conn)
    app.state.validation_runner = runner = Runner(pg_dsn)
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OWNER
    )
    await _upload(db_conn, vid, "demo1")
    async with _client(app) as client:
        view = await _ok(client, "PUT", f"/{vid}/track", {"track": "connected_isv"})
        assert runner.found == [{"match_evidence"}]
        await _ok(client, "POST", f"/{vid}/items/connected.docs/claim", {"words": "We do"})
        await _refused(client, "PUT", f"/{vid}/source", {"repo": "not a repo"})
        assert len(runner.found) == 1  # neither gives it anything to do

        total = view["comparison"]["items_to_compare"]
        assert view["comparison"]["items_compared"] == 0
        assert {w["tries_again_at"] for w in view["work"]} == {None}
        rules_out = next(i.applies_when[0] for i in load_ref(REF)[0].items
                         if i.applies_when and any("demo" in group for group in i.proof))
        fact = f"/{vid}/facts/{rules_out}"
        out = await _ok(client, "PUT", fact, {"value": False, "reason": "We use REST"})
        assert out["comparison"]["items_to_compare"] < total
        back = await _ok(client, "PUT", fact, {"value": True})
        assert back["comparison"]["items_to_compare"] == total and len(runner.found) == 3

        await db_conn.execute(
            "UPDATE codaf.validation_work SET state = 'waiting', waiting_for = 'time',"
            " error_code = 'http_503', due_at = NOW() + INTERVAL '5 minutes', updated_at = NOW()"
            " WHERE kind = 'match_evidence'")
        paused = await _ok(client, "GET", f"/{vid}")
        (work,) = [w for w in paused["work"] if w["kind"] == "match_evidence"]
        wait = datetime.fromisoformat(work["tries_again_at"]) - datetime.fromisoformat(
            work["updated_at"])
        assert wait == timedelta(minutes=5)

        await db_conn.execute(
            "UPDATE codaf.validation_work SET state = 'failed', error_code = 'needs_grant',"
            " waiting_for = NULL, due_at = NULL,"
            """ input = input || '{"needs": {"code": "needs_grant", "statement": "GRANT x;"},"""
            """ "failed_items": {"connected.docs": "statement_failed"}}'"""
            " WHERE kind = 'match_evidence'")
        assert all(w["failed_items"] is None for w in view["work"])
        view = await _ok(client, "GET", f"/{vid}")
        (work,) = [w for w in view["work"] if w["kind"] == "match_evidence"]
        assert work["needs"] == "GRANT x;"
        assert work["failed_items"] == [
            {"item_id": "connected.docs", "error_code": "statement_failed"}
        ]
        view = await _ok(client, "POST", f"/{vid}/check")
        assert runner.found[-1] == {"match_evidence"}
        assert [w["needs"] for w in view["work"] if w["kind"] == "match_evidence"] == [
            "GRANT x;", None]


async def test_check_is_refused_for_another_owner_before_the_record_is_asked(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OTHER
    )
    asked: list[str] = []

    async def request_check(db: Any, validation_id: str, *, owner: str) -> None:
        asked.append(validation_id)

    monkeypatch.setattr(record, "request_check", request_check)
    async with _client(_app(db_conn)) as client:
        reply = await client.post(f"{ROOT}/{vid}/check")
    assert (reply.status_code, reply.json()["detail"]["code"], asked) == (404, "not_found", [])


async def test_no_change_that_leaves_the_runner_asleep_creates_work(
    db_conn: psycopg.AsyncConnection,
) -> None:
    source = {f.__name__: inspect.getsource(f) for f in validations._NO_WORK}
    assert set(source) == {
        "mark_alert_seen", "add_claim", "claim_all", "answer_question", "remove_question",
        "set_told"}
    assert not any("create_work_for" in text for text in source.values())


async def test_a_refused_request_gets_its_code_and_never_a_raw_error(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OWNER
    )
    async with _client(_app(db_conn)) as client:
        for method, path, body, expected in (
            ("POST", "", {"partner_name": "Acme", "product_name": "Sync"},
             (409, "validation_exists")),
            ("POST", "", {"partner_name": " ", "product_name": "x"}, (422, "partner_name_empty")),
            ("POST", "", {"partner_name": "a"}, (422, "invalid_request")),
            ("POST", f"/{vid}/cycles", None, (409, "track_not_confirmed")),
            ("PUT", f"/{vid}/told", {"check": 1, "told": True}, (409, "not_the_last_sent")),
            ("PUT", f"/{vid}/told", {"told": True}, (422, "invalid_request")),
            ("PUT", f"/{vid}/track", {"track": "other"}, (422, "invalid_request")),
            ("PUT", f"/{vid}/track", {"track": "mcpm", "status": "verified"},
             (422, "invalid_request")),
            ("PUT", f"/{vid}/expectations", {"text": "a\x00b"}, (422, "expectations_invalid")),
            ("PUT", f"/{vid}/source", {"repo": "not a repo"}, (422, "bad_repo")),
            ("PUT", "/settings", {"private_volume": PRIVATE, "outbox_volume": PRIVATE},
             (422, "same_volume")),
        ):
            answer = await _refused(client, method, path, body)
            assert answer[:2] == expected, (path, answer)
        for error, expected in (
            (psycopg.OperationalError("host db.example refused"), (503, "database_unavailable")),
            (psycopg.errors.CheckViolation("row (secret)"), (500, "internal_error")),
        ):
            async def broken(*_a: Any, _error: Exception = error, **_k: Any) -> None:
                raise _error

            monkeypatch.setattr(record, "get_validation", broken)
            status, code, message = await _refused(client, "GET", f"/{vid}")
            assert (status, code) == expected
            assert "secret" not in message and "db.example" not in message


async def test_text_postgres_cannot_hold_is_refused_in_every_field(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OWNER
    )
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    point = await record.add_point(db_conn, vid, title="Reads", owner=OWNER)
    names = {"partner_name": "a", "product_name": "b"}
    volumes = {"private_volume": PRIVATE, "outbox_volume": OUTBOX, "warehouse_id": "w"}
    bodies: list[tuple[str, str, dict[str, Any], tuple[str, ...]]] = [
        ("POST", "", names, tuple(names)),
        ("PUT", "/settings", volumes, tuple(volumes)),
        ("PUT", f"/{vid}/expectations", {"text": "x"}, ("text",)),
        ("PUT", f"/{vid}/track", {"track": "mcpm"}, ("track",)),
        ("PUT", f"/{vid}/user-agent", {"product": "x"}, ("product",)),
        ("PUT", f"/{vid}/facts/uses_jdbc", {"value": True}, ("reason",)),
        ("POST", f"/{vid}/points", {"title": "x"}, ("title", "detail", "file_id")),
        ("PUT", f"/{vid}/points/{point}", {"state": "confirmed"}, ("title", "detail", "state")),
        ("PUT", f"/{vid}/source", {"repo": "acme/sync"}, ("repo", "commit_sha")),
        ("PUT", f"/{vid}/source", {}, ("file_id",)),
        ("POST", f"/{vid}/items/connected.docs/claim", {"words": "x"}, ("words",)),
    ]
    async with _client(_app(db_conn)) as client:
        for method, path, body, fields in bodies:
            for field in fields:
                for bad in ("a\x00b", "a\ud800b"):
                    status, code, _ = await _refused(client, method, path, {**body, field: bad})
                    assert status in (404, 422), (path, field, bad, code)


def test_every_code_the_record_can_refuse_with_has_an_answer() -> None:
    source = inspect.getsource(record) + inspect.getsource(package)
    codes = set(re.findall(r'(?:RecordError|super\(\).__init__)\("([a-z_]+)"\)', source))
    assert "cannot_send" in codes
    for field in re.findall(r'_text\("([a-z_]+)"', source):
        codes |= {f"{field}_{end}" for end in ("empty", "too_long", "invalid")}
    assert len(codes) > 40
    assert codes <= set(validations.ANSWERS)
    for code, (status, message) in validations.ANSWERS.items():
        assert status in (404, 409, 416, 422, 500, 503) and message.endswith("."), code


def test_no_route_calls_a_function_that_checks_no_owner() -> None:
    used = {
        node.attr for node in ast.walk(ast.parse(inspect.getsource(validations)))
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
        and node.value.id == "record"
    }
    assert "get_validation" in used and not used & record.RUNNER_ONLY


def test_a_sent_cycle_cannot_be_sent_again() -> None:
    ready, sent = _progress(_snapshot(answers=MUST)), _progress(_snapshot(answers=MUST, sent=True))
    assert (ready["can_send"], sent["can_send"]) == (True, False)


async def test_saving_the_same_repository_again_says_what_to_do(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OWNER
    )
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    async with _client(_app(db_conn)) as client:
        await _ok(client, "PUT", f"/{vid}/source", {"repo": "acme/sync"})
        before = await record.get_validation(db_conn, vid, owner=OWNER)
        for same in ("acme/sync", "https://github.com/acme/sync"):
            reply = await client.put(f"/api/validations/{vid}/source", json={"repo": same})
            detail = reply.json()["detail"]
            assert (reply.status_code, detail["code"]) == (409, "source_unchanged")
            assert "Check my latest code" in detail["message"]
        assert (await record.get_validation(db_conn, vid, owner=OWNER)).work == before.work
        view = await _ok(client, "PUT", f"/{vid}/source", {"repo": "acme/other"})
    assert view["cycle"]["repo"] == "acme/other"


async def test_an_item_lists_only_the_evidence_its_status_rests_on(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OWNER
    )
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await record.set_user_agent(db_conn, vid, "Acme_Sync", owner=OWNER)
    await record.set_source(db_conn, vid, repo="acme/sync", commit_sha=COMMIT, owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    await _upload(db_conn, vid, "demo2")
    await _upload(db_conn, vid, "dia1", "diagram")
    cycle = (await record.get_validation(db_conn, vid, owner=OWNER)).cycle["cycle_id"]

    async def observe(source: str, subject: str, evidence: dict[str, Any],
                      answer: str = "supports", item: str = "connected.uc.namespace") -> None:
        assert await record.add_observation(
            db_conn, cycle_id=cycle, work_id=f"w{subject}{answer}", item_id=item, source=source,
            subject=subject, observation=answer, evidence=evidence,
        )

    await observe("repo", "d" * 40, {"reasoning": "an older commit"}, "contradicts")
    await observe("repo", COMMIT, {
        "reasoning": "Uses three-part names", "not_read": ["big.bin"],
        "citations": [{"path": "a.py", "line": 3, "text": "x"}, {"path": "no line"}, "junk"],
    })
    await observe("log", "2026-12-01/2026-12-02", {"user_agent": "Acme_Sync"}, "contradicts")
    await observe("log", "2026-12-03/2026-12-04", {"user_agent": "Acme_Sync", "row_count": 7})
    await observe("log", "2026-12-05/2026-12-06", {"user_agent": "Other"}, "contradicts")
    await observe("demo", "demo1", {"moments": [{"start_s": 4, "end_s": 6, "what": "A table"}]})
    await observe("demo", "demo2", {"moments": "junk"}, "contradicts")
    await observe("diagram", "dia1", {"page": True, "labels": ["Unity Catalog"]},
                  item="connected.diagram")
    await observe("demo", "demo1", {}, "unusable")
    await record.remove_file(db_conn, vid, "demo2", owner=OWNER)

    async with _client(_app(db_conn)) as client:
        view = await _ok(client, "GET", f"/{vid}")
    item, diagram = _item(view, "connected.uc.namespace"), _item(view, "connected.diagram")
    assert (diagram["evidence"][0]["labels"], diagram["evidence"][0]["page"]) == (
        ["Unity Catalog"], None,
    )
    assert (item["status"], item["unmet"]) == ("verified", [])
    evidence = {e["source"]: e for e in item["evidence"]}
    assert len(item["evidence"]) == 3 and set(evidence) == {"repo", "log", "demo"}
    assert evidence["repo"]["commit_sha"] == COMMIT
    assert evidence["repo"]["citations"] == [{"path": "a.py", "line": 3, "text": "x"}]
    assert evidence["repo"]["not_read"] == ["big.bin"]
    assert (evidence["log"]["log_window"], evidence["log"]["log_rows"]) == (
        "2026-12-03/2026-12-04", 7,
    )
    assert (evidence["demo"]["file_id"], evidence["demo"]["moments"]) == (
        "demo1", [{"start_s": 4.0, "end_s": 6.0, "what": "A table", "on_screen": None}],
    )


# --- The live signal --------------------------------------------------------------------------


class _Page:
    """An open page: drives the stream through the whole ASGI app, as uvicorn does."""

    def __init__(self) -> None:
        self.chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self.gone = asyncio.Event()

    async def frame(self) -> tuple[str, Any]:
        """The next event, past any keepalive."""
        while (chunk := await asyncio.wait_for(self.chunks.get(), 5)).startswith(b":"):
            pass
        fields = dict(line.split(": ", 1) for line in chunk.decode().strip().split("\n"))
        return fields["event"], json.loads(fields["data"])


@contextlib.asynccontextmanager
async def _open_page(app: Any, vid: str) -> AsyncIterator[_Page]:
    page = _Page()

    async def receive() -> Any:
        await page.gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: Any) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == 200
            assert dict(message["headers"])[b"content-type"].startswith(b"text/event-stream")
        elif message.get("body"):
            page.chunks.put_nowait(message["body"])

    path = f"{ROOT}/{vid}/stream"
    served = asyncio.create_task(app({
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
        "query_string": b"", "headers": [(b"host", b"localhost:8000"),
                                         (b"x-forwarded-user", OWNER.encode())],
        "client": ("127.0.0.1", 44444), "server": ("localhost", 8000),
    }, receive, send))
    try:
        yield page
    finally:
        page.gone.set()
        await asyncio.wait_for(served, 5)


async def test_an_open_page_gets_a_frame_after_every_write_and_no_other(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app = _app(db_conn)
    vid, other = [
        await record.create_validation(
            db_conn, partner_name="Acme", product_name=name, launched_by=OWNER
        ) for name in ("Sync", "Other")
    ]
    first = await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    assert await record.mark_sent(db_conn, first, owner=OWNER)
    await record.add_questions(db_conn, vid, [{"words": "Why?"}], owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    point = await record.add_point(db_conn, vid, title="Reads", owner=OWNER)
    await record.mark_file_checked(db_conn, "demo1", media_type="video/mp4")
    await record.propose_points(db_conn, "demo1", [{"start_s": 1, "what": "Lists"}])
    snap = await record.get_validation(db_conn, vid, owner=OWNER)
    proposed = next(p["point_id"] for p in snap.points if p["state"] == "proposed")
    await record.raise_alert(db_conn, snap.cycle["cycle_id"], "lapsed")
    alert = (await record.get_validation(db_conn, vid, owner=OWNER)).alerts[0]["alert_id"]
    ids = {"file_id": "demo1", "point_id": point, "alert_id": alert,
           "item_id": "connected.docs", "fact_id": "uses_jdbc",
           "question_id": snap.questions[0]["question_id"]}
    changed = ("changed", {"validation_id": vid})
    # The delete answers not_available_yet until the record can do it (#605)
    writes = [w for w in OF_ONE
              if w[0] != "GET" and w[1].partition("?")[0] not in WITH_VOLUMES
              and w[:2] != ("DELETE", "")]
    # Last: the ids are of the first cycle, and only of a sent one was anybody told. First: the
    # points of a clip that is still here
    writes.sort(key=lambda w: {"/cycles": 1, "/told": 2}.get(
        w[1], -1 if w[:2] == ("PUT", "/points") else 0))
    async with _client(app) as client, _open_page(app, vid) as page, _open_page(app, other) as idle:
        assert await page.frame() == changed  # connecting counts as a change
        await idle.frame()
        for method, path, body in writes:
            if path == "/told":
                cycle = (await record.get_validation(db_conn, vid, owner=OWNER)).cycle
                await record.mark_sent(db_conn, cycle["cycle_id"], owner=OWNER)
                body = {**body, "check": cycle["number"]}
            elif body and "point_ids" in body:
                body = {**body, "point_ids": [proposed]}
            elif path == "/points/{point_id}/back":  # only what is left out is put back
                await record.update_point(db_conn, vid, point, state="dismissed", owner=OWNER)
            reply = await client.request(method, f"{ROOT}/{vid}{path.format(**ids)}", json=body)
            assert reply.is_success, reply.text
            assert await page.frame() == changed, path
            assert page.chunks.empty()
        # A refused write is no change; one from another thread, as a runner's may be, is
        await _refused(client, "PUT", f"/{vid}/source", {"repo": "not a repo"})
        await asyncio.sleep(0.05)
        assert page.chunks.empty() and idle.chunks.empty()
        await asyncio.to_thread(signals.changed, vid)
        assert await page.frame() == changed
    assert signals._listening == {}


async def test_an_idle_page_runs_no_query_in_an_hour_and_leaves_nothing_when_closed(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OWNER
    )
    ran: list[Any] = []
    execute = psycopg.AsyncCursor.execute

    async def counted(self: Any, query: Any, *args: Any, **given: Any) -> Any:
        ran.append(query)
        return await execute(self, query, *args, **given)

    monkeypatch.setattr(psycopg.AsyncCursor, "execute", counted)
    # A keepalive goes out every 15 seconds: 240 of them are an hour
    monkeypatch.setattr("fastapi.routing._PING_INTERVAL", 0.002)
    tasks = asyncio.all_tasks()
    async with _open_page(_app(db_conn), vid) as page:
        assert (await page.frame())[0] == "changed"
        assert ran  # the owner check, so the counter counts
        ran.clear()
        for _ in range(240):
            assert (await asyncio.wait_for(page.chunks.get(), 5)).startswith(b":")
        assert ran == []
        assert list(signals._listening) == [vid]
    assert signals._listening == {} and asyncio.all_tasks() == tasks
    signals.changed(vid)  # nobody is listening
