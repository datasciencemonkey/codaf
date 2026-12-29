"""A token that a reader saw in a file is named before the package leaves (#510).

The whole app over the fake volumes of ``test_validation_file_routes_w7.py``. A clip is looked at
through what its reader wrote down, wherever that is kept. Every secret here is made up.
"""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest

from codaf.api import validations
from codaf.validation import agent_state, file_checks, package, readable, record
from test_validation_file_checks_w7 import SECRETS, mp4, pdf
from test_validation_file_routes_w7 import (  # noqa: F401 - fixtures
    OUTBOX,
    OWNER,
    Owner,
    files_api,
    owner,
    pool,
)

TOKEN = SECRETS["databricks_pat"]
CLEAN = {"start_s": 12.4, "what": "Signs in", "evidence": "Token field"}


async def _ids(owner: Owner) -> dict[str, str]:  # noqa: F811
    return {f["kind"]: f["file_id"] for f in await owner.rows() if f["state"] == "checked"}


async def _answers(owner: Owner, source: str, file_id: str, **evidence: Any) -> None:  # noqa: F811
    now = await record.get_validation(owner.pool, owner.vid, owner=OWNER)
    await record.add_observation(
        owner.pool, cycle_id=now.cycle["cycle_id"], work_id=f"w{len(now.observations)}",
        item_id="connected.demo", source=source, subject=file_id, observation="supports",
        evidence=evidence)


async def _seen(owner: Owner) -> list[tuple[Any, ...]]:  # noqa: F811
    rows = (await owner.ok("GET", "/package"))["seen_secrets"]
    return [(r["name"], r["start_s"], r["page"], r["looks_like"], r["not_real"]) for r in rows]


async def _approve(owner: Owner) -> tuple[int, str]:  # noqa: F811
    """The status, and the words of a refusal."""
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    reply = await owner.call("POST", "/package/approve", json={"manifest_sha256": sha256})
    assert TOKEN not in reply.text
    return reply.status_code, "" if reply.is_success else reply.json()["detail"]["message"]


async def _say(owner: Owner, nth: int = 0, *, not_real: bool = True) -> Any:  # noqa: F811
    row = (await owner.ok("GET", "/package"))["seen_secrets"][nth]
    return await owner.ok("PUT", "/package/seen-secret", {
        **{k: row[k] for k in ("file_id", "start_s", "page", "kinds")}, "not_real": not_real})


async def _sent(owner: Owner) -> dict[str, Any]:  # noqa: F811
    assert (await _approve(owner))[0] == 200
    await owner.ok("POST", "/package/send")
    content = list(owner.files_api.within(OUTBOX).values())[-1]
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        text = archive.read("manifest.json").decode()
        assert TOKEN not in text + archive.read("read-first.html").decode()
    return dict(json.loads(text))


@pytest.mark.parametrize("new_check", [False, True])
@pytest.mark.parametrize("answer", ["confirmed", "dismissed", "reworded"])
@pytest.mark.parametrize("where", ["what", "evidence"])
async def test_a_token_in_a_point_of_a_clip_stops_the_package_whatever_is_made_of_the_point(
    owner: Owner, where: str, answer: str, new_check: bool  # noqa: F811
) -> None:
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    await record.propose_points(owner.pool, demo, [{**CLEAN, where: f"Types {TOKEN} there"}])
    point = (await owner.ok("GET", ""))["points"][0]
    await owner.ok("PUT", f"/points/{point['point_id']}", {
        "state": "dismissed" if answer == "dismissed" else "confirmed",
        **({"title": "Signs in"} if answer == "reworded" else {})})
    await owner.prove()
    if new_check:
        await owner.ok("POST", "/cycles")
        await owner.done()
    status, words = await _approve(owner)
    assert status == 409
    for said in ("demo.mp4\u201d at 0:12", "a Databricks token", package.IF_REAL):
        assert said in words
    assert await _seen(owner) == [("demo.mp4", 12, None, "a Databricks token", False)]


