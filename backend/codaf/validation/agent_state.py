"""Where the owner's validations stand, as the agent is told it (#380).

``read_state`` is the only door to the database the agent has here. It runs in a READ ONLY
transaction, so nothing the agent calls can change the record, whatever a later change gets wrong.
The stage and the next step come from ``api/validations.py``, as on the screens.

What a partner, a file or a model wrote is wrapped as ``{"untrusted": ...}`` and shortened.
Everything else is this app's own words, or a value the database or the checklist limits.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Final, NamedTuple
from urllib.parse import quote, urlencode

import psycopg

from codaf.api.validations import (
    _package_approved,
    has_open_place,
    sent_path,
    stage_and_next_step,
)
from codaf.db.pool import DbTarget, acquire_connection
from codaf.security.untrusted_text import clip
from codaf.validation import compared, record
from codaf.validation.checklist import TRACKS
from codaf.validation.file_checks import without_secrets
from codaf.validation.record import RecordError, Row, Snapshot

MAX_STATE_BYTES = 7000  # as JSON in ASCII, so that a tool result (8 KiB) is never cut
MAX_NAME_CHARS = 80
MAX_OTHERS = 5
MAX_ROWS = 10
MAX_FILES = 3  # that speak against one item
_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_ENDED = ("done", "failed")

NO_RUNNER = (
    "Background checks are not running in this app right now, so nothing that waits for the app "
    "will finish by itself."
)
_TYPES: Final[dict[str, str]] = {
    "connected_isv": "Connected product",
    "built_on": "Built on Databricks",
    "delta_sharing": "Data sharing",
    "mcpm": "MCP server",
}
assert set(_TYPES) == set(TRACKS)
# What the partner is measured against (#449), as the screens say it in
# ``frontend/src/validation/framework.ts``: change both. It is true for the type by Databricks'
# public review page, and it never says that a checklist covers the whole framework.
FRAMEWORK_PAGE = "https://isvpartners.databricks.com/docs/intro/intro"
REVIEWS_PAGE = "https://isvpartners.databricks.com/docs/intro/partner-well-architected-reviews"
_REVIEWED_AGAINST: Final[dict[str | None, str]] = {
    "connected_isv": (
        "Databricks reviews your product against the Partner Well Architected Framework (PWAF), so"
        " your product should follow it. This checklist covers the main public requirements for"
        " connected products, not the whole framework. Databricks makes the decision."
    ),
    "built_on": (
        "Databricks reviews your product against the Partner Well Architected Framework (PWAF), so"
        " your product should follow it. This checklist covers the main public requirements for"
        " products built on Databricks, not the whole framework. Databricks makes the decision."
    ),
    "mcpm": (
        "Databricks reviews your MCP server against the Partner Well Architected Framework (PWAF),"
        " so your MCP server should follow it. This checklist covers the main public requirements"
        " for MCP servers in the Marketplace, not the whole framework. Databricks makes the"
        " decision."
    ),
    "delta_sharing": (
        "Databricks tests your share before you can list it in the Marketplace. That test is part"
        " of its reviews against the Partner Well Architected Framework (PWAF), so your share"
        " should follow it. If sharing is built into your product, your product should too. This"
        " checklist covers the main public steps for data sharing, not the whole framework."
        " Databricks makes the decision."
    ),
    None: (
        "Databricks reviews what partners build against the Partner Well Architected Framework"
        " (PWAF), so yours should follow it. Each partner type has a checklist here. It covers the"
        " main public requirements, not the whole framework. Databricks makes the decision."
    ),
}
assert set(_REVIEWED_AGAINST) == {*TRACKS, None}
_WORK: Final[dict[str, str]] = {
    "check_file": "checking a file",
    "read_demo": "reading the demo",
    "propose_track": "working out the partner type",
    "match_evidence": "comparing a file with the checklist",
    "read_diagram": "reading the diagram",
    "repo_review": "reading the code",
    "log_check": "looking for the product's traffic in the logs",
}
# As the screens say it. None of these may read as a verdict.
_STATUS: Final[dict[str, str]] = {
    "failed": "the evidence speaks against it",
    "conflict": "the evidence disagrees",
    "open": "nothing shown yet",
    "unclear": "looked for and not found",
    "shown": "seen, but it needs another kind of proof",
    "partly": "partly shown",
    "claimed": "only claimed",
}
# In place of the first two, while nobody said whether the item applies at all (#455)
_MAY_NOT_APPLY = "may not apply, so nothing counts against it yet"
_ANSWERS = {"supports": "shown", "contradicts": "spoken_against", "not_found": "not_found"}
_ALERTS: Final[dict[str, str]] = {
    "renewal_started": (
        "The yearly check has started. It needs the recording and the diagram again."
    ),
    "no_longer_compliant": "Something shown before no longer holds.",
    "needs_new_evidence": "This needs newer evidence.",
    "lapsed": "It is time for the yearly check.",
}


def reviewed_against(track: str | None) -> dict[str, str]:
    return {
        "what": _REVIEWED_AGAINST[track], "page": FRAMEWORK_PAGE,
        "how_databricks_reviews": REVIEWS_PAGE,
    }


class State(NamedTuple):
    told: dict[str, Any] | None  # None: the owner has no validation
    finished: frozenset[str]  # the ended rows that are no news any more once this is answered


def untrusted(text: Any, limit: int = MAX_NAME_CHARS) -> dict[str, str]:
    return {"untrusted": clip(str(text), limit)}


def screen_link(app_host: str, validation_id: str = "") -> str | None:
    """The address of a screen of this app, or None where the chat could not open it (no https)."""
    if not app_host or app_host in ("localhost", "127.0.0.1"):
        return None
    return f"https://{app_host}/#validations{f'/{quote(validation_id)}' if validation_id else ''}"


def new_link(app_host: str, product: str, track: str | None) -> str | None:
    start = screen_link(app_host, "new")
    filled = {"product": product, **({"type": track} if track else {})}
    return f"{start}?{urlencode(filled)}" if start else None


async def read_state(
    db: DbTarget,
    *,
    owner: str,
    settings: Any,
    running: bool,
    validation_id: str | None = None,
    told_before: frozenset[str] | None = None,
    first_talk: dict[str, Any] | None = None,
) -> State:
    """The validation with ``validation_id``, else the open one that something happened in last,
    and one line about each of a few others.

    ``running``: this app has a runner. ``told_before``: the ``finished`` of the turns that were
    answered. None after a restart: then the time of the newest stored turn decides.
    ``first_talk``: where the talk about this product stands (``interview_tool.told``).
    """
    async with acquire_connection(db) as conn, conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        found = await record.list_validations(conn, owner=owner)
        since = await _newest_turn(conn, owner) if found and told_before is None else None
        if validation_id is None:
            main = max(found, key=lambda now: (now.is_open, _touched(now)), default=None)
        else:
            main = next((n for n in found if n.validation["validation_id"] == validation_id), None)
            if main is None or not _ID.fullmatch(validation_id):
                raise RecordError("not_found")
        if main is None:
            return State(None, frozenset())
        others = sorted((n for n in found if n is not main), key=_touched, reverse=True)
        shown = [
            (now, await _is_approved(conn, now, owner, settings))
            for now in (main, *others[:MAX_OTHERS])
        ]
    def is_news(now: Snapshot, work: Row) -> bool:
        if work["state"] not in _ENDED:
            return False
        # What failed for a removed file or an older source asks nothing of the owner
        if work["state"] == "failed" and not compared.still_counts(
            now, work["kind"], work["input"]
        ):
            return False
        if told_before is not None:
            return work["work_id"] not in told_before
        return since is None or work["updated_at"] > since

    host = str(getattr(settings, "app_host", "") or "")
    told = _in_full(*shown[0], running=running, host=host, is_news=is_news)
    told["other_validations"] = [
        {
            **_in_short(now, approved, running=running, host=host),
            "finished_not_told_yet": sum(is_news(now, w) for w in now.work),
        }
        for now, approved in shown[1:]
    ]
    if len(others) > MAX_OTHERS:
        told["other_validations_not_listed"] = len(others) - MAX_OTHERS
    if first_talk is not None:
        told["first_talk"] = first_talk
    told = _fit(told)
    # A row that is only counted, or that did not fit, stays news
    listed = _newest(main, is_news)[: len(told["finished_since_last_message"])]
    return State(told, frozenset(
        w["work_id"] for now in found for w in now.work
        if w["state"] in _ENDED and (w in listed or not is_news(now, w))
    ))


async def _newest_turn(conn: psycopg.AsyncConnection, owner: str) -> datetime | None:
    """When the chat last answered, less five minutes: a turn is stored when it ends, and what
    finished while it ran was not in it. Saying something twice is better than never."""
    cur = await conn.execute(
        "SELECT MAX(created_at) - INTERVAL '5 minutes' FROM codaf.turns WHERE launched_by = %s",
        (owner,),
    )
    row = await cur.fetchone()
    return row[0] if row else None


async def _is_approved(
    conn: psycopg.AsyncConnection, now: Snapshot, owner: str, settings: Any
) -> bool:
    if now.package is None or now.package["state"] != "approved":
        return False
    # An approval covers what each observation cites, which the list leaves out
    whole = await record.get_validation(conn, now.validation["validation_id"], owner=owner)
    request: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))
    return await _package_approved(conn, whole, request)


def _touched(now: Snapshot) -> datetime:
    said = now.validation
    times = [
        said["created_at"], said["track_confirmed_at"], said["expectations_confirmed_at"],
        now.cycle["started_at"], now.cycle["sent_at"],
        *(w["updated_at"] for w in now.work),
        *(f["received_at"] for f in now.files),
        *(o["observed_at"] for o in now.observations),
    ]
    return max(t for t in times if t is not None)


def _in_short(now: Snapshot, approved: bool, *, running: bool, host: str) -> dict[str, Any]:
    stage, step = stage_and_next_step(now, package_approved=approved)
    said = now.validation
    text = step.text
    if step.who == "app" and not running:
        text = f"Nothing to do, and nothing is running. {NO_RUNNER} Restarting the app may help."
    return {
        "validation_id": said["validation_id"],
        "product": untrusted(said["product_name"]),
        "partner_type": _TYPES.get(said["track"] or "", "not confirmed yet"),
        # "send" would read as if Databricks had it
        "stage": stage if now.is_open else "in the owner's outbox",
        "next_step": {
            # The owner said that they told Databricks. A model reads that name as "they have it"
            "who": "nobody" if step.who == "databricks" else step.who,
            "what": text, "item_id": step.item_id,
        },
        "screen": screen_link(host, said["validation_id"]),
    }


def _in_full(
    now: Snapshot, approved: bool, *, running: bool, host: str, is_news: Any
) -> dict[str, Any]:
    said = now.validation
    files = {f["file_id"]: f for f in now.files}
    proven, counted = now.progress
    work = compared.live_rows(now)
    told = {
        **_in_short(now, approved, running=running, host=host),
        "partner": untrusted(said["partner_name"]),
        "reviewed_against": reviewed_against(said["track"]),
        "finished_since_last_message": [_ended(w, now, files) for w in _newest(now, is_news)],
        "running": [
            _work(w, files) for w in work
            if running and w["state"] in ("ready", "running")
        ],
        "waiting": [
            {**_work(w, files), "why": _why(w)} for w in work if w["state"] == "waiting"
        ],
        "not_started": [
            _work(w, files) for w in work
            if not running and w["state"] in ("ready", "running")
        ],
        "did_not_finish": [
            {**_work(w, files), "why": _failure(w)}
            for w in compared.newest_rows(now) if w["state"] == "failed"
        ],
        "alerts": [
            {"what": _ALERTS.get(a["kind"], ""), "item_id": a["item_id"]} for a in now.alerts
        ],
        "score": (
            f"{now.score.total} of 100. It shows how much evidence is here and decides nothing."
        ),
        "score_shown": now.score.shown,
        "score_by_word": now.score.by_word,
        "items_with_evidence": f"{proven} of {counted}",
        "items_to_work_on": list(_items(now)),
        # They all count, and none needs an answer (#567). So never "proposed", which asks for one
        "points_in_the_demo": {
            said: sum(p["state"] == state for p in now.points)
            for said, state in (("seen_and_need_no_answer", "proposed"), ("confirmed", "confirmed"))
        },
        "files": [
            {
                "name": untrusted(f["name"]), "kind": f["kind"], "state": f["state"],
                **({"refused_because": f["reject_code"]} if f["state"] == "rejected" else {}),
            }
            for f in reversed(now.files) if f["state"] != "removed"  # the newest first
        ],
        "questions_copied_from_databricks": list(_questions(now)),
        "questions_open": sum(q["answer"] is None for q in now.questions),
        "may_be_sent": now.can_send and now.is_open and not has_open_place(now),
        "package": _package(now),
    }
    if said["proposed_track"] and not said["track"]:
        told["suggested_partner_type"] = {
            "type": _TYPES.get(said["proposed_track"], ""),
            "reason": untrusted(
                # Before it is cut: half a token is not known as one
                without_secrets(said["proposed_track_reason"]) or "", 200),
        }
    if claims := sum(r.status == "claimed" for r in now.results):
        told["items_only_claimed"] = (
            f"{claims}. They earn half the points. The partner engineer goes through them with the"
            " partner."
        )
    if not running:
        told["background_checks"] = NO_RUNNER
    return told


def _package(now: Snapshot) -> str:
    if now.is_open:
        before = now.cycle["last_sent"]
        return "Not sent yet." if before is None else (
            f"The package of this check is not sent yet. The one of check {before} went to the"
            " owner's own outbox volume. The screen downloads only a package of the newest check,"
            " so there is nothing to download until this one is sent."
        )
    path = sent_path(now)
    told = now.cycle["told_at"]
    return (
        f"{f'It is at {path}' if path else 'It is'} in the owner's own outbox volume. Nothing tells"
        " Databricks by itself, and PartyFact cannot see if Databricks has it."
        + (f" The owner said on {told:%Y-%m-%d} that they told Databricks." if told else "")
        + " If Databricks asks for something, the owner copies it in on that screen, and a new"
        " check opens for it."
    )


def _questions(now: Snapshot) -> Iterator[dict[str, Any]]:
    """The open ones first: what is left out is cut from the end."""
    for q in sorted(now.questions, key=lambda q: q["answer"] is not None)[:MAX_ROWS]:
        yield {
            "answered": q["answer"] is not None,
            "item_id": q["item_id"],
            "pasted_by_the_owner": untrusted(q["words"], 400),
        }


def _newest(now: Snapshot, is_news: Any) -> list[Row]:
    news = [w for w in now.work if is_news(now, w)]
    return sorted(news, key=lambda w: w["updated_at"], reverse=True)[:MAX_ROWS]


def _work(work: Row, files: Mapping[str, Row]) -> dict[str, Any]:
    file = files.get(work["input"].get("file_id") or "")
    return {
        "what": _WORK.get(work["kind"], "a check"),
        **({"file": untrusted(file["name"])} if file else {}),
    }


def _ended(work: Row, now: Snapshot, files: Mapping[str, Row]) -> dict[str, Any]:
    told = _work(work, files)
    if work["state"] == "failed":
        return {**told, "result": "did not finish"}
    file = files.get(work["input"].get("file_id") or "")
    if work["kind"] == "check_file" and file:
        return {**told, "result": "refused" if file["state"] == "rejected" else "can be opened"}
    answers = [o["observation"] for o in now.observations if o["work_id"] == work["work_id"]]
    counts = {name: answers.count(a) for a, name in _ANSWERS.items() if a in answers}
    return {**told, "result": "finished", **({"checklist_items": counts} if counts else {})}


def _why(work: Row) -> str:
    if work["waiting_for"] == "owner":
        return "It needs a new sign-in. Reloading the page is enough."
    if work["error_code"] in compared.NO_WAREHOUSE:
        return (
            "No SQL warehouse is running, so the logs were not searched. The owner can start one."
        )
    again = f"It looks again by itself at {work['due_at']:%Y-%m-%d %H:%M} UTC."
    if work["kind"] == "log_check" and not work["retries"]:
        return f"There is nothing in the logs yet, and they can be hours late. {again}"
    return f"A service did not answer. {again}"


def _failure(work: Row) -> str:
    if work["error_code"] == "needs_grant":
        return "It has no access to something it must read. An admin may have to grant it."
    if work["error_code"] in compared.NO_WAREHOUSE:
        return (
            "No SQL warehouse was running, so the logs were not searched. The owner can start one"
            " and check again, or go on without it."
        )
    return "It ended with an error. The owner can check again, or go on without it."


def _against(now: Snapshot) -> dict[str, dict[str, Any]]:
    """By item, what speaks against it now: the same story as the way out on the screen. With the
    names of the files, or the agent takes back which one it was as soon as it is asked."""
    found: dict[str, dict[str, Any]] = {}
    for o in compared.counting(now):
        if o["observation"] != "contradicts":
            continue
        file = compared.file_of(now, o)
        said = found.setdefault(o["item_id"], {})
        if file is not None:
            said.setdefault("files", []).append(untrusted(file["name"]))
        elif o["source"] in ("repo", "log"):
            said.setdefault("also", []).append(
                "the code in the repository" if o["source"] == "repo" else "the logs"
            )
    for said in found.values():
        if len(said.get("files", ())) > MAX_FILES:
            said["more_files"] = len(said["files"]) - MAX_FILES
            del said["files"][MAX_FILES:]
    return found


def _items(now: Snapshot) -> Iterator[dict[str, Any]]:
    """What stops or lowers the evidence, worst and must-pass first."""
    order = list(_STATUS)
    questions = {f.id: f.question for f in now.checklist.facts} if now.checklist else {}
    against = _against(now)
    for r in sorted(
        (r for r in now.results if r.status in _STATUS),
        key=lambda r: (r.status not in ("failed", "conflict"), not r.item.must_pass,
                       order.index(r.status)),
    )[:MAX_ROWS]:
        yield {
            "item_id": r.item.id, "title": r.item.title, "must_pass": r.item.must_pass,
            "now": _MAY_NOT_APPLY if r.unanswered and r.status in ("failed", "conflict")
            else _STATUS[r.status],
            **({"against": against[r.item.id]} if r.item.id in against else {}),
            "ask": r.item.ask, "guidance": r.item.source_url,
            **({"applies_only_if_the_owner_says_yes_to": questions[r.unanswered[0]]}
               if r.unanswered else {}),
        }


def _size(value: Any) -> int:
    return len(json.dumps(value))


def _fit(told: dict[str, Any]) -> dict[str, Any]:
    """Shorten the largest list until everything fits, and say so."""
    left_out = 0
    while _size(told) > MAX_STATE_BYTES:
        lists = [v for v in told.values() if isinstance(v, list) and v]
        if not lists:
            break
        max(lists, key=_size).pop()
        left_out += 1
        told["lines_left_out"] = left_out
    return told