async def test_a_token_in_an_answer_about_a_file_stops_the_package(
    owner: Owner  # noqa: F811
) -> None:
    """Also one that no longer counts, and one with no usable place."""
    await owner.ready()
    paper = await owner.checked("other", "setup.pdf", pdf())
    await owner.pool_run("UPDATE codaf.validation_work SET state = 'done', waiting_for = NULL")
    ids = await _ids(owner)
    moment = {"start_s": 75, "end_s": 80, "what": "Settings", "on_screen": f"Token {TOKEN}"}
    await _answers(owner, "demo", ids["demo"], moments=[moment, {"start_s": "x", "what": TOKEN}])
    await _answers(owner, "demo", ids["demo"], moments=[])  # this one counts
    await _answers(owner, "diagram", ids["diagram"], labels=[TOKEN], page=None)
    await _answers(owner, "document", paper, labels=["Set-up", f"Use {TOKEN}"], page=3)
    pat = "a Databricks token"
    # The words of a file with no pages can have a number too
    await _answers(owner, "diagram", ids["diagram"], labels=[TOKEN], page=2)
    assert await _seen(owner) == [
        ("demo.mp4", None, None, pat, False), ("demo.mp4", 75, None, pat, False),
        ("diagram.png", None, None, pat, False), ("setup.pdf", None, 3, pat, False)]
    for at in ("demo.mp4\u201d shows", "demo.mp4\u201d at 1:15 shows", "diagram.png\u201d shows",
               "setup.pdf\u201d on or near page 3 shows"):
        status, words = await _approve(owner)
        assert status == 409 and at in words
        nth = next(n for n, s in enumerate(await _seen(owner)) if not s[-1])
        await _say(owner, nth)
    assert len((await _sent(owner))["partner_says_not_real"]) == 4


async def test_a_token_seen_in_an_earlier_check_is_not_forgotten(
    owner: Owner  # noqa: F811
) -> None:
    """A new check copies only the answers that count. The clip is the same, so it is still named,
    also when it is uploaded once more."""
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    await _answers(owner, "demo", demo, moments=[
        {"start_s": 5, "end_s": None, "what": "", "on_screen": TOKEN}])
    await _answers(owner, "demo", demo, moments=[])
    await owner.ok("POST", "/cycles")
    await owner.done()
    assert [s[1] for s in await _seen(owner)] == [5]
    await owner.ok("DELETE", f"/files/{(await _ids(owner))['demo']}")
    assert await _seen(owner) == []  # it is not in the package
    await owner.checked("demo", "again.mp4", mp4())
    await owner.prove()
    assert [s[:2] for s in await _seen(owner)] == [("again.mp4", 5)]


async def test_hiding_it_and_uploading_the_clip_again_is_a_way_on(
    owner: Owner  # noqa: F811
) -> None:
    await owner.ready()
    old = (await _ids(owner))["demo"]
    await record.propose_points(owner.pool, old, [{**CLEAN, "evidence": TOKEN}])
    await owner.ok("DELETE", f"/files/{old}")
    await owner.checked("demo", "hidden.mp4", mp4(end=b"\0\0\0\x08free"))
    await owner.prove()
    assert "partner_says_not_real" not in await _sent(owner)


async def test_the_partners_word_counts_for_one_place_of_one_file_and_can_be_taken_back(
    owner: Owner  # noqa: F811
) -> None:
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    other = await owner.checked("demo", "second.mp4", mp4(end=b"\0\0\0\x08free"))
    await owner.prove()
    for clip, times in ((demo, (5, 6)), (other, (5,))):
        await _answers(owner, "demo", clip, moments=[
            {"start_s": t, "end_s": None, "what": "", "on_screen": TOKEN} for t in times])
    for left in (2, 1):
        await _say(owner, 2 - left)
        assert [s[-1] for s in await _seen(owner)].count(False) == left
        assert (await _approve(owner))[0] == 409
    shown = await _say(owner, 2)
    assert (await _approve(owner))[0] == 200
    assert shown["manifest"]["not_real"][0] == {
        "file_id": demo, "start_s": 5, "page": None, "kinds": ["databricks_pat"]}
    # Another kind at a place that was answered was not what they looked at
    await _answers(owner, "demo", demo, moments=[
        {"start_s": 5.9, "end_s": None, "what": SECRETS["github_token"], "on_screen": ""}])
    assert (await _seen(owner))[0][3:] == ("a Databricks token and a GitHub token", False)
    assert (await _approve(owner))[0] == 409
    # The word goes into the next check with the clip, and it can be taken back there
    await _say(owner, 0)
    await owner.ok("POST", "/cycles")
    await owner.done()
    assert [s[-1] for s in await _seen(owner)] == [True] * 3
    for nth in range(3):
        view = await _say(owner, nth, not_real=False)
    assert view["manifest"]["not_real"] is None
    assert [s[-1] for s in await _seen(owner)] == [False] * 3


async def test_a_word_about_what_is_no_longer_found_can_still_be_taken_back(
    owner: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """An update can know a kind better. The package still says what the partner said."""
    await owner.ready()
    await _answers(owner, "demo", (await _ids(owner))["demo"], moments=[
        {"start_s": 12, "end_s": None, "what": "", "on_screen": TOKEN}])
    await _say(owner)
    monkeypatch.setattr(package, "kinds_in", lambda _: [])
    assert [s[1:] for s in await _seen(owner)] == [(12, None, "a Databricks token", True)]
    await _say(owner, not_real=False)
    assert await _seen(owner) == []


async def test_only_what_was_shown_can_be_answered(owner: Owner) -> None:  # noqa: F811
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    await _answers(owner, "demo", demo, moments=[
        {"start_s": 5, "end_s": None, "what": "", "on_screen": TOKEN}])
    good = {"file_id": demo, "start_s": 5, "page": None, "kinds": ["databricks_pat"],
            "not_real": True}
    for change, answer in (
        ({"start_s": 6}, (404, "not_found")), ({"page": 5}, (404, "not_found")),
        ({"file_id": "nope"}, (404, "not_found")),
        ({"kinds": ["github_token"]}, (404, "not_found")),
        ({"file_id": "a\x00"}, (404, "not_found")), ({"kinds": []}, (422, "invalid_request")),
        ({"start_s": 2**40}, (422, "invalid_request")),
    ):
        assert await owner.refused("PUT", "/package/seen-secret", json=good | change) == answer
    await owner.ok("PUT", "/package/seen-secret", good)
    await owner.ok("PUT", "/package/seen-secret", good)  # twice is once
    assert len((await _sent(owner))["partner_says_not_real"]) == 1
    assert (await owner.ok("GET", "/package"))["seen_secrets"] is None  # nothing is asked any more
    assert await owner.refused("PUT", "/package/seen-secret", json=good) == (409, "no_open_cycle")


async def test_an_approval_from_before_this_is_kept_and_stopped_at_sending(
    owner: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The update takes back no approval. The page names the clip at once, and sending refuses."""
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    await record.propose_points(owner.pool, demo, [{**CLEAN, "evidence": TOKEN}])
    point = (await owner.ok("GET", ""))["points"][0]
    await owner.ok("PUT", f"/points/{point['point_id']}", {"state": "confirmed"})
    await owner.prove()
    with monkeypatch.context() as before:
        before.setattr(package, "refuse_seen", lambda *_: None)
        assert (await _approve(owner))[0] == 200
    view = await owner.ok("GET", "/package")
    assert (view["state"], view["approval_ended"]) == ("approved", None)
    # The page, the list and the chat agent say the same, and not "send it"
    async with owner.pool.connection() as conn:
        state = await agent_state.read_state(
            conn, owner=OWNER, settings=owner.app.state.settings, running=True)
    (card,) = (await owner.client.get("/api/validations")).json()["validations"]
    page = await owner.ok("GET", "")
    assert state.told is not None and state.told["may_be_sent"] is False
    words = {page["next_step"]["text"], card["next_step"]["text"], state.told["next_step"]["what"]}
    assert (len(words), page["stage"], card["stage"], state.told["stage"]) == (1, *["review"] * 3)
    assert words.pop().startswith("One of your files seems to show a password or a token.")
    assert [s["start_s"] for s in view["seen_secrets"]] == [12]
    reply = await owner.call("POST", "/package/send")
    assert reply.json()["detail"]["code"] == "secret_found"
    assert owner.files_api.within(OUTBOX) == {}
    # The partner's word is new in the package, so that is what they approve again
    view = await _say(owner)
    assert (view["state"], view["approval_ended"]["changes"]) == (
        "draft", [{"field": "partner_says_not_real", "by_update": False, "hides_secret": False}])
    await _sent(owner)


async def test_an_approval_that_ends_because_the_app_now_hides_a_token_says_so(
    owner: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The reader's words had a token that an older version did not know."""
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    secret = SECRETS["labelled_token"]
    await record.propose_points(owner.pool, demo, [{**CLEAN, "what": f"Shows {secret}"}])
    point = (await owner.ok("GET", ""))["points"][0]
    await owner.ok("PUT", f"/points/{point['point_id']}", {"state": "confirmed"})
    await owner.prove()
    with monkeypatch.context() as before:
        old = tuple(s for s in file_checks.SECRET_SHAPES if s[0] != "labelled_token")
        before.setattr(file_checks, "SECRET_SHAPES", old)
        assert (await _approve(owner))[0] == 200
    view = await owner.ok("GET", "/package")
    assert view["approval_ended"]["changes"] == [
        {"field": "points", "by_update": True, "hides_secret": True}]
    # Something else in the same part is not called that
    await owner.ok("PUT", f"/points/{point['point_id']}", {"state": "confirmed", "title": "Mine"})
    await owner.done()
    (change,) = (await owner.ok("GET", "/package"))["approval_ended"]["changes"]
    assert (change["by_update"], change["hides_secret"]) == (False, False)


async def test_the_audit_says_which_way_it_was_answered_and_never_what_was_seen(
    owner: Owner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    await _answers(owner, "demo", demo, moments=[
        {"start_s": 5, "end_s": None, "what": "", "on_screen": TOKEN}])
    told: list[Any] = []
    monkeypatch.setattr(validations, "emit_security_audit",
                        lambda event, **given: told.append((event, given["details"])))
    await _say(owner)
    await _say(owner, not_real=False)
    assert told == [("validation_seen_secret_answered", {
        "validation_id": owner.vid, "file_id": demo, "answer": answer,
    }) for answer in ("not_real", "taken_back")]


async def test_the_page_for_databricks_says_that_it_is_the_partners_word(
    owner: Owner  # noqa: F811
) -> None:
    await owner.ready()
    paper = await owner.checked("other", "setup.pdf", pdf())
    demo = (await _ids(owner))["demo"]
    await _answers(owner, "document", paper, labels=[TOKEN], page=3)
    await _answers(owner, "demo", demo, moments=[
        {"start_s": 70 + n, "end_s": None, "what": "", "on_screen": TOKEN} for n in range(5)])
    title = "Looks like a password or a token"
    assert title not in [r["title"] for r in (await owner.ok("GET", "/package"))["summary"]]
    for nth in range(6):
        view = await _say(owner, nth)
    (row,) = [r for r in view["summary"] if r["title"] == title]
    line, fold = row["lines"]
    said = "".join(p["text"] for p in line["parts"])
    assert said.startswith(
        "6. The app saw these in the files. The partner says that it is not a real one: demo.mp4 at"
        " 1:10, like a Databricks token; demo.mp4 at 1:11")
    assert (fold["fold"], len(fold["under"])) == ("and 2 more", 2)
    assert "".join(p["text"] for p in fold["under"][1]) == (
        "setup.pdf on or near page 3, like a Databricks token")
    assert title in view["pages"][0]["html"] and TOKEN not in view["pages"][0]["html"]


def test_the_page_has_words_for_every_kind() -> None:
    """Its own, because they are on approved pages. A new kind needs a new layout only if the words
    of an old one change."""
    assert readable._LOOKS == file_checks.SECRET_WORDS
