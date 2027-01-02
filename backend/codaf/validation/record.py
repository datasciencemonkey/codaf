"""The validation record: every read and write of the ``codaf.validation*`` tables.

Each function takes the app's pool, or a connection when the caller already holds a transaction
(the runner's fenced one), and does its whole change in one transaction. Background work is created
only by ``create_work_for``, in the transaction of the event that calls for it, so a caller wakes
the runner after the function returns. Every write first locks its validation's row, so the owner's
requests and the runner take turns.

A function for a request takes the ``owner`` making it, and answers ``not_found`` for anything that
is not theirs, exactly as for something that does not exist. The functions in ``RUNNER_ONLY``, at
the end of the file, check no owner: never call one with an id that came from a request.
"""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import math
import re
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final, Literal

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from codaf.db.pool import DbTarget, acquire_connection
from codaf.github.public_repo import repo_slug
from codaf.validation import compared, plan_number
from codaf.validation.checklist import Checklist, Item, current_version, load_checklist, load_ref
from codaf.validation.compared import FILE_SOURCE as FILE_SOURCE
from codaf.validation.file_checks import CLIP_ENDINGS, MAX_DEMO_SECONDS, kinds_in
from codaf.validation.status import (
    Basis,
    ItemResult,
    Observation,
    Score,
    can_send,
    counting,
    evaluate,
    score,
)
from codaf.validation.unseen_words import HEADINGS, PLAIN_WORDS

Row = dict[str, Any]
Event = Literal[
    "file_received", "file_checked", "file_removed", "points_confirmed", "expectations_confirmed",
    "track_confirmed", "source_set", "user_agent_set", "cycle_copied", "cycle_ended", "check",
    "items_count_again",
]
AlertKind = Literal["renewal_started", "no_longer_compliant", "needs_new_evidence", "lapsed"]
EVIDENCE_KINDS = ("match_evidence", "read_diagram", "repo_review", "log_check")
RUNNER_ONLY = frozenset({
    "open_renewal", "mark_file_checked", "clip_has_sound", "mark_file_rejected", "propose_points",
    "add_observation",
    "store_proposed_track", "resolve_commit", "raise_alert", "create_work_for",
})
# In place of an owner. Not None, so a request that lost its owner is refused, not let through.
_RUNNER: Final = object()
MAX_QUESTIONS = 20  # copied in from Databricks, for one check
LOCK_SECONDS = 10.0  # how long a request waits for another change to the same validation
_FILE_PATH_RE = re.compile(r"(/Volumes/[^/]+/[^/]+/[^/]+)((?:/(?!\.{1,2}(?:/|$))[A-Za-z0-9._-]+)+)")
_VOLUME_RE = re.compile(r"/Volumes/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+)")


class RecordError(Exception):
    """A change the record refuses. ``code`` is stable; the API turns it into its answer."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One validation as it stands: its newest cycle, and what the evidence adds up to."""

    validation: Row
    cycle: Row
    checklist: Checklist | None  # None until the track is confirmed
    checklist_sha256: str | None  # of the file as it is now
    checklist_changed: bool  # the file is not the one this cycle started with
    facts: dict[str, Row]
    files: list[Row]
    points: list[Row]
    observations: list[Row]
    work: list[Row]
    alerts: list[Row]  # raised and not seen yet
    package: Row | None  # the newest one approved in this cycle, without its manifest
    basis: Basis
    results: list[ItemResult]
    score: Score
    can_send: bool
    stops: list[str]
    # The answers of the checks before this one, wherever one of them spoke against an item, with
    # the check and the file each is about (``compared.no_longer_counts``)
    earlier: Sequence[Row] = ()
    # What the partner copied in from Databricks for this check to answer, oldest first (#451)
    questions: Sequence[Row] = ()
    # Where the partner says that what looks like a token in a file is not a real one (#510)
    not_real: Sequence[Row] = ()
    # Earlier descriptions (``sha256``), and what a judge said of changes from each (#514)
    wordings: Sequence[Row] = ()
    # What readers wrote about its files, in any check (``_texts_read``), while this one is open
    read_in_files: Sequence[Row] = ()

    @property
    def is_open(self) -> bool:
        return self.cycle["sent_at"] is None and self.cycle["closed_at"] is None

    @property
    def brought_along(self) -> list[Row]:
        """The answers that count now and that an earlier check gave. Not the partner's words, and
        not about an item that does not apply: nobody asks about that one again."""
        out = {r.item.id for r in self.results if r.status == "not_applicable"}
        return [o for o in compared.counting(self) if o["evidence"].get("from_check")
                and o["source"] != "partner" and o["item_id"] not in out]

    @property
    def never_looked_at(self) -> list[Row]:
        """Of ``brought_along``, those that this check did not even try to look at again. One that
        it tried in vain is as if the check had started from nothing: the package says so. But if
        no look at all succeeded, there is nothing newer than what was brought along (#507). With
        no code named, there is none to look at, so what older code said is not late (#560)."""
        out = {r.item.id for r in self.results if r.status == "not_applicable"}
        if not any(o["source"] != "partner" and not o["evidence"].get("from_check")
                   and o["item_id"] not in out for o in compared.counting(self)):
            return self.brought_along
        tried = compared.tried_in_vain(self)
        return [o for o in self.brought_along if (
            o["item_id"], o["source"],
            o["subject"] if o["source"] in FILE_SOURCE.values() else None) not in tried
            and (o["source"] != "repo" or self.basis.code is not None)]

    @property
    def progress(self) -> tuple[int, int]:
        """Items verified, of those that count toward the score."""
        counted = [
            r.status for r in self.results
            if r.item.proof and r.status not in ("not_applicable", "databricks")
        ]
        return counted.count("verified"), len(counted)

    @property
    def demo_seconds_left(self) -> float:
        """How much longer the clips may get. Also 0 when they are over the limit already."""
        used = sum(f["duration_s"] or 0 for f in self.files if f["state"] == "checked")
        return max(MAX_DEMO_SECONDS - used, 0.0)

    @property
    def comparison(self) -> tuple[int, int] | None:
        """Checklist items that were compared with the evidence, of those that are to be. None when
        nothing is being compared. Worked out from the answers, so nobody has to write it."""
        items = {r.item.id for r in self.results if r.status != "not_applicable"}
        planned, owed = set(), set()
        for w in self.work:
            given = w["input"]
            if w["kind"] not in EVIDENCE_KINDS or w["state"] in ("failed", "cancelled"):
                continue
            if not compared.still_counts(self, w["kind"], given):
                continue
            # Logs that have no rows yet can take a day, and hold nothing up
            if tries_again_at(w) is not None and not w["error_code"]:
                continue
            planned |= items.intersection(given.get("item_ids") or ())
            if w["state"] != "done":
                owed |= set(compared.owed(self, w["kind"], given, w.get("work_id")))
        return (len(planned) - len(owed), len(planned)) if owed else None


def tries_again_at(work: Row) -> datetime | None:
    """When a paused row goes on by itself. With an ``error_code`` it hit a temporary problem;
    without one there was nothing to read yet. None when it is not paused, or waits for its owner.
    """
    if work["state"] == "waiting" and work.get("waiting_for") == "time":
        return work.get("due_at")
    return None


# --- Plumbing ---------------------------------------------------------------------------------


@contextlib.asynccontextmanager
async def _tx(db: DbTarget) -> AsyncIterator[psycopg.AsyncConnection]:
    async with acquire_connection(db) as conn, conn.transaction():
        yield conn


async def _all(conn: psycopg.AsyncConnection, query: str, *args: Any) -> list[Row]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(query, args)  # type: ignore[arg-type]
        return await cur.fetchall()


async def _one(conn: psycopg.AsyncConnection, query: str, *args: Any) -> Row | None:
    rows = await _all(conn, query, *args)
    return rows[0] if rows else None


async def _insert(conn: psycopg.AsyncConnection, table: str, owner: Row | None, **row: Any) -> None:
    """Insert one row, with the ownership columns of ``owner`` (its validation)."""
    if owner is not None:
        row |= {k: owner[k] for k in ("team_id", "launched_by", "factory_id")}
    await conn.execute(
        sql.SQL("INSERT INTO codaf.{} ({}) VALUES ({})").format(
            sql.Identifier(table),
            sql.SQL(", ").join(map(sql.Identifier, row)),
            sql.SQL(", ").join(sql.Placeholder() * len(row)),
        ),
        tuple(row.values()),
    )


def _new_id() -> str:
    return uuid.uuid4().hex


def _text(field: str, value: str, limit: int) -> str:
    """The trimmed text, or ``<field>_empty``, ``_too_long`` or ``_invalid`` (Postgres takes no NUL
    and no lone surrogate)."""
    text = value.strip()
    if not text:
        raise RecordError(f"{field}_empty")
    if len(text) > limit:
        raise RecordError(f"{field}_too_long")
    if "\x00" in text or any("\ud800" <= c <= "\udfff" for c in text):
        raise RecordError(f"{field}_invalid")
    return text


async def _lock(conn: psycopg.AsyncConnection, validation_id: str, owner: object) -> Row:
    """The owner's validation, locked; any validation for ``_RUNNER``."""
    unscoped = owner is _RUNNER
    row = await _one(
        conn,
        "SELECT * FROM codaf.live_validations WHERE validation_id = %s"
        " AND (%s OR launched_by = %s) FOR NO KEY UPDATE",
        validation_id, unscoped, None if unscoped else owner,
    )
    if row is None:
        raise RecordError("not_found")
    return row


async def _lock_open(
    conn: psycopg.AsyncConnection, validation_id: str, owner: str
) -> tuple[Row, Row]:
    """The owner's validation, locked, and its open cycle."""
    validation = await _lock(conn, validation_id, owner)
    cycle = await _one(
        conn,
        "SELECT * FROM codaf.validation_cycles"
        " WHERE validation_id = %s AND sent_at IS NULL AND closed_at IS NULL",
        validation_id,
    )
    if cycle is None:
        raise RecordError("no_open_cycle")
    return validation, cycle


async def _lock_cycle(
    conn: psycopg.AsyncConnection, cycle_id: str, owner: object
) -> tuple[Row, Row]:
    """A cycle, open or not, and its validation, locked."""
    query = "SELECT * FROM codaf.validation_cycles WHERE cycle_id = %s"
    found = await _one(conn, query, cycle_id)
    if found is None:
        raise RecordError("not_found")
    validation = await _lock(conn, found["validation_id"], owner)
    cycle = await _one(conn, query, cycle_id)
    assert cycle is not None
    return validation, cycle


async def _lock_file(conn: psycopg.AsyncConnection, file_id: str) -> tuple[Row, Row, Row]:
    """For the runner: a file as it is once its validation is locked, with that and its cycle."""
    query = "SELECT * FROM codaf.validation_files WHERE file_id = %s"
    found = await _one(conn, query, file_id)
    if found is None:
        raise RecordError("not_found")
    validation, cycle = await _lock_cycle(conn, found["cycle_id"], _RUNNER)
    file = await _one(conn, query, file_id)
    assert file is not None
    return validation, cycle, file


# --- Volumes and settings ---------------------------------------------------------------------


def parse_volume(path: str) -> str:
    """``/Volumes/<catalog>/<schema>/<volume>`` in lowercase, or ``bad_volume_path``.

    Unity Catalog names are not case-sensitive, so two spellings of one volume must compare equal.
    """
    match = _VOLUME_RE.fullmatch(path)
    if match is None:
        raise RecordError("bad_volume_path")
    return "/Volumes/" + "/".join(match.groups()).lower()


async def check_volume_roles(
    db: DbTarget, private_volume: str | None, outbox_volume: str | None
) -> None:
    """Refuse volumes that would let a file skip the private volume.

    The two must differ, and neither may ever have had the other's role. A volume gets its role
    before anything is sent to it (``_claim_role``). The file and package rows say it too, for a
    row that an older version of the app wrote. Called whenever the volumes in use are set or used.
    """
    private = parse_volume(private_volume) if private_volume else None
    outbox = parse_volume(outbox_volume) if outbox_volume else None
    if private is not None and private == outbox:
        raise RecordError("same_volume")
    async with acquire_connection(db) as conn:
        used = await _one(
            conn,
            "SELECT EXISTS (SELECT 1 FROM codaf.validation_files"
            " WHERE starts_with(volume_path, %s::text || '/'))"
            " OR EXISTS (SELECT 1 FROM codaf.validation_packages"
            " WHERE starts_with(outbox_path, %s::text || '/'))"
            " OR EXISTS (SELECT 1 FROM codaf.validation_volume_roles"
            " WHERE (volume, role) IN ((%s::text, 'private'), (%s::text, 'outbox'))) AS swapped",
            outbox, private, outbox, private,
        )
    if used is None or used["swapped"]:
        raise RecordError("volume_role_conflict")


async def is_outbox(db: DbTarget, volume: str) -> bool:
    """A package was sent there, or was about to be. Until then ``volumes.check_outbox`` looks at
    what the volume holds: this database may be newer than the volume (#445)."""
    async with acquire_connection(db) as conn:
        return await _one(
            conn, "SELECT 1 AS yes FROM codaf.validation_volume_roles"
            " WHERE volume = %s AND role = 'outbox'", parse_volume(volume),
        ) is not None


async def is_private(db: DbTarget, volume: str) -> bool:
    """An upload went there, or was about to, or the settings already name it for uploads. Until
    then ``volumes.check_private`` looks at what the volume holds (#484)."""
    path = parse_volume(volume)
    async with acquire_connection(db) as conn:
        return await _one(
            conn, "SELECT 1 AS yes FROM codaf.validation_volume_roles"
            " WHERE volume = %s AND role = 'private' UNION ALL"
            " SELECT 1 FROM codaf.validation_settings WHERE id = 1 AND private_volume = %s",
            path, path,
        ) is not None


# LOCK ORDER. A transaction takes the locks it needs from this list, always from the top down:
#   1. the settings row (``_hold_settings``; ``put_settings``)
#   2. the validation's row (``_lock``, and all that call it); never two validations in one go
#   3. a volume's role (``_claim_role``), only while the volume has none yet
# Rows below a validation (its cycles, files, work, packages) come after it. A change that takes
# just one of them, and nothing after it, needs no validation: ``end_package_write``,
# ``mark_alert_seen`` and the runner's claim of one work row. The runner's own fence comes before 1.


async def _claim_role(
    conn: psycopg.AsyncConnection, volume: str, role: Literal["private", "outbox"]
) -> None:
    """Give a volume its role for good. Commit this before the first byte goes there, and hold the
    settings row, so that the volume cannot be saved in the other role meanwhile.

    A role that is there already is only read, never locked: every upload comes through here.
    """
    await conn.execute(
        "INSERT INTO codaf.validation_volume_roles (volume, role) VALUES (%s, %s)"
        " ON CONFLICT (volume) DO NOTHING",
        (volume, role),
    )
    row = await _one(
        conn, "SELECT role FROM codaf.validation_volume_roles WHERE volume = %s", volume
    )
    if row is None or row["role"] != role:
        raise RecordError("volume_role_conflict")


async def _hold_settings(conn: psycopg.AsyncConnection) -> None:
    """The settings cannot change until this transaction ends."""
    await conn.execute("SELECT 1 FROM codaf.validation_settings WHERE id = 1 FOR SHARE")


@contextlib.asynccontextmanager
async def _not_for_long(conn: psycopg.AsyncConnection) -> AsyncIterator[None]:
    """Locks taken in this block are waited for ``LOCK_SECONDS`` each, then it is ``busy``."""
    await conn.execute(
        "SELECT set_config('lock_timeout', %s, true)", (f"{int(LOCK_SECONDS * 1000)}ms",)
    )
    try:
        yield
    except psycopg.errors.LockNotAvailable:
        raise RecordError("busy") from None
    await conn.execute("SELECT set_config('lock_timeout', '0', true)")


async def get_settings(db: DbTarget) -> Row:
    async with acquire_connection(db) as conn:
        row = await _one(conn, "SELECT * FROM codaf.validation_settings WHERE id = 1")
    if row is None:
        raise RecordError("settings_missing")
    return row


async def volumes_in_use(
    db: DbTarget, private_override: str | None, outbox_override: str | None
) -> tuple[str, str]:
    """The private volume and the outbox: the deploy's override if there is one, else the saved
    setting. Both must be set, and neither may ever have had the other's role."""
    settings = await get_settings(db)
    private = private_override or settings["private_volume"]
    outbox = outbox_override or settings["outbox_volume"]
    if not private or not outbox:
        raise RecordError("volumes_not_set")
    await check_volume_roles(db, private, outbox)
    return parse_volume(private), parse_volume(outbox)


async def put_settings(
    db: DbTarget,
    *,
    private_volume: str,
    outbox_volume: str,
    warehouse_id: str | None,
    updated_by: str,
) -> Row:
    private, outbox = parse_volume(private_volume), parse_volume(outbox_volume)
    async with _tx(db) as conn:
        # Waits for an upload that is being recorded (receive_file holds it FOR SHARE)
        await conn.execute("SELECT 1 FROM codaf.validation_settings WHERE id = 1 FOR UPDATE")
        await check_volume_roles(conn, private, outbox)
        await conn.execute(
            "UPDATE codaf.validation_settings SET private_volume = %s, outbox_volume = %s,"
            " warehouse_id = %s, updated_by = %s, updated_at = NOW() WHERE id = 1",
            (private, outbox, warehouse_id, updated_by),
        )
        return await get_settings(conn)


# --- Validations and cycles -------------------------------------------------------------------


async def create_validation(
    db: DbTarget,
    *,
    partner_name: str,
    product_name: str,
    launched_by: str,
    team_id: str = "default",
    factory_id: str | None = None,
) -> str:
    partner_name = _text("partner_name", partner_name, 80)
    product_name = _text("product_name", product_name, 120)
    owner = {"team_id": team_id, "launched_by": launched_by, "factory_id": factory_id}
    validation_id = _new_id()
    try:
        async with _tx(db) as conn:
            await _insert(
                conn, "validations", owner, validation_id=validation_id,
                partner_name=partner_name, product_name=product_name,
            )
            await _insert(
                conn, "validation_cycles", owner, cycle_id=_new_id(),
                validation_id=validation_id, number=1, origin="first",
            )
    except psycopg.errors.UniqueViolation:
        raise RecordError("validation_exists") from None
    return validation_id


async def delete_validation(db: DbTarget, validation_id: str, *, owner: str) -> None:
    """Take the owner's validation off the list and every screen, and end its background work
    (#605). Nothing is removed: its rows and files stay, and only ``list_attempts`` shows it.

    ``validation_sent`` once any check of it was sent. ``package_in_outbox`` while a failed send
    may have left a zip in the outbox (``unsent_packages``): take that back first. A handler that
    is running finds its row cancelled at its next write (``runner.Store``) and stores nothing.
    """
    async with _tx(db) as conn, _not_for_long(conn):
        await _lock(conn, validation_id, owner)
        sent = await _one(
            conn,
            "SELECT EXISTS (SELECT 1 FROM codaf.validation_cycles"
            " WHERE validation_id = %s AND sent_at IS NOT NULL) OR EXISTS ("
            " SELECT 1 FROM codaf.validation_packages p JOIN codaf.validation_cycles c"
            " USING (cycle_id) WHERE c.validation_id = %s AND p.state = 'written') AS sent",
            validation_id, validation_id,
        )
        assert sent is not None
        if sent["sent"]:
            raise RecordError("validation_sent")
        if await unsent_packages(conn, validation_id, owner=owner):
            raise RecordError("package_in_outbox")
        # Running ones too: nothing a handler finds after this is stored
        await conn.execute(
            "UPDATE codaf.validation_work w SET state = 'cancelled', waiting_for = NULL,"
            " due_at = NULL, leader_epoch = NULL, updated_at = NOW()"
            " FROM codaf.validation_cycles c WHERE c.cycle_id = w.cycle_id"
            " AND c.validation_id = %s AND w.state IN ('waiting', 'ready', 'running')",
            (validation_id,),
        )
        await conn.execute(
            "UPDATE codaf.validations SET deleted_at = NOW(), deleted_by = %s,"
            " next_check_at = NULL WHERE validation_id = %s",
            (owner, validation_id),
        )


async def _end_cycle(conn: psycopg.AsyncConnection, cycle_id: str) -> None:
    await conn.execute(
        "UPDATE codaf.validation_cycles SET closed_at = NOW()"
        " WHERE cycle_id = %s AND sent_at IS NULL AND closed_at IS NULL",
        (cycle_id,),
    )
    await create_work_for(conn, "cycle_ended", cycle_id=cycle_id)


async def _next_cycle(
    conn: psycopg.AsyncConnection,
    validation: Row,
    previous: Row,
    *,
    origin: Literal["resubmit", "renewal"],
    checklist: str,
    checklist_sha256: str,
) -> str:
    """Open the next cycle. A resubmit also takes every checked file and the confirmed points. What
    was left out, or is still to be answered, comes along with its demo, which is not read again.
    Of a clip that was withdrawn, what was left out stays as long as a confirmed point does.

    The commit and packages are never copied, and answers only by ``_start_again``. A question from
    Databricks that no sent package answered comes along, whatever starts the next cycle.
    """
    cycle_id = _new_id()
    await _insert(
        conn, "validation_cycles", validation, cycle_id=cycle_id,
        validation_id=validation["validation_id"], number=previous["number"] + 1, origin=origin,
        checklist=checklist, checklist_sha256=checklist_sha256, repo=previous["repo"],
    )
    await conn.execute(
        "INSERT INTO codaf.validation_facts"
        " (cycle_id, fact_id, team_id, launched_by, factory_id, value, reason, answered_at,"
        " shown_sha256, shown_at_s)"
        " SELECT %s, fact_id, team_id, launched_by, factory_id, value, reason, answered_at,"
        " shown_sha256, shown_at_s"
        " FROM codaf.validation_facts WHERE cycle_id = %s",
        (cycle_id, previous["cycle_id"]),
    )
    if previous["sent_at"] is None:
        await conn.execute(
            "INSERT INTO codaf.validation_questions (cycle_id, question_id, team_id, launched_by,"
            " factory_id, item_id, checklist, words, answer, after_check, added_at)"
            " SELECT %s, question_id, team_id, launched_by, factory_id, item_id, checklist, words,"
            " answer, after_check, added_at FROM codaf.validation_questions WHERE cycle_id = %s"
            " ORDER BY position",
            (cycle_id, previous["cycle_id"]),
        )
    if origin == "renewal":
        return cycle_id
    copies: dict[str, str] = {}
    for file in await _all(
        conn,
        "SELECT * FROM codaf.validation_files WHERE cycle_id = %s AND state = 'checked'"
        " ORDER BY received_at",
        previous["cycle_id"],
    ):
        copies[file["file_id"]] = _new_id()
        await _insert(
            conn, "validation_files", None,
            **{**file, "file_id": copies[file["file_id"]], "cycle_id": cycle_id},
        )
    points = await _all(
        conn,
        "SELECT * FROM codaf.validation_points WHERE cycle_id = %s"
        " ORDER BY start_s NULLS LAST, created_at, point_id",
        previous["cycle_id"],
    )
    # In the same order as before, which is part of what a reader is asked with
    point_ids = iter(sorted(_new_id() for _ in points))
    stays = {*copies, *(clip_of(p) for p in points if p["state"] == "confirmed")}
    for point in points:
        if point["state"] != "confirmed" and (
            point["source"] != "demo" or clip_of(point) not in stays
        ):
            continue
        copy = copies.get(point["file_id"])
        await _insert(
            conn, "validation_points", None,
            **{**point, "point_id": next(point_ids), "cycle_id": cycle_id, "file_id": copy,
               "withdrawn_file_id": clip_of(point) if copy is None else None},
        )
    bundle = copies.get(previous["source_file_id"])
    if bundle is not None:
        await conn.execute(
            "UPDATE codaf.validation_cycles SET source_file_id = %s WHERE cycle_id = %s",
            (bundle, cycle_id),
        )
    return cycle_id


async def _newest_cycle(conn: psycopg.AsyncConnection, validation_id: str) -> Row:
    cycle = await _one(
        conn,
        "SELECT * FROM codaf.validation_cycles WHERE validation_id = %s"
        " ORDER BY number DESC LIMIT 1",
        validation_id,
    )
    if cycle is None:
        raise RecordError("not_found")
    return cycle


async def open_resubmit(
    db: DbTarget, validation_id: str, *, everything: bool = False, owner: str
) -> str:
    """Start again from the newest cycle, on the same checklist version; an unsent one closes.
    With ``everything`` all evidence is asked about again, also what did not change."""
    async with _tx(db) as conn:
        validation = await _lock(conn, validation_id, owner)
        return await _start_again(
            conn, validation, await _newest_cycle(conn, validation_id), everything=everything)


async def _start_again(
    conn: psycopg.AsyncConnection, validation: Row, previous: Row, *, everything: bool = False
) -> str:
    """The next cycle, with the files, the answers that count, and the partner's words for items.

    So a model is asked only about what changed, and nothing that spoke against an item is gone
    before it was looked at again. The logs are always searched again, and the newest commit is
    looked up: until then their answers of the check before count, and nothing can be sent
    (``compared.unfinished``).
    """
    if validation["track"] is None:
        raise RecordError("track_not_confirmed")
    before = (await _snapshots(conn, [validation], evidence=True))[0]
    await _end_cycle(conn, previous["cycle_id"])
    cycle_id = await _next_cycle(
        conn, validation, previous, origin="resubmit", checklist=previous["checklist"],
        checklist_sha256=previous["checklist_sha256"],
    )
    after = (await _snapshots(conn, [validation], evidence=False))[0]
    await _carry_answers(conn, before, after)
    if everything:
        await _ask_everything_again(conn, cycle_id)
    await create_work_for(conn, "cycle_copied", cycle_id=cycle_id)
    return cycle_id


async def _carry_answers(
    conn: psycopg.AsyncConnection, before: Snapshot, after: Snapshot, *, unchanged: bool = True
) -> None:
    """Copy the answers that count. ``from_check`` in the evidence says which check gave each
    first. ``unchanged``: the partner changed nothing between the two checks, so what was up to
    date still is."""
    paths = {f["volume_path"]: f["file_id"] for f in after.files if f["state"] == "checked"}
    copies = {f["file_id"]: paths.get(f["volume_path"]) for f in before.files
              if f["state"] == "checked"}
    commit = before.basis.commit_sha
    # The unusable ones only count how often it was tried, or say what the partner left out of the
    # list (``left_out``)
    vain = [
        o for o in before.observations if o["observation"] == "unusable"
        and (o["subject"] in copies or o["source"] == "partner"
             or o["source"] == "repo" and o["subject"] == commit)
    ]
    items = {r.item.id for r in after.results}
    for o in sorted([*compared.counting(before), *vain], key=lambda o: o["observation_id"]):
        source, subject = o["source"], o["subject"]
        copy = copies.get(subject) if source in FILE_SOURCE.values() else subject
        if copy is None or o["item_id"] not in items:
            continue
        evidence = {"from_check": before.cycle["number"], **o["evidence"]}
        if unchanged and source != "log" and (asked := evidence.get("asked_with")):
            evidence["asked_with"] = compared.asked_the_same(
                asked, compared.asked_with(before, source, subject),
                compared.asked_with(after, source, copy))
            if said := evidence.get("said"):
                evidence["said"] = compared.said_the_same(
                    said, compared.said_with(before, source, subject),
                    compared.said_with(after, source, copy))
        await _copy_answer(conn, o, after.cycle["cycle_id"], copy, evidence)


async def _copy_answer(
    conn: psycopg.AsyncConnection, answer: Row, cycle_id: str, subject: str, evidence: Row,
    *, source: str | None = None,
) -> None:
    await conn.execute(
        "INSERT INTO codaf.validation_observations (observation_key, cycle_id, team_id,"
        " launched_by, factory_id, item_id, source, subject, observation, work_id, evidence,"
        " observed_at) SELECT %s, %s, team_id, launched_by, factory_id, item_id, %s, %s,"
        " observation, work_id, %s, observed_at FROM codaf.validation_observations"
        " WHERE observation_id = %s",
        (f"{cycle_id}:{answer['observation_id']}", cycle_id,
         source or answer["source"], subject, Jsonb(evidence), answer["observation_id"]),
    )


async def _ask_everything_again(conn: psycopg.AsyncConnection, cycle_id: str) -> None:
    """All that a check brought along is asked again, by "Check everything again" and by the yearly
    check. Nothing is taken away for it: an answer stands until a new one replaces it, because the
    new look may not be possible, and then a known failure must not be gone. Call it before
    ``create_work_for``."""
    await conn.execute(
        "DELETE FROM codaf.validation_observations WHERE cycle_id = %s"
        " AND observation = 'unusable' AND evidence ? 'from_check'", (cycle_id,))
    await conn.execute(
        "UPDATE codaf.validation_observations SET evidence = evidence || '{\"ask_again\": true}'"
        " WHERE cycle_id = %s AND source <> 'partner' AND evidence ? 'from_check'", (cycle_id,))
    # The looks that were made, or could not be, are not those of this fresh start
    # (``compared.unfinished``)
    await conn.execute(
        "UPDATE codaf.validation_work SET state = 'cancelled', waiting_for = NULL, due_at = NULL"
        " WHERE cycle_id = %s AND kind IN ('log_check', 'repo_review')"
        " AND state IN ('done', 'failed', 'waiting')", (cycle_id,))


async def _bring_back(
    conn: psycopg.AsyncConnection, validation: Row, cycle_id: str, track: str
) -> None:
    """The partner type is again one that an earlier check had: what that one found counts again.
    Otherwise two changes of the type would clear what spoke against an item. If the checklist has
    a new version since, it is all asked again."""
    old = await _one(
        conn,
        "SELECT cycle_id, checklist FROM codaf.validation_cycles c WHERE validation_id = %s"
        " AND cycle_id <> %s AND split_part(checklist, '@', 1) = %s AND EXISTS (SELECT 1 FROM"
        " codaf.validation_observations o WHERE o.cycle_id = c.cycle_id)"
        " ORDER BY number DESC LIMIT 1",
        validation["validation_id"], cycle_id, track,
    )
    if old is None:
        return
    before = (await _snapshots(conn, [validation], evidence=True, cycle_id=old["cycle_id"]))[0]
    after = (await _snapshots(conn, [validation], evidence=False))[0]
    # A moment can have been changed while the type was another one
    await _carry_answers(conn, before, after, unchanged=False)
    if old["checklist"] != after.cycle["checklist"]:
        await _ask_everything_again(conn, cycle_id)


async def _last_yearly(conn: psycopg.AsyncConnection, validation_id: str) -> int:
    """The number of the newest yearly check, or 0. It asks about everything again, so what was
    found before it is no answer in it."""
    row = await _one(
        conn, "SELECT COALESCE(MAX(number), 0) AS number FROM codaf.validation_cycles"
        " WHERE validation_id = %s AND origin = 'renewal'", validation_id)
    assert row is not None
    return int(row["number"])


async def _take_over(conn: psycopg.AsyncConnection, now: Snapshot) -> bool:
    """Give each checked file the moments and the answers that it lacks and that an earlier upload
    of the same bytes has, so that an upload is no new try (#533). Whether anything changed. Call
    it before work is planned. Nothing is stored for it when a file is removed: it is the row of
    the first answer, copied."""
    shas = [f["sha256"] for f in now.files if f["state"] == "checked"]
    uploads = await _all(
        conn,
        "SELECT f.file_id, f.sha256 FROM codaf.validation_files f"
        " JOIN codaf.validation_cycles c USING (cycle_id) WHERE c.validation_id = %s"
        " AND f.sha256 = ANY(%s) AND c.number >= %s ORDER BY f.received_at, c.number, f.file_id",
        now.validation["validation_id"], shas,
        await _last_yearly(conn, now.validation["validation_id"]),
    )
    if len(uploads) == len({f["sha256"] for f in uploads}):
        return False
    changed = await _take_moments(conn, now, uploads)
    if changed:
        now = (await _snapshots(conn, [now.validation], evidence=False))[0]
    known = await _all(
        conn,
        "SELECT o.*, f.sha256, f.kind AS file_kind, c.number AS \"check\""
        " FROM codaf.validation_observations o"
        " JOIN codaf.validation_files f ON f.file_id = o.subject"
        " JOIN codaf.validation_cycles c ON c.cycle_id = o.cycle_id"
        " WHERE o.subject = ANY(%s) AND o.source = ANY(%s) AND o.observation <> 'unusable'"
        " ORDER BY o.observation_id",
        [f["file_id"] for f in uploads], list(FILE_SOURCE.values()),
    )
    # A later check has a copy of the file, and no row that says so
    read_again = {f["file_id"] for f in await _all(
        conn,
        "SELECT f.file_id FROM codaf.validation_files f WHERE f.cycle_id = %s AND EXISTS ("
        "SELECT 1 FROM codaf.validation_files u JOIN codaf.validation_work w"
        " ON w.input ->> 'file_id' = u.file_id WHERE u.volume_path = f.volume_path"
        " AND w.kind = 'read_demo')",
        now.cycle["cycle_id"],
    )}
    for answer, file_id, source, evidence in compared.from_same_bytes(now, known, read_again):
        changed = True
        await _copy_answer(
            conn, answer, now.cycle["cycle_id"], file_id, evidence, source=source)
    # The first moments of a clip that came back are no other evidence. A later change of one is
    for o in now.observations:
        if o["evidence"].get("moments_to_come"):
            own = compared.asked_with(now, o["source"], o["subject"]).partition(":")[0]
            rest = (o["evidence"].get("asked_with") or "").partition(":")[2]
            await conn.execute(
                "UPDATE codaf.validation_observations SET evidence = CASE WHEN %s THEN"
                " evidence - 'moments_to_come' ELSE evidence END || %s WHERE observation_id = %s",
                (compared.moments_settled(now, o["subject"]),
                 Jsonb({"asked_with": f"{own}:{rest}"} if rest else {}), o["observation_id"]),
            )
            changed = True
    return changed


async def _take_moments(
    conn: psycopg.AsyncConnection, now: Snapshot, uploads: Sequence[Row]
) -> bool:
    """A demo that comes back has its moments again, with what the partner said to each: they are
    about these very bytes. Those that the removal dismissed are asked about again."""
    read = {p["file_id"] for p in now.points if p["source"] == "demo"}
    changed = False
    for file in now.files:
        if file["state"] != "checked" or file["kind"] != "demo" or file["file_id"] in read:
            continue
        clip = next((
            u["file_id"] for u in reversed(uploads)
            if u["sha256"] == file["sha256"]
            and any(clip_of(p) == u["file_id"] for p in now.points)
        ), None)
        if clip is None:
            continue
        await conn.execute(
            "UPDATE codaf.validation_points SET file_id = %s, withdrawn_file_id = NULL,"
            " state = CASE WHEN never_answered THEN 'proposed' ELSE state END,"
            " reader_title = CASE WHEN never_answered THEN NULL ELSE reader_title END,"
            " reader_detail = CASE WHEN never_answered THEN NULL ELSE reader_detail END,"
            " never_answered = FALSE"
            " WHERE cycle_id = %s AND COALESCE(file_id, withdrawn_file_id) = %s",
            (file["file_id"], now.cycle["cycle_id"], clip),
        )
        changed = True
    return changed


# --- What Databricks asked, as the partner copied it in (#451) --------------------------------
# The app has no link to Databricks, so it never knows if these are Databricks' words, and no
# reader is given them.


async def add_questions(
    db: DbTarget, validation_id: str, questions: Sequence[Mapping[str, Any]], *, owner: str
) -> str:
    """Record questions (``words``, and ``item_id`` or None) for the open check to answer. With
    the last check sent, a new one opens for them. Returns the check's id.

    The same question about the same item twice in one check is one: a page may ask again after an
    answer it did not get.
    """
    asked = [(_text("question", q["words"], 4000), q.get("item_id")) for q in questions]
    if not asked:
        raise RecordError("question_empty")
    async with _tx(db) as conn:
        validation = await _lock(conn, validation_id, owner)
        last_sent = (await _snapshots(conn, [validation], evidence=False))[0].cycle["last_sent"]
        if last_sent is None:
            raise RecordError("nothing_sent")
        cycle = await _newest_cycle(conn, validation_id)
        ref = cycle["checklist"]
        items = {i.id for i in load_ref(ref)[0].items}
        if any(item_id is not None and item_id not in items for _, item_id in asked):
            raise RecordError("item_not_found")
        cycle_id = str(cycle["cycle_id"])
        if cycle["sent_at"] is not None or cycle["closed_at"] is not None:
            cycle_id = await _start_again(conn, validation, cycle)
        there = {
            (q["words"], q["item_id"]) for q in await _all(
                conn, "SELECT words, item_id FROM codaf.validation_questions WHERE cycle_id = %s",
                cycle_id)
        }
        new = [q for q in dict.fromkeys(asked) if q not in there]
        if len(there) + len(new) > MAX_QUESTIONS:
            raise RecordError("too_many_questions")
        for words, item_id in new:
            await _insert(
                conn, "validation_questions", validation, question_id=_new_id(),
                cycle_id=cycle_id, item_id=item_id, checklist=ref, words=words,
                after_check=last_sent,
            )
        return cycle_id


async def answer_question(
    db: DbTarget, validation_id: str, question_id: str, answer: str, *, owner: str
) -> None:
    """The partner's answer, in their own words. It is sent. No points depend on it."""
    answer = _text("reply", answer, 4000)
    await _change_question(
        db, validation_id, question_id, "UPDATE codaf.validation_questions SET answer = %s",
        answer, owner=owner)


async def remove_question(
    db: DbTarget, validation_id: str, question_id: str, *, owner: str
) -> None:
    """Take back what was copied in, such as by mistake. The check stays open."""
    await _change_question(
        db, validation_id, question_id, "DELETE FROM codaf.validation_questions", owner=owner)


async def _change_question(
    db: DbTarget, validation_id: str, question_id: str, change: str, *args: Any, owner: str
) -> None:
    async with _tx(db) as conn:
        _, cycle = await _lock_open(conn, validation_id, owner)
        done = await conn.execute(
            change + " WHERE cycle_id = %s AND question_id = %s",  # type: ignore[arg-type]
            (*args, cycle["cycle_id"], question_id),
        )
        if done.rowcount == 0:
            raise RecordError("not_found")


async def mark_sent(db: DbTarget, cycle_id: str, *, owner: str) -> bool:
    """Record that the open cycle's package was sent, and set the dates that follow from it.

    Not ``NOW()``: that is when the transaction began, before a write that can take minutes.
    The dates count from when everything was looked at: with answers of an earlier check that this
    one did not try to look at again, from the oldest of those. So such a check never puts off the
    yearly one. Neither does one in which every look failed.
    """
    async with _tx(db) as conn:
        validation, _ = await _lock_cycle(conn, cycle_id, owner)
        now = (await _snapshots(conn, [validation], evidence=False))[0]
        looked_at = min((o["observed_at"] for o in now.never_looked_at), default=None)
        sent = await _one(
            conn,
            "UPDATE codaf.validation_cycles SET sent_at = clock_timestamp()"
            " WHERE cycle_id = %s AND sent_at IS NULL AND closed_at IS NULL RETURNING sent_at",
            cycle_id,
        )
        if sent is None:
            return False
        await conn.execute(
            "UPDATE codaf.live_validations SET"
            " valid_until = GREATEST(valid_until, %s + INTERVAL '1 year'), next_check_at ="
            " GREATEST(valid_until, %s + INTERVAL '1 year') - INTERVAL '30 days'"
            " WHERE validation_id = %s",
            (*[looked_at or sent["sent_at"]] * 2, validation["validation_id"]),
        )
        # What the date asked for is done. If it is still out of date, the runner says so again
        await conn.execute(
            "UPDATE codaf.validation_alerts SET seen_at = NOW()"
            " WHERE validation_id = %s AND kind = ANY(%s) AND seen_at IS NULL",
            (validation["validation_id"], list(_DATES)),
        )
        await create_work_for(conn, "cycle_ended", cycle_id=cycle_id)
        return True


async def set_told(
    db: DbTarget, validation_id: str, check: int, told: bool, *, owner: str
) -> None:
    """The partner's own word that they told Databricks of the package of this check, or that they
    did not. ``check``: a page may not have heard of a newer one, which nobody was told of."""
    async with _tx(db) as conn:
        await _lock(conn, validation_id, owner)
        cycle = await _newest_cycle(conn, validation_id)
        if cycle["number"] != check or cycle["sent_at"] is None:
            raise RecordError("not_the_last_sent")
        await conn.execute(
            "UPDATE codaf.validation_cycles SET told_at = CASE WHEN %s THEN"
            " COALESCE(told_at, NOW()) END WHERE cycle_id = %s", (told, cycle["cycle_id"]),
        )


# --- What the partner says --------------------------------------------------------------------


async def confirm_track(
    db: DbTarget, validation_id: str, track: str, *, names: tuple[str, str] | None = None,
    owner: str,
) -> str:
    """Confirm the partner type, and return the open cycle, which uses that type's checklist.

    Before anything was observed the open cycle just switches checklist. After that a change closes
    it and opens a new one, so no answer is ever judged against another checklist. Going back to an
    earlier type brings back what was found for it (``_bring_back``).

    ``names``: the partner's and the product's, if they change with the type. One product has one
    validation per type, so only the final names and type may be compared with the others.
    """
    if names is not None:
        names = _text("partner_name", names[0], 80), _text("product_name", names[1], 120)
    try:
        checklist, sha256 = load_checklist(track, current_version(track))
    except LookupError:
        raise RecordError("unknown_track") from None
    try:
        async with _tx(db) as conn:
            validation, cycle = await _lock_open(conn, validation_id, owner)
            cycle_id = str(cycle["cycle_id"])
            if validation["track"] == track:
                return cycle_id
            await conn.execute(
                "UPDATE codaf.live_validations SET track = %s, track_confirmed_at = NOW(),"
                " partner_name = %s, product_name = %s WHERE validation_id = %s",
                (track, *(names or (validation["partner_name"], validation["product_name"])),
                 validation_id),
            )
            observed = await _one(
                conn,
                "SELECT 1 FROM codaf.validation_observations WHERE cycle_id = %s LIMIT 1",
                cycle_id,
            )
            if observed is None:
                await conn.execute(
                    "UPDATE codaf.validation_cycles SET checklist = %s, checklist_sha256 = %s"
                    " WHERE cycle_id = %s",
                    (checklist.ref, sha256, cycle_id),
                )
                await _cancel(conn, cycle_id, kinds=(*EVIDENCE_KINDS, "propose_track"))
            else:
                await _end_cycle(conn, cycle_id)
                cycle_id = await _next_cycle(
                    conn, validation, cycle, origin="resubmit", checklist=checklist.ref,
                    checklist_sha256=sha256,
                )
            # An answer to a question this checklist does not ask is not about it
            await conn.execute(
                "DELETE FROM codaf.validation_facts"
                " WHERE cycle_id = %s AND NOT fact_id = ANY(%s)",
                (cycle_id, [f.id for f in checklist.facts]),
            )
            await _bring_back(conn, validation, cycle_id, track)
            await _forget_wordings(conn, validation_id)
            await plan_number.answers_changed(
                conn, validation, "type", validation["track"], track)
            await create_work_for(conn, "track_confirmed", cycle_id=cycle_id)
            return cycle_id
    except psycopg.errors.UniqueViolation:
        raise RecordError("validation_exists") from None


async def confirm_expectations(
    db: DbTarget, validation_id: str, text: str, *, owner: str
) -> None:
    text = _text("expectations", text, 8000)
    async with _tx(db) as conn:
        validation, cycle = await _lock_open(conn, validation_id, owner)
        before = validation["expectations"]
        if before is not None and compared.text_key(before) != compared.text_key(text):
            await conn.execute(  # the judge needs it later (#514)
                "INSERT INTO codaf.validation_wordings (validation_id, team_id, launched_by,"
                " factory_id, sha256, words) SELECT validation_id, team_id, launched_by,"
                " factory_id, %s, expectations FROM codaf.live_validations WHERE validation_id = %s"
                " ON CONFLICT (validation_id, sha256) DO UPDATE SET words = EXCLUDED.words",
                (compared.text_key(before), validation_id),
            )
        await conn.execute(
            "UPDATE codaf.live_validations SET expectations = %s, expectations_confirmed_at = NOW()"
            " WHERE validation_id = %s",
            (text, validation_id),
        )
        await _forget_wordings(conn, validation_id)
        await create_work_for(conn, "expectations_confirmed", cycle_id=cycle["cycle_id"])


async def replaced_descriptions(
    db: DbTarget, validation_id: str, keys: Sequence[str], *, owner: str
) -> dict[str, str]:
    """The texts of these keys (``compared.text_key``), as far as they were kept."""
    async with _tx(db) as conn:
        await _lock(conn, validation_id, owner)
        found = await _all(
            conn, "SELECT sha256, words FROM codaf.validation_wordings WHERE validation_id = %s"
            " AND sha256 = ANY(%s) AND words <> ''", validation_id, list(keys))
    return {w["sha256"]: w["words"] for w in found}


async def keep_verdict(
    db: DbTarget, validation_id: str, before: str, after: str, verdict: str, *, owner: str
) -> None:
    """What the judge said of the change from the text with the key ``before`` to the text
    ``after``. The first one stays, and there are ``MAX_VERDICTS`` for one text, so saving again
    is no way to another answer."""
    async with _tx(db) as conn:
        await _lock(conn, validation_id, owner)
        kept = await _one(
            conn, "SELECT verdicts FROM codaf.validation_wordings WHERE validation_id = %s"
            " AND sha256 = %s", validation_id, before)
        if kept is None or compared.verdicts_given(kept["verdicts"]) >= compared.MAX_VERDICTS:
            return
        await conn.execute(
            "UPDATE codaf.validation_wordings SET verdicts = %s || verdicts"
            " WHERE validation_id = %s AND sha256 = %s",
            (Jsonb({compared.verdict_key(after): verdict}), validation_id, before),
        )


async def _forget_wordings(conn: psycopg.AsyncConnection, validation_id: str) -> None:
    """Delete the earlier descriptions that no answer that counts was given with. The partner may
    have had a reason to take one out. The verdicts on it stay, with hashes only, or the same text
    would get new tries. Call it last wherever an answer can stop counting; if such an answer
    counts again one day and has no verdict, it is compared again."""
    if await _one(
        conn, "SELECT 1 FROM codaf.validation_wordings WHERE validation_id = %s AND words <> ''"
        " LIMIT 1", validation_id,
    ) is None:
        return
    validation = await _one(
        conn, "SELECT * FROM codaf.live_validations WHERE validation_id = %s", validation_id)
    assert validation is not None
    now = (await _snapshots(conn, [validation], evidence=False))[0]
    unused = (validation_id, sorted(compared.texts_in_use(now)))
    await conn.execute(
        "DELETE FROM codaf.validation_wordings WHERE validation_id = %s"
        " AND NOT sha256 = ANY(%s) AND verdicts = '{}'", unused)
    await conn.execute(
        "UPDATE codaf.validation_wordings SET words = '' WHERE validation_id = %s"
        " AND NOT sha256 = ANY(%s)", unused)


async def set_user_agent(db: DbTarget, validation_id: str, product: str, *, owner: str) -> None:
    """Set the User-Agent the logs are searched for, and search again for the new one."""
    if re.fullmatch(r"[A-Za-z0-9._-]{1,128}", product) is None:
        raise RecordError("bad_user_agent")
    async with _tx(db) as conn:
        validation, cycle = await _lock_open(conn, validation_id, owner)
        if validation["user_agent_product"] == product:
            return
        await conn.execute(
            "UPDATE codaf.live_validations SET user_agent_product = %s WHERE validation_id = %s",
            (product, validation_id),
        )
        await _cancel(conn, cycle["cycle_id"], kinds=("log_check",))
        await create_work_for(conn, "user_agent_set", cycle_id=cycle["cycle_id"])


async def set_fact(
    db: DbTarget,
    validation_id: str,
    fact_id: str,
    value: bool,
    reason: str | None = None,
    *,
    shown: tuple[str, float] | None = None,
    owner: str,
) -> None:
    """``shown``: the contents (SHA-256) and the second of a clip that seems to show what the
    partner says no to. Their answer stands all the same."""
    reason = _text("reason", reason, 1000) if reason and reason.strip() else None
    if not value and reason is None:
        raise RecordError("reason_needed")
    async with _tx(db) as conn:
        validation, cycle = await _lock_open(conn, validation_id, owner)
        if cycle["checklist"] is None:
            raise RecordError("track_not_confirmed")
        checklist = load_ref(cycle["checklist"])[0]
        if fact_id not in {f.id for f in checklist.facts}:
            raise RecordError("fact_not_found")
        before = await _one(
            conn,
            "DELETE FROM codaf.validation_facts WHERE cycle_id = %s AND fact_id = %s"
            " RETURNING value, shown_sha256, shown_at_s",
            cycle["cycle_id"], fact_id,
        )
        if shown is None and before is not None and not value and before["shown_sha256"]:
            shown = before["shown_sha256"], before["shown_at_s"]  # still a no, in other words
        await _insert(
            conn, "validation_facts", validation, cycle_id=cycle["cycle_id"], fact_id=fact_id,
            value=value, reason=reason, shown_sha256=shown[0] if shown else None,
            shown_at_s=shown[1] if shown else None,
        )
        was = before["value"] if before else None
        if was is not value:
            await plan_number.answers_changed(conn, validation, fact_id, was, value)
        if value and was is False:
            await _count_again(conn, cycle, checklist, fact_id)


async def clear_fact(db: DbTarget, validation_id: str, fact_id: str, *, owner: str) -> None:
    """Back to "not answered", when the partner is not sure any more. Its items count again."""
    async with _tx(db) as conn:
        validation, cycle = await _lock_open(conn, validation_id, owner)
        before = await _one(
            conn,
            "DELETE FROM codaf.validation_facts WHERE cycle_id = %s AND fact_id = %s"
            " RETURNING value",
            cycle["cycle_id"], fact_id,
        )
        if before is None:
            return
        await plan_number.answers_changed(conn, validation, fact_id, before["value"], None)
        if not before["value"]:
            await _count_again(conn, cycle, load_ref(cycle["checklist"])[0], fact_id)


async def _count_again(
    conn: psycopg.AsyncConnection, cycle: Row, checklist: Checklist, fact_id: str
) -> None:
    """What a No ruled out was skipped, or never asked for."""
    await create_work_for(
        conn, "items_count_again", cycle_id=cycle["cycle_id"],
        only={i.id for i in checklist.items if fact_id in i.applies_when},
    )


async def set_names(
    db: DbTarget, validation_id: str, partner_name: str, product_name: str, *, owner: str
) -> None:
    """Until the package is sent. A package that was sent keeps the names it has."""
    partner_name = _text("partner_name", partner_name, 80)
    product_name = _text("product_name", product_name, 120)
    try:
        async with _tx(db) as conn:
            await _lock_open(conn, validation_id, owner)
            await conn.execute(
                "UPDATE codaf.live_validations SET partner_name = %s, product_name = %s"
                " WHERE validation_id = %s",
                (partner_name, product_name, validation_id),
            )
    except psycopg.errors.UniqueViolation:
        raise RecordError("validation_exists") from None


async def set_source(
    db: DbTarget,
    validation_id: str,
    *,
    repo: str | None = None,
    commit_sha: str | None = None,
    file_id: str | None = None,
    owner: str,
) -> bool:
    """Point the review at a public GitHub repo (at a commit, or its newest one) or a bundle.

    False when it has that source already. That changes nothing: the commit it resolved, the review
    of it and the answers all stay. A newer commit is asked for by name, or by a new cycle.
    Only a commit that does not exist is given up for the newest one: a mistake is put right by
    naming the code again (#560).
    """
    if (repo is None) == (file_id is None) or (file_id is not None and commit_sha is not None):
        raise RecordError("one_source_needed")
    if repo is not None:
        try:
            repo = repo_slug(repo)
        except ValueError:
            raise RecordError("bad_repo") from None
    if commit_sha is not None and re.fullmatch(r"[0-9a-f]{40}", commit_sha) is None:
        raise RecordError("bad_commit")
    async with _tx(db) as conn:
        validation, cycle = await _lock_open(conn, validation_id, owner)
        cycle_id = cycle["cycle_id"]
        if (repo, file_id) == (cycle["repo"], cycle["source_file_id"]) and commit_sha in (
            None, cycle["commit_sha"]
        ) and (commit_sha is not None or not await _one(
            conn,
            "SELECT 1 FROM codaf.validation_work WHERE cycle_id = %s AND kind = 'repo_review'"
            " AND input ->> 'commit_sha' = %s AND error_code = 'commit_not_found'",
            cycle_id, cycle["commit_sha"],
        )):
            return False
        if file_id is not None and await _one(
            conn,
            "SELECT 1 FROM codaf.validation_files WHERE file_id = %s AND cycle_id = %s"
            " AND kind = 'repo_bundle' AND state IN ('received', 'checked')",
            file_id, cycle_id,
        ) is None:
            raise RecordError("not_found")
        await conn.execute(
            "UPDATE codaf.validation_cycles SET repo = %s, commit_sha = %s, source_file_id = %s"
            " WHERE cycle_id = %s",
            (repo, commit_sha, file_id, cycle_id),
        )
        await _cancel(conn, cycle_id, kinds=("repo_review",))
        await _forget_wordings(conn, validation_id)
        if not await create_work_for(conn, "source_set", cycle_id=cycle_id) and commit_sha:
            await _note_named(conn, validation, {
                **cycle, "repo": repo, "source_file_id": None, "commit_sha": commit_sha})
        return True


async def add_claim(
    db: DbTarget, validation_id: str, item_id: str, words: str, *, owner: str
) -> None:
    """Record what the partner says about an item. It earns half the points (``status.score``)."""
    words = _text("claim", words, 4000)
    async with _tx(db) as conn:
        _, cycle = await _lock_open(conn, validation_id, owner)
        if cycle["checklist"] is None:
            raise RecordError("track_not_confirmed")
        items = {i.id: i for i in load_ref(cycle["checklist"])[0].items}
        if item_id not in items or items[item_id].who == "databricks":
            raise RecordError("item_not_found")
        await add_observation(
            conn, cycle_id=cycle["cycle_id"], work_id=f"claim-{uuid.uuid4()}", item_id=item_id,
            source="partner", subject="partner", observation="supports", evidence={"words": words},
        )


def plain_words(item: Item) -> str:
    """The line of the list for this item, which the partner's yes to it quotes."""
    return PLAIN_WORDS.get(item.id) or PLAIN_WORDS.get(item.title, item.title)


def digest_of(items: Sequence[Item]) -> str:
    """The list as it is read: each line's item and words, in order. A press names it, because an
    update of the app can change a sentence while the page is open."""
    lines = [[item.id, plain_words(item)] for item in items]
    return hashlib.sha256(json.dumps(lines).encode()).hexdigest()[:16]


def headings(items: Sequence[Item]) -> dict[str, str]:
    """Per item what it stands under. A list of five lines or fewer has no headings."""
    return {i.id: HEADINGS[i.id] for i in items if i.id in HEADINGS} if len(items) > 5 else {}


def _in_order(items: list[Item]) -> list[Item]:
    """Heading by heading, the one with the most must-haves first. Under each, and in a list
    without them, must-haves first, then as in the checklist."""
    of = headings(items)
    musts = Counter(of.get(i.id) for i in items if i.must_pass)
    first: dict[str | None, int] = {}
    for n, item in enumerate(items):
        first.setdefault(of.get(item.id), n)
    return sorted(items, key=lambda i: (
        -musts[of.get(i.id)], first[of.get(i.id)], not i.must_pass))


def _demos(now: Snapshot) -> set[str]:
    """The contents of this check's demos, whatever they are called or uploaded as."""
    return {f["sha256"] for f in now.files
            if f["state"] == "checked" and compared.source_of(f) == "demo"}


def left_out(now: Snapshot) -> set[str]:
    """The items that the partner saw in the list and took out, so that nobody asks them again. A
    demo that was not there then makes each one a question again, if it does not show it either."""
    # Oldest first. The last thing they said about an item has to be this one
    newest = {o["item_id"]: o for o in now.observations if o["source"] == "partner"}
    demos = _demos(now)
    return {item_id for item_id, o in newest.items()
            if o["observation"] == "unusable" and demos <= set(o["evidence"].get("demos") or ())}


def unseen(now: Snapshot) -> list[Item]:
    """What the app did not see and the partner did not say yes to, in the order to show it. Items
    that only the partner can confirm are in it, though they earn no points. Not one with something
    against it, or one that a question without an answer may still take off.

    Empty while something is read, and until every file was compared: a line would be there that
    the app sees a minute later. A look that failed for good is over, or the list would never come.
    But if nothing at all was compared with a demo, nobody looked.
    """
    if not now.is_open or compared.being_read(now):
        return []
    in_vain = compared.tried_in_vain(now)
    if any(m["file_id"] and (m["item_id"], m["source"], m["file_id"]) not in in_vain
           for m in compared.not_compared(now)):
        return []
    if not any(compared.compared(now, "demo", f["file_id"]) for f in now.files
               if f["state"] == "checked" and compared.source_of(f) == "demo"):
        return []
    # Not ``by_word``, which is only for what earns points
    said = {o["item_id"] for o in compared.counting(now)
            if o["source"] == "partner" and o["observation"] == "supports"}
    return _in_order([
        r.item for r in now.results if r.item.id not in said and not r.unanswered
        and r.status in ("open", "unclear", "shown", "partly")])


async def claim_all(
    db: DbTarget, validation_id: str, listed: Collection[str], left_out: Collection[str],
    digest: str, *, owner: str,
) -> None:
    """The partner's yes to the lines of ``unseen``, in one press. ``listed`` and ``left_out``
    together are the list as it was on the screen, and ``digest`` is of its words (``digest_of``).
    If either is another one now, nothing is stored, so that nobody says yes to a line, or to
    words, that they did not see.

    What was left out stays open. It is stored as an answer that says nothing (``unusable``), so it
    counts for no status, score or package, and only keeps the page from asking again."""
    async with _tx(db) as conn:
        validation, cycle = await _lock_open(conn, validation_id, owner)
        now = (await _snapshots(conn, [validation], evidence=False))[0]
        items, yes, no = unseen(now), set(listed), set(left_out)
        if digest != digest_of(items) or yes & no or yes | no != {item.id for item in items}:
            raise RecordError("draft_changed")
        day, demos = f"{datetime.now(UTC):%Y-%m-%d}", sorted(_demos(now))
        for item in items:
            # No full stop: the package's pages set one after what the partner says
            says: tuple[str, Row] = ("supports", {
                "words": f'Confirmed in the list after the demo, {day}: "{plain_words(item)}"',
            }) if item.id in yes else ("unusable", {
                "words": f"Left out of the list after the demo, {day}.", "demos": demos})
            await add_observation(
                conn, cycle_id=cycle["cycle_id"], work_id=f"claim-{uuid.uuid4()}",
                item_id=item.id, source="partner", subject="partner", observation=says[0],
                evidence=says[1],
            )


# --- Files and integration points -------------------------------------------------------------


async def before_upload(
    db: DbTarget,
    validation_id: str,
    *,
    name: str,
    private_override: str | None = None,
    outbox_override: str | None = None,
    owner: str,
) -> tuple[str, str]:
    """Refuse an upload that could not be kept, before it is read, and give its volume its role.

    Returns the private volume in use and the validation's id as stored. ``receive_file`` looks at
    all of it again. Refuse whatever else can be refused before this: from here on the volume may
    hold an unchecked file, so it can never be the outbox.
    """
    _text("file_name", name, 255)
    async with _tx(db) as conn:
        async with _not_for_long(conn):
            await _hold_settings(conn)
            validation, cycle = await _lock_open(conn, validation_id, owner)
            private, _ = await volumes_in_use(conn, private_override, outbox_override)
            # Only to answer sooner: how long a clip is shows once it is checked
            is_clip = name.lower().endswith(tuple(CLIP_ENDINGS))
            if is_clip and await _clip_seconds(conn, cycle["cycle_id"]) >= MAX_DEMO_SECONDS:
                raise RecordError("no_demo_time_left")
            await _claim_role(conn, private, "private")
        return private, str(validation["validation_id"])


async def get_file(db: DbTarget, validation_id: str, file_id: str, *, owner: str) -> Row:
    """One file of the owner's validation, from any of its cycles."""
    async with acquire_connection(db) as conn:
        row = await _one(
            conn,
            "SELECT f.* FROM codaf.validation_files f"
            " JOIN codaf.validation_cycles c ON c.cycle_id = f.cycle_id"
            " JOIN codaf.live_validations v ON v.validation_id = c.validation_id"
            " WHERE f.file_id = %s AND v.validation_id = %s AND v.launched_by = %s",
            file_id, validation_id, owner,
        )
    if row is None:
        raise RecordError("not_found")
    return row


async def receive_file(
    db: DbTarget,
    validation_id: str,
    *,
    file_id: str,
    kind: str,
    name: str,
    media_type: str | None,
    size_bytes: int,
    sha256: str,
    volume_path: str,
    private_override: str | None = None,
    outbox_override: str | None = None,
    owner: str,
) -> None:
    """Record an upload that has landed in the private volume, and have it checked.

    The volume must be the private one in use: the deploy's override if there is one, else the
    saved setting. The settings row is held so that it cannot become the outbox while this commits.
    A send can hold the validation for minutes, so this gives up as ``busy`` instead of waiting.
    """
    if kind not in (*FILE_SOURCE, "repo_bundle"):
        raise RecordError("bad_file_kind")
    name = _text("file_name", name, 255)
    path = _FILE_PATH_RE.fullmatch(volume_path)
    if path is None:
        raise RecordError("bad_volume_path")
    volume = parse_volume(path.group(1))
    async with _tx(db) as conn:
        async with _not_for_long(conn):
            await _hold_settings(conn)
            validation, cycle = await _lock_open(conn, validation_id, owner)
            private, _ = await volumes_in_use(conn, private_override, outbox_override)
            if volume != private:
                raise RecordError("not_private_volume")
            await _claim_role(conn, volume, "private")
        try:
            async with conn.transaction():
                await _insert(
                    conn, "validation_files", validation, file_id=file_id,
                    cycle_id=cycle["cycle_id"], kind=kind, name=name, media_type=media_type,
                    size_bytes=size_bytes, sha256=sha256, volume_path=volume + path.group(2),
                )
        except psycopg.errors.UniqueViolation:
            raise RecordError("duplicate_file") from None
        await create_work_for(conn, "file_received", cycle_id=cycle["cycle_id"], file_id=file_id)


async def remove_file(db: DbTarget, validation_id: str, file_id: str, *, owner: str) -> None:
    """Withdraw a file: it stops counting, and is no longer the source if it was."""
    async with _tx(db) as conn:
        _, cycle = await _lock_open(conn, validation_id, owner)
        cycle_id = cycle["cycle_id"]
        done = await conn.execute(
            "UPDATE codaf.validation_files SET state = 'removed'"
            " WHERE file_id = %s AND cycle_id = %s AND state <> 'removed'",
            (file_id, cycle_id),
        )
        if done.rowcount == 0:
            raise RecordError("not_found")
        await conn.execute(
            "UPDATE codaf.validation_cycles SET source_file_id = NULL, commit_sha = NULL"
            " WHERE cycle_id = %s AND source_file_id = %s",
            (cycle_id, file_id),
        )
        await conn.execute(
            "UPDATE codaf.validation_points SET state = 'dismissed',"
            " reader_title = title, reader_detail = detail, never_answered = TRUE"
            " WHERE file_id = %s AND state = 'proposed'",
            (file_id,),
        )
        await _forget_wordings(conn, validation_id)
        await create_work_for(conn, "file_removed", cycle_id=cycle_id, file_id=file_id)


async def add_point(
    db: DbTarget,
    validation_id: str,
    *,
    title: str,
    detail: str | None = None,
    file_id: str | None = None,
    start_s: float | None = None,
    owner: str,
) -> str:
    """An integration point the partner adds is confirmed as it stands."""
    title = _text("title", title, 200)
    detail = _text("detail", detail, 2000) if detail and detail.strip() else None
    if start_s is not None and not (math.isfinite(start_s) and start_s >= 0):
        raise RecordError("bad_start")
    async with _tx(db) as conn:
        validation, cycle = await _lock_open(conn, validation_id, owner)
        if file_id is not None and await _one(
            conn,
            "SELECT 1 FROM codaf.validation_files WHERE file_id = %s AND cycle_id = %s"
            " AND kind = 'demo' AND state IN ('received', 'checked')",
            file_id, cycle["cycle_id"],
        ) is None:
            raise RecordError("not_found")
        point_id = _new_id()
        await _insert(
            conn, "validation_points", validation, point_id=point_id, cycle_id=cycle["cycle_id"],
            title=title, detail=detail, source="partner", file_id=file_id,
            start_s=start_s, state="confirmed",
        )
        await create_work_for(
            conn, "points_confirmed", cycle_id=cycle["cycle_id"], file_id=file_id
        )
        return point_id


def _same_words(one: str | None, other: str | None) -> bool:
    """The same but for spaces and line breaks, which a text field changes by itself."""
    return (one or "").split() == (other or "").split()


def read_as(point: Row) -> str | None:
    """All the demo's reader wrote for a point that was answered. None: a point of the partner's
    own, one still to be answered, or one answered before this was kept (#442)."""
    return point["reader_detail"] or point["reader_title"]


def was_edited(point: Row) -> bool | None:
    """Whether a point has the partner's words in place of the reader's. None: it was answered
    before the reader's text was kept, so nobody can tell."""
    if point["source"] == "partner" or point["state"] == "proposed":
        return False
    if point["reader_title"] is None:
        return None
    return not (
        _same_words(point["title"], point["reader_title"])
        and _same_words(point["detail"], point["reader_detail"])
    )


def clip_of(point: Row) -> str | None:
    """The clip a point is from, also one of an earlier check that was withdrawn. None: no clip, or
    not known any more."""
    return point["file_id"] or point["withdrawn_file_id"]


def was_answered(point: Row) -> bool | None:
    """Whether the partner answered a point. None: it was dismissed before it was noted whether
    the partner did that, or the withdrawal of its clip."""
    if point["state"] == "proposed" or point["never_answered"]:
        return False
    if point["state"] == "dismissed" and point["source"] == "demo" and not point["reader_title"]:
        return None
    return True


def clip_withdrawn(point: Row, files: Sequence[Row]) -> bool | None:
    """The clip of a point was withdrawn. A point of the reader's always had one. None: a time
    without a clip, which can be from before the withdrawn clips of earlier checks were kept."""
    if point["file_id"] is not None:
        return any(f["file_id"] == point["file_id"] and f["state"] == "removed" for f in files)
    if point["withdrawn_file_id"] is not None or point["source"] == "demo":
        return True
    return None if point["start_s"] is not None else False


def need_own_look(points: Sequence[Row]) -> set[str]:
    """Those still to be answered where the reader wrote down what looks like a password or a token
    (#510), there or at the same second of the clip. They are never confirmed with others."""
    waiting = [p for p in points if p["state"] == "proposed"]

    def place(point: Row) -> tuple[str | None, int | None]:
        return point["file_id"], None if point["start_s"] is None else int(point["start_s"])

    clips = {p["file_id"] for p in waiting}
    seen = [
        p for p in points if p["file_id"] in clips and any(
            kinds_in(p[k] or "")
            for k in ("title", "detail", "evidence_text", "reader_title", "reader_detail"))
    ]
    ids = {p["point_id"] for p in seen}
    places = {place(p) for p in seen if p["start_s"] is not None}
    return {p["point_id"] for p in waiting if p["point_id"] in ids or place(p) in places}


async def answer_points(
    db: DbTarget,
    validation_id: str,
    *,
    point_ids: Sequence[str],
    state: Literal["confirmed", "proposed"],
    owner: str,
) -> None:
    """Confirm the points that were on the owner's screen as they stand, all of them or none; or
    take that back (``proposed``), for those of them that nobody has answered otherwise since.

    One that was answered meanwhile, or is gone, refuses the whole change: a "no" from another tab
    stays, and the owner looks at what there is now.
    """
    async with _tx(db) as conn:
        _, cycle = await _lock_open(conn, validation_id, owner)
        points = await _all(
            conn, "SELECT * FROM codaf.validation_points WHERE cycle_id = %s", cycle["cycle_id"])
        files = await _all(
            conn, "SELECT file_id, state FROM codaf.validation_files WHERE cycle_id = %s",
            cycle["cycle_id"])
        # Never of a removed clip: nobody is asked about those
        named = [p for p in points if p["point_id"] in set(point_ids)
                 and clip_withdrawn(p, files) is False]
        if state == "confirmed":
            if len(named) != len(set(point_ids)) or any(p["state"] != "proposed" for p in named):
                raise RecordError("points_changed")
            if need_own_look(points) & set(point_ids):
                raise RecordError("point_needs_look")
            change = "reader_title = title, reader_detail = detail"
        else:
            named = [p for p in named if p["source"] == "demo" and p["state"] == "confirmed"
                     and was_edited(p) is False]
            if not named:
                raise RecordError("points_changed")
            change = "reader_title = NULL, reader_detail = NULL"
        await conn.execute(
            f"UPDATE codaf.validation_points SET state = %s, {change}, never_answered = FALSE"  # noqa: S608
            " WHERE point_id = ANY(%s)",
            (state, [p["point_id"] for p in named]),
        )
        for file_id in dict.fromkeys(p["file_id"] for p in named):
            await create_work_for(
                conn, "points_confirmed", cycle_id=cycle["cycle_id"], file_id=file_id)


async def update_point(
    db: DbTarget,
    validation_id: str,
    point_id: str,
    *,
    state: Literal["confirmed", "dismissed"],
    title: str | None = None,
    detail: str | None = None,
    owner: str,
) -> None:
    """Confirm (with or without an edit) or dismiss a point. None leaves a text as it is, but a new
    title for what a demo shows also replaces the reader's detail, which is the longer form of the
    old one; a detail of the partner's stays. The reader's own text is kept, and typing it again
    brings all of it back.
    """
    title = _text("title", title, 200) if title is not None else None
    if detail is not None:
        detail = _text("detail", detail, 2000) if detail.strip() else ""
    async with _tx(db) as conn:
        _, cycle = await _lock_open(conn, validation_id, owner)
        point = await _one(
            conn,
            "SELECT * FROM codaf.validation_points WHERE point_id = %s AND cycle_id = %s",
            point_id, cycle["cycle_id"],
        )
        if point is None:
            raise RecordError("not_found")
        reader = point["reader_title"], point["reader_detail"]
        if point["state"] == "proposed":  # nobody but the reader has written in it yet
            reader = point["title"], point["detail"]
        words = point["title"], point["detail"]
        if title is not None and not _same_words(title, point["title"]):
            again = _same_words(title, reader[0])
            # With no text of the reader's to compare with, only the longer form of the title is
            longer = reader[1] if reader[0] is not None else (
                point["detail"] if _same_words(point["title"], (point["detail"] or "")[:200])
                else None)
            if point["source"] == "partner" or (
                point["detail"] and not _same_words(point["detail"], longer)
            ):
                words = reader[0] if again else title, point["detail"]
            else:
                words = reader if again else (title, None)
        await conn.execute(
            "UPDATE codaf.validation_points SET state = %s, title = %s, detail = %s,"
            " reader_title = %s, reader_detail = %s, never_answered = FALSE WHERE point_id = %s",
            (state, words[0], words[1] if detail is None else detail, *reader, point_id),
        )
        await create_work_for(
            conn, "points_confirmed", cycle_id=cycle["cycle_id"], file_id=point["file_id"]
        )


async def put_back_point(db: DbTarget, validation_id: str, point_id: str, *, owner: str) -> None:
    """Take back a "left out" (#567): what there was before, as far as the record tells it.

    The partner's own words come back as their answer, and a point they added is theirs again. A
    moment in the reader's words has no answer again, also when it was a plain yes before: the
    record cannot tell the two apart, and it is never a yes that nobody gave. ``points_changed``:
    it is not left out, its clip is gone (also for a point the partner added to it), or it was left
    out before the reader's words were kept (#213), so nobody can tell whose words it has.
    """
    async with _tx(db) as conn:
        _, cycle = await _lock_open(conn, validation_id, owner)
        point = await _one(
            conn,
            "SELECT * FROM codaf.validation_points WHERE point_id = %s AND cycle_id = %s",
            point_id, cycle["cycle_id"],
        )
        if point is None:
            raise RecordError("not_found")
        files = await _all(
            conn, "SELECT file_id, state FROM codaf.validation_files WHERE cycle_id = %s",
            cycle["cycle_id"])
        theirs = point["source"] == "partner" or was_edited(point)
        gone = clip_withdrawn(point, files)
        if point["state"] != "dismissed" or point["never_answered"] or gone or (
            point["source"] == "demo" and (gone is None or was_edited(point) is None)
        ):
            raise RecordError("points_changed")
        if theirs:
            await conn.execute(
                "UPDATE codaf.validation_points SET state = 'confirmed' WHERE point_id = %s",
                (point_id,))
        else:
            await conn.execute(
                "UPDATE codaf.validation_points SET state = 'proposed', title = reader_title,"
                " detail = reader_detail, reader_title = NULL, reader_detail = NULL"
                " WHERE point_id = %s",
                (point_id,),
            )
        await create_work_for(
            conn, "points_confirmed", cycle_id=cycle["cycle_id"], file_id=point["file_id"])


# --- Alerts -----------------------------------------------------------------------------------


async def mark_alert_seen(
    db: DbTarget, validation_id: str, alert_id: int, *, owner: str
) -> None:
    async with _tx(db) as conn:
        done = await conn.execute(  # the view only reads the validation: it locks nothing there
            "UPDATE codaf.validation_alerts a SET seen_at = COALESCE(a.seen_at, NOW())"
            " FROM codaf.live_validations v WHERE v.validation_id = a.validation_id"
            " AND a.alert_id = %s AND a.validation_id = %s AND a.launched_by = %s",
            (alert_id, validation_id, owner),
        )
        if done.rowcount == 0:
            raise RecordError("not_found")


# --- Reading ----------------------------------------------------------------------------------


async def get_validation(db: DbTarget, validation_id: str, *, owner: str) -> Snapshot:
    async with acquire_connection(db) as conn:
        row = await _one(
            conn,
            "SELECT * FROM codaf.live_validations WHERE validation_id = %s AND launched_by = %s",
            validation_id, owner,
        )
        if row is None:
            raise RecordError("not_found")
        return (await _snapshots(conn, [row], evidence=True))[0]


async def snapshot_in(
    conn: psycopg.AsyncConnection, validation_id: str, *, owner: str, lock: bool = True
) -> Snapshot:
    """As ``get_validation``, in the caller's transaction and without what each observation cites.
    ``lock``: nobody else changes the validation until that ends."""
    if lock:
        row: Row | None = await _lock(conn, validation_id, owner)
    else:
        row = await _one(
            conn,
            "SELECT * FROM codaf.live_validations WHERE validation_id = %s AND launched_by = %s",
            validation_id, owner)
    if row is None:
        raise RecordError("not_found")
    return (await _snapshots(conn, [row], evidence=False))[0]


async def list_validations(db: DbTarget, *, owner: str) -> list[Snapshot]:
    """The owner's validations, newest first, without what each observation cites."""
    async with acquire_connection(db) as conn:
        rows = await _all(
            conn,
            "SELECT * FROM codaf.live_validations WHERE launched_by = %s"
            " ORDER BY created_at DESC, validation_id",
            owner,
        )
        return await _snapshots(conn, rows, evidence=False)


@dataclass(frozen=True, slots=True)
class Attempt:
    """A validation the owner started, on the list or deleted from it (``list_attempts``)."""

    now: Snapshot  # with what each observation cites when its package is approved
    sent_at: datetime | None  # when its newest package was sent, in any of its checks
    deleted_at: datetime | None
    approved: dict[str, Any] | None  # the manifest of ``now.package`` while that is approved


async def list_attempts(db: DbTarget, *, owner: str) -> list[Attempt]:
    """Every validation the owner started, deleted ones too, newest first as on the list (#605).

    With all that working out the stage needs, as the list does it: a deleted one is
    ``not_found`` in ``get_validation`` and ``get_manifest``, so nothing may be read again.
    """
    async with acquire_connection(db) as conn:
        rows = await _all(
            conn,
            "SELECT * FROM codaf.validations WHERE launched_by = %s"
            " ORDER BY created_at DESC, validation_id",
            owner,
        )
        found = await _snapshots(conn, rows, evidence=False)
        # An approval covers what each observation cites, which the list leaves out
        approved = [now.validation for now in found
                    if now.package is not None and now.package["state"] == "approved"]
        full = {now.validation["validation_id"]: now
                for now in await _snapshots(conn, approved, evidence=True)}
        packages = [now.package["package_id"] for now in full.values() if now.package]
        manifests = {
            p["package_id"]: dict(p["manifest"]) for p in await _all(
                conn, "SELECT package_id, manifest FROM codaf.validation_packages"
                " WHERE package_id = ANY(%s) AND state = 'approved'", packages)
        }
        sent = {
            c["validation_id"]: c["sent_at"] for c in await _all(
                conn, "SELECT validation_id, max(sent_at) AS sent_at FROM codaf.validation_cycles"
                " WHERE validation_id = ANY(%s) GROUP BY validation_id",
                [v["validation_id"] for v in rows])
        }
    attempts = []
    for now in found:
        now = full.get(now.validation["validation_id"], now)
        attempts.append(Attempt(
            now=now, sent_at=sent.get(now.validation["validation_id"]),
            deleted_at=now.validation["deleted_at"],
            approved=manifests.get(now.package["package_id"]) if now.package else None,
        ))
    return attempts


# ``Snapshot.earlier``. Of the evidence only what says why an answer no longer counts, and when in
# a clip it was
_EARLIER = """
SELECT c.validation_id, c.number AS "check", c.checklist, c.commit_sha, c.sent_at,
  c.closed_at, o.observation_id, o.item_id, o.source, o.subject, o.observation,
  jsonb_build_object('user_agent', o.evidence -> 'user_agent',
    'asked_with', o.evidence -> 'asked_with', 'moments', o.evidence -> 'moments',
    'from_check', o.evidence -> 'from_check',
    'row_count', o.evidence -> 'row_count') AS evidence,
  f.name AS file_name, f.kind AS file_kind, f.sha256 AS file_sha256, f.state AS file_state
FROM codaf.validation_cycles c
JOIN codaf.validation_observations o ON o.cycle_id = c.cycle_id
LEFT JOIN codaf.validation_files f ON f.cycle_id = o.cycle_id AND f.file_id = o.subject
WHERE c.validation_id = ANY(%s) AND NOT c.cycle_id = ANY(%s) AND EXISTS (
  SELECT 1 FROM codaf.validation_observations a WHERE a.cycle_id = o.cycle_id
  AND a.item_id = o.item_id AND a.source = o.source AND a.observation = 'contradicts')
ORDER BY c.number, o.observation_id
"""


# Which code an answer is about, by a name that stays the same in the next check: the repository
# (GitHub takes a name in capitals for the same one), or the bytes of a bundle. None once that
# bundle was removed: then what it said, for or against an item, counts for nothing.
_CODE_OF = """(SELECT COALESCE(lower(w.input ->> 'repo'), (
    SELECT CASE WHEN b.state IN ('received', 'checked') THEN b.sha256 END
    FROM codaf.validation_files f JOIN codaf.validation_files b ON b.sha256 = f.sha256
    JOIN codaf.validation_cycles bc ON bc.cycle_id = b.cycle_id
    WHERE f.file_id = w.input ->> 'file_id' AND bc.validation_id = c.validation_id
    ORDER BY bc.number DESC, b.state IN ('received', 'checked') DESC LIMIT 1))
  FROM codaf.validation_work w WHERE w.work_id = o.work_id)"""
# When its commit was last the code under review, up to check {upto}: going back to code that was
# read before may ask no model again. A yes is only about the check that has it: a later one that
# could not read the code has no yes to clear anything with
_NAMED_AT = """COALESCE((SELECT max(w.created_at) FROM codaf.validation_work w
    JOIN codaf.validation_cycles wc ON wc.cycle_id = w.cycle_id
    WHERE wc.validation_id = c.validation_id AND wc.number <= {upto}.number
    AND w.kind = 'repo_review' AND w.input ->> 'commit_sha' = o.subject AND o.source = 'repo'
    AND (o.observation = 'contradicts' OR wc.cycle_id = o.cycle_id)),
  o.observed_at) AS named_at"""
_OBSERVED = f"""
  o.observation_id, o.item_id, o.source, o.subject, o.observation, o.work_id, o.observed_at,
  CASE WHEN %s THEN o.evidence ELSE jsonb_build_object(
    'user_agent', o.evidence -> 'user_agent', 'asked_with', o.evidence -> 'asked_with',
    'from_check', o.evidence -> 'from_check', 'said', o.evidence -> 'said',
    'ask_again', o.evidence -> 'ask_again', 'moments_to_come', o.evidence -> 'moments_to_come')
  END || CASE WHEN o.source = 'repo' THEN jsonb_build_object('code_of', {_CODE_OF})
    ELSE '{{}}' END AS evidence
FROM codaf.validation_observations o JOIN codaf.validation_cycles c USING (cycle_id)
"""  # noqa: S608 - constants
_OBSERVATIONS = f"""
SELECT o.cycle_id, {_NAMED_AT.format(upto='c')}, {_OBSERVED}
WHERE o.cycle_id = ANY(%s) ORDER BY o.observation_id
"""  # noqa: S608 - constants
_CODE_BEFORE = f"""
SELECT n.cycle_id AS for_cycle, c.number, NOT EXISTS (
    SELECT 1 FROM codaf.validation_cycles y WHERE y.validation_id = n.validation_id
    AND y.origin = 'renewal' AND y.number > c.number AND y.number <= n.number) AS this_year,
  {_NAMED_AT.format(upto='n')},
  {_OBSERVED}
JOIN codaf.validation_cycles n ON n.validation_id = c.validation_id AND n.number > c.number
WHERE n.cycle_id = ANY(%s) AND o.source = 'repo' AND o.observation <> 'unusable'
ORDER BY named_at, o.observed_at, o.observation_id
"""  # noqa: S608 - constants


def _code_of(cycle: Row, files: Sequence[Row]) -> str | None:
    """The same name for the code that a check looks at."""
    return str(cycle["repo"]).lower() if cycle["repo"] else next(
        (f["sha256"] for f in files if f["file_id"] == cycle["source_file_id"]), None)


def _with_the_code_before(
    cycle: Row, files: Sequence[Row], own: Sequence[Row], before: Sequence[Row]
) -> list[Row]:
    """The answers of a check, ``own``, with what the checks before it last found against an item
    in the code named now, and in any code (``before``: oldest first). That is read each time and
    not taken from copies, so nothing that starts a check or names other code can forget it, and
    ``status.counting`` says what of it counts. A copy is only for the same commit.

    It is asked again, but not of a bundle that was read since the last yearly check: another
    upload of the same bytes is no new try (#533)."""
    items = {i.id for i in load_ref(cycle["checklist"])[0].items} if cycle["checklist"] else set()
    code, last = _code_of(cycle, files), dict[tuple[str, bool], Row]()
    for o in before:
        about = o["evidence"]["code_of"]
        if about is not None and o["item_id"] in items:
            last |= {(o["item_id"], same): o for same in {False, about == code}}
    found = {o["observation_id"]: o for o in last.values() if o["observation"] == "contradicts"}
    return [*({**o, "evidence": {
        **o["evidence"], "from_check": o["evidence"].get("from_check") or o["number"],
        "ask_again": cycle["source_file_id"] is None or not o["this_year"],
    }} for _, o in sorted(found.items())), *(
        o for o in own if o["source"] != "repo" or o["observation"] != "contradicts"
        or not o["evidence"].get("from_check") or o["subject"] == cycle["commit_sha"])]


async def _snapshots(
    conn: psycopg.AsyncConnection, validations: Sequence[Row], *, evidence: bool,
    cycle_id: str | None = None,
) -> list[Snapshot]:
    """The same few queries for one validation as for all of them. ``cycle_id``: that cycle in
    place of the newest."""
    ids = [v["validation_id"] for v in validations]
    cycles = {
        c["validation_id"]: c
        for c in await _all(
            conn,
            "SELECT DISTINCT ON (validation_id) *, MAX(number) FILTER (WHERE sent_at IS NOT NULL)"
            " OVER (PARTITION BY validation_id) AS last_sent FROM codaf.validation_cycles"
            " WHERE validation_id = ANY(%s) AND (%s::text IS NULL OR cycle_id = %s)"
            " ORDER BY validation_id, number DESC",
            ids, cycle_id, cycle_id,
        )
    }
    cycle_ids = [c["cycle_id"] for c in cycles.values()]

    async def by(key: str, query: str, *args: Any) -> dict[str, list[Row]]:
        grouped: dict[str, list[Row]] = {}
        for row in await _all(conn, query, *args):
            grouped.setdefault(row[key], []).append(row)
        return grouped

    facts = await by(
        "cycle_id", "SELECT * FROM codaf.validation_facts WHERE cycle_id = ANY(%s)", cycle_ids
    )
    files = await by(
        "cycle_id",
        "SELECT * FROM codaf.validation_files WHERE cycle_id = ANY(%s)"
        " ORDER BY received_at, file_id",
        cycle_ids,
    )
    points = await by(
        "cycle_id",
        "SELECT * FROM codaf.validation_points WHERE cycle_id = ANY(%s)"
        " ORDER BY start_s NULLS LAST, created_at, point_id",
        cycle_ids,
    )
    observations = await by("cycle_id", _OBSERVATIONS, evidence, cycle_ids)
    code_before = await by("for_cycle", _CODE_BEFORE, evidence, cycle_ids)
    work = await by(
        "cycle_id",
        "SELECT * FROM codaf.validation_work WHERE cycle_id = ANY(%s)"
        " ORDER BY created_at, work_id",
        cycle_ids,
    )
    alerts = await by(
        "validation_id",
        "SELECT * FROM codaf.validation_alerts WHERE validation_id = ANY(%s)"
        " AND seen_at IS NULL ORDER BY alert_id",
        ids,
    )
    packages = await by(
        "cycle_id",
        "SELECT DISTINCT ON (cycle_id) package_id, cycle_id, manifest_sha256, state, approved_at,"
        " written_at, outbox_path, zip_sha256, created_at FROM codaf.validation_packages"
        " WHERE cycle_id = ANY(%s) ORDER BY cycle_id, created_at DESC, package_id",
        cycle_ids,
    )
    questions = await by(
        "cycle_id",
        "SELECT * FROM codaf.validation_questions WHERE cycle_id = ANY(%s) ORDER BY position",
        cycle_ids,
    )
    earlier = await by("validation_id", _EARLIER, ids, cycle_ids) if evidence else {}
    not_real = await by(
        "validation_id",
        "SELECT * FROM codaf.validation_not_real WHERE validation_id = ANY(%s)"
        " ORDER BY sha256, start_s NULLS FIRST, page NULLS FIRST",
        ids,
    )
    wordings = await by(
        "validation_id",
        "SELECT validation_id, sha256, verdicts FROM codaf.validation_wordings"
        " WHERE validation_id = ANY(%s)",
        ids,
    )
    found = [
        _snapshot(
            v, c, facts.get(c["cycle_id"], []), files.get(c["cycle_id"], []),
            points.get(c["cycle_id"], []), _with_the_code_before(
                c, files.get(c["cycle_id"], []), observations.get(c["cycle_id"], []),
                code_before.get(c["cycle_id"], [])),
            work.get(c["cycle_id"], []), alerts.get(v["validation_id"], []),
            next(iter(packages.get(c["cycle_id"], [])), None),
            earlier.get(v["validation_id"], []), questions.get(c["cycle_id"], []),
            not_real.get(v["validation_id"], []), wordings.get(v["validation_id"], []),
        )
        for v in validations
        if (c := cycles.get(v["validation_id"])) is not None
    ]
    # Also for the list and the chat agent, so that all of them say the same (#510)
    return [
        replace(now, read_in_files=await _texts_read(conn, now.validation["validation_id"]))
        if now.is_open and any(f["state"] == "checked" for f in now.files) else now
        for now in found
    ]


async def _texts_read(conn: psycopg.AsyncConnection, validation_id: str) -> list[Row]:
    """All that readers ever wrote about a file of this validation, in any check, by the file's
    contents: a new check copies a clip and not every answer about it, and a clip can be uploaded
    twice. A row has the point, or the evidence of an answer. Not the words of the partner. Of
    points that a later read replaced only the ``kinds`` at their second are left (#525).

    On purpose not ``compared.counting``, which picks the answers that count: one that was replaced,
    or is about an item that no longer applies, still says what can be seen in the file."""
    points = await _all(
        conn,
        "SELECT f.sha256, p.* FROM codaf.validation_points p JOIN codaf.validation_files f"
        " ON f.file_id = COALESCE(p.file_id, p.withdrawn_file_id)"
        " JOIN codaf.validation_cycles c ON c.cycle_id = f.cycle_id"
        " WHERE c.validation_id = %s AND p.source = 'demo'",
        validation_id,
    )
    answers = await _all(
        conn,
        "SELECT DISTINCT f.sha256, f.media_type = 'application/pdf' AS has_pages, o.evidence"
        " FROM codaf.validation_observations o"
        " JOIN codaf.validation_files f ON f.file_id = o.subject"
        " JOIN codaf.validation_cycles c ON c.cycle_id = f.cycle_id"
        " WHERE c.validation_id = %s AND o.source = ANY(%s)",
        validation_id, list(FILE_SOURCE.values()),
    )
    replaced = await _all(
        conn,
        "SELECT f.sha256, w.input -> 'seen_before' AS seen FROM codaf.validation_work w"
        " JOIN codaf.validation_files f ON f.file_id = w.input ->> 'file_id'"
        " JOIN codaf.validation_cycles c ON c.cycle_id = w.cycle_id"
        " WHERE c.validation_id = %s AND w.kind = 'read_demo' AND w.input ? 'seen_before'",
        validation_id,
    )
    return [
        {"sha256": p["sha256"], "has_pages": False, "evidence": None, "start_s": p["start_s"],
         "texts": [
             p["evidence_text"], p["reader_title"], p["reader_detail"],
             *((p["title"], p["detail"]) if not was_edited(p) else ()),
         ]} for p in points
    ] + [{**a, "start_s": None, "texts": []} for a in answers] + [
        {"sha256": r["sha256"], "has_pages": False, "evidence": None, "texts": [], **seen}
        for r in replaced for seen in r["seen"]
    ]


def _snapshot(
    validation: Row,
    cycle: Row,
    facts: list[Row],
    files: list[Row],
    points: list[Row],
    observations: list[Row],
    work: list[Row],
    alerts: list[Row],
    package: Row | None = None,
    earlier: Sequence[Row] = (),
    questions: Sequence[Row] = (),
    not_real: Sequence[Row] = (),
    wordings: Sequence[Row] = (),
) -> Snapshot:
    checklist, sha256 = load_ref(cycle["checklist"]) if cycle["checklist"] else (None, None)
    checked = [f for f in files if f["state"] == "checked"]
    basis = Basis(
        facts={f["fact_id"]: f["value"] for f in facts},
        checked_files=frozenset(f["file_id"] for f in checked),
        commit_sha=cycle["commit_sha"],
        user_agent_product=validation["user_agent_product"],
        commit_is_known=cycle["commit_sha"] is not None,
        code=_code_of(cycle, files),
    )
    if not basis.commit_is_known:
        basis = replace(basis, commit_sha=next((
            o.subject for o in counting(map(Observation.of, observations), basis)
            if o.source == "repo" and o.evidence.get("code_of") == basis.code), None))
    results = evaluate(
        checklist.items if checklist else (),
        map(Observation.of, observations),
        basis,
    )
    sendable, stops = can_send(
        checked_kinds={f["kind"] for f in checked},
        track_confirmed=validation["track_confirmed_at"] is not None,
        expectations_confirmed=validation["expectations_confirmed_at"] is not None,
    )
    now = Snapshot(
        validation=validation, cycle=cycle, checklist=checklist,
        checklist_sha256=sha256, checklist_changed=sha256 != cycle["checklist_sha256"],
        facts={f["fact_id"]: f for f in facts}, files=files, points=points,
        observations=observations, work=work, alerts=alerts, package=package,
        basis=basis, results=results, score=score(results), can_send=sendable, stops=stops,
        earlier=earlier, questions=questions, not_real=not_real,
        wordings=wordings,
    )
    now = compared.with_known_words(now)
    if compared.being_read(now):
        now = replace(now, can_send=False, stops=[*stops, "still_checking"])
    return now


async def request_check(db: DbTarget, validation_id: str, *, owner: str) -> list[str]:
    """The owner pressed Check: create work for everything that is not settled yet."""
    async with _tx(db) as conn:
        validation, cycle = await _lock_open(conn, validation_id, owner)
        now = (await _snapshots(conn, [validation], evidence=False))[0]
        await conn.execute(
            "UPDATE codaf.validation_work SET state = 'cancelled', waiting_for = NULL,"
            " due_at = NULL, updated_at = NOW() WHERE work_id = ANY(%s)",
            ([w["work_id"] for w in compared.answered_against(now)],),
        )
        # Do not leave the owner waiting out a pause after an error, of the row or of one item in
        # it. Logs that only have no rows yet keep their hour. A look more by the owner takes
        # none of the row's own (``polls``), or pressing Check often would end its day early.
        await conn.execute(
            "UPDATE codaf.validation_work SET state = 'ready', waiting_for = NULL, due_at = NULL,"
            " polls = CASE WHEN error_code IS NULL THEN GREATEST(polls - 1, 0) ELSE polls END,"
            " updated_at = NOW() WHERE cycle_id = %s AND state = 'waiting'"
            " AND waiting_for = 'time' AND (error_code IS NOT NULL"
            " OR COALESCE(input -> 'failed_items', '{}') <> '{}')",
            (cycle["cycle_id"],),
        )
        return await create_work_for(conn, "check", cycle_id=cycle["cycle_id"])


def check_would(now: Snapshot) -> set[str] | None:
    """The kinds of work that Check would start now; None while some goes on, or waits to."""
    waiting = [w for w in now.work if w["state"] == "waiting"]
    if not now.is_open or any(w["state"] in ("ready", "running") for w in now.work) or any(
        w["error_code"] or w.get("waiting_for") == "owner" for w in waiting
    ):
        return None
    # Logs that only have no rows yet keep their hour
    over = {w["work_id"] for w in compared.answered_against(now)}
    asleep = {(w["kind"], w["input"].get("target")) for w in waiting
              if not w["input"].get("failed_items") and w.get("work_id") not in over}
    return {
        kind for kind, given in _plan("check", now, None, None)
        if (kind, given["target"]) not in asleep
    }


# --- Packages ---------------------------------------------------------------------------------
# For ``package.py`` only, which decides what may be approved and sent.


@dataclass(frozen=True, slots=True)
class HeldForPackage:
    """The owner's validation, locked: the owner's changes wait until the block ends. An answer
    from a reader (``add_observation``) takes no lock, so it can still be stored meanwhile."""

    conn: psycopg.AsyncConnection
    now: Snapshot
    outbox: str  # the volume in use


@contextlib.asynccontextmanager
async def hold_for_package(
    db: DbTarget,
    validation_id: str,
    *,
    owner: str,
    private_override: str | None = None,
    outbox_override: str | None = None,
    hold_settings: bool = True,
) -> AsyncIterator[HeldForPackage]:
    """One transaction with the owner's validation and, unless told not to, the settings held.

    The volumes in use (the deploy's overrides, else the saved settings) are checked too: neither
    may ever have had the other's role.
    """
    async with _tx(db) as conn:
        async with _not_for_long(conn):
            if hold_settings:
                await _hold_settings(conn)
            validation = await _lock(conn, validation_id, owner)
        _, outbox = await volumes_in_use(conn, private_override, outbox_override)
        now = (await _snapshots(conn, [validation], evidence=True))[0]
        yield HeldForPackage(conn, now, outbox)


@contextlib.asynccontextmanager
async def own_connection(pool: AsyncConnectionPool) -> AsyncIterator[psycopg.AsyncConnection]:
    """A new connection to the pool's database that is not one of the pool's, for a long hold."""
    source: Any = pool.conninfo
    if callable(source):  # Lakebase: a fresh password each time
        source = source()
        source = await source if inspect.isawaitable(source) else source
    conn = await psycopg.AsyncConnection.connect(source, autocommit=True, connect_timeout=30)
    try:
        yield conn
    finally:
        await conn.close()


# A package ``p`` of a validation that is on the list: of a deleted one it is not_found (#605)
_OF_LIVE: Final = """EXISTS (SELECT 1 FROM codaf.validation_cycles c
  JOIN codaf.live_validations v USING (validation_id) WHERE c.cycle_id = p.cycle_id)"""


async def get_manifest(db: DbTarget, package_id: str, *, owner: str) -> dict[str, Any]:
    """The manifest as it was approved. Once a package is sent, this is what was sent."""
    async with acquire_connection(db) as conn:
        row = await _one(
            conn,
            "SELECT p.manifest FROM codaf.validation_packages p"  # noqa: S608 - a constant
            f" WHERE p.package_id = %s AND p.launched_by = %s AND {_OF_LIVE}",
            package_id, owner,
        )
    if row is None:
        raise RecordError("not_found")
    return dict(row["manifest"])


async def keep_not_real(
    held: HeldForPackage, sha256: str, start_s: int | None, page: int | None,
    kinds: Sequence[str], *, not_real: bool,
) -> None:
    """The partner looked at this place of a file and says that it holds no real token, or takes
    that back. Together with what they said about it before."""
    place = held.now.validation["validation_id"], sha256, start_s, page
    if not not_real:
        await held.conn.execute(
            "DELETE FROM codaf.validation_not_real WHERE validation_id = %s AND sha256 = %s"
            " AND start_s IS NOT DISTINCT FROM %s AND page IS NOT DISTINCT FROM %s", place)
        return
    said = {k for row in held.now.not_real
            if (row["sha256"], row["start_s"], row["page"]) == place[1:] for k in row["kinds"]}
    await held.conn.execute(
        "INSERT INTO codaf.validation_not_real (validation_id, sha256, start_s, page, kinds,"
        " team_id, launched_by, factory_id) SELECT %s, %s, %s, %s, %s, team_id, launched_by,"
        " factory_id FROM codaf.live_validations WHERE validation_id = %s"
        " ON CONFLICT (validation_id, sha256, start_s, page)"
        " DO UPDATE SET kinds = EXCLUDED.kinds, said_at = NOW()",
        (*place, sorted({*kinds, *said}), place[0]),
    )


async def approve_package(
    held: HeldForPackage, manifest: Mapping[str, Any], manifest_sha256: str
) -> str:
    """Record what the owner approved. An earlier approval stays as a row, and no longer counts."""
    if not held.now.is_open:
        raise RecordError("no_open_cycle")
    package_id = _new_id()
    # Not NOW(), which is when this transaction began, maybe before one it then waited for: the
    # newest approval must be the one that was made last
    clock = await _one(held.conn, "SELECT clock_timestamp() AS now")
    when = clock["now"] if clock else None
    await _insert(
        held.conn, "validation_packages", held.now.validation, package_id=package_id,
        cycle_id=held.now.cycle["cycle_id"], manifest=Jsonb(dict(manifest)),
        manifest_sha256=manifest_sha256, state="approved", approved_at=when, created_at=when,
    )
    return package_id


async def begin_package_write(
    held: HeldForPackage, outbox_path: str, zip_sha256: str
) -> tuple[Any, bool]:
    """Record where the approved package is about to go, and since when. Commit this before writing
    there, so a crash can forget neither that the volume was an outbox nor that a zip may land.

    In an ``approved`` row ``written_at`` means just that: a write began then, and is not known to
    have ended. Returns it, and whether no earlier write of this package was still noted.
    """
    await _claim_role(held.conn, held.outbox, "outbox")
    clock = await _one(held.conn, "SELECT clock_timestamp() AS now")
    began = clock["now"] if clock else None
    await _change_approved(
        held, "outbox_path = %s, zip_sha256 = %s, outbox_removed_at = NULL, written_at = %s",
        outbox_path, zip_sha256, began,
    )
    return began, held.now.package is not None and held.now.package["written_at"] is None


async def end_package_write(db: DbTarget, package_id: str, began: Any, *, owner: str) -> None:
    """The write that began then has ended, and the package was not recorded as sent. Its zip may
    be there. ``not_found`` if it was sent after all, or if another write began since."""
    async with _tx(db) as conn:
        done = await conn.execute(
            "UPDATE codaf.validation_packages p SET written_at = NULL"  # noqa: S608 - a constant
            " WHERE p.package_id = %s AND p.launched_by = %s AND p.state = 'approved'"
            f" AND p.written_at = %s AND {_OF_LIVE}",
            (package_id, owner, began),
        )
        if done.rowcount == 0:
            raise RecordError("not_found")


async def was_sent(held: HeldForPackage, manifest_sha256: str) -> bool:
    """The validation's package with this manifest was sent, in this check or an earlier one."""
    return await _one(
        held.conn,
        "SELECT 1 AS sent FROM codaf.validation_packages p"
        " JOIN codaf.validation_cycles c USING (cycle_id)"
        " WHERE c.validation_id = %s AND p.manifest_sha256 = %s AND p.state = 'written' LIMIT 1",
        held.now.validation["validation_id"], manifest_sha256,
    ) is not None


async def unsent_packages(db: DbTarget, validation_id: str, *, owner: str) -> list[Row]:
    """Packages of any cycle that were not sent, but that a failed send may have left in an outbox.

    ``write_began_ago``: seconds since a write to that path began that is not known to have ended.
    Never the path of a sent one: before #375 was done, all packages of a cycle had the same path.
    """
    async with acquire_connection(db) as conn:
        rows = await _all(
            conn,
            "SELECT p.package_id, p.outbox_path, EXTRACT(EPOCH FROM clock_timestamp()"
            " - p.written_at)::float8 AS write_began_ago FROM codaf.live_validations v"
            " LEFT JOIN (codaf.validation_cycles c JOIN codaf.validation_packages p"
            " ON p.cycle_id = c.cycle_id AND p.state = 'approved' AND p.outbox_path IS NOT NULL"
            " AND p.outbox_removed_at IS NULL AND NOT EXISTS"
            " (SELECT 1 FROM codaf.validation_packages sent"
            " WHERE sent.outbox_path = p.outbox_path AND sent.state = 'written'))"
            " ON c.validation_id = v.validation_id"
            " WHERE v.validation_id = %s AND v.launched_by = %s"
            " ORDER BY p.created_at, p.package_id",
            validation_id, owner,
        )
    if not rows:
        raise RecordError("not_found")
    return [row for row in rows if row["package_id"] is not None]


@contextlib.asynccontextmanager
async def hold_unsent(
    db: DbTarget, validation_id: str, *, owner: str
) -> AsyncIterator[tuple[psycopg.AsyncConnection, Snapshot, list[Row]]]:
    """The validation, locked so that no send can begin to write, and its ``unsent_packages``."""
    async with _tx(db) as conn:
        async with _not_for_long(conn):
            validation = await _lock(conn, validation_id, owner)
        now = (await _snapshots(conn, [validation], evidence=True))[0]
        yield conn, now, await unsent_packages(conn, validation_id, owner=owner)


async def mark_package_removed(conn: psycopg.AsyncConnection, outbox_path: str) -> None:
    """The zip at ``outbox_path`` is gone, and no write can bring it back."""
    await conn.execute(
        "UPDATE codaf.validation_packages SET outbox_removed_at = NOW()"
        " WHERE outbox_path = %s AND state = 'approved' AND outbox_removed_at IS NULL",
        (outbox_path,),
    )


async def mark_package_written(held: HeldForPackage) -> None:
    """The package is in the outbox: record that, and that its cycle was sent, as one change."""
    await _change_approved(held, "state = 'written', written_at = clock_timestamp()")
    if not await mark_sent(
        held.conn, held.now.cycle["cycle_id"], owner=held.now.validation["launched_by"]
    ):
        raise RecordError("no_open_cycle")


async def _change_approved(held: HeldForPackage, change: str, *args: Any) -> None:
    done = await held.conn.execute(
        "UPDATE codaf.validation_packages SET "  # noqa: S608 - fixed text from this file
        + change + " WHERE package_id = %s AND state = 'approved'",
        (*args, held.now.package["package_id"] if held.now.package else None),
    )
    if done.rowcount == 0:
        raise RecordError("not_approved")


# --- Which background work ----------------------------------------------------------------------


async def _cancel(
    conn: psycopg.AsyncConnection,
    cycle_id: str,
    *,
    kinds: Collection[str] | None = None,
    file_id: str | None = None,
) -> None:
    """End rows that have not started. A running one finds its file or cycle gone when it ends."""
    await conn.execute(
        "UPDATE codaf.validation_work SET state = 'cancelled', waiting_for = NULL,"
        " updated_at = NOW() WHERE cycle_id = %s AND state IN ('waiting', 'ready')"
        " AND (%s::text[] IS NULL OR kind = ANY(%s::text[]))"
        " AND (%s::text IS NULL OR input ->> 'file_id' = %s::text)",
        (cycle_id, *[list(kinds) if kinds is not None else None] * 2, file_id, file_id),
    )


# The input of a live row ``w`` once it also has the items of ``more``
_TAKES_ON = """w.input || jsonb_build_object('item_ids', (
    SELECT jsonb_agg(DISTINCT i) FROM jsonb_array_elements(
      COALESCE(w.input -> 'item_ids', '[]') || ({more} -> 'item_ids')) AS i))
  || jsonb_strip_nulls(jsonb_build_object('asked_with', {more} -> 'asked_with'))
  || CASE WHEN w.state = 'running' THEN '{{"again": true}}'::jsonb ELSE '{{}}'::jsonb END"""


async def _note_named(conn: psycopg.AsyncConnection, validation: Row, cycle: Row) -> None:
    """Keep that this commit is named now, where no new row looks at it: every item has its answer,
    or a row from before still reads it. It is the last code from now on (``_NAMED_AT``). Nothing
    else goes by a row that was cancelled."""
    await _insert(
        conn, "validation_work", validation, work_id=_new_id(), cycle_id=cycle["cycle_id"],
        kind="repo_review", state="cancelled",
        input=Jsonb({**_source_input(cycle), "item_ids": []}))


def _source_input(cycle: Row) -> dict[str, Any]:
    """What a ``repo_review`` row reads. ``target`` is what makes two live rows the same work."""
    where = cycle["repo"] or cycle["source_file_id"]
    return {
        "repo": cycle["repo"], "file_id": cycle["source_file_id"],
        "commit_sha": cycle["commit_sha"], "checklist": cycle["checklist"],
        "target": f"{cycle['checklist']}|{where}|{cycle['commit_sha'] or 'newest'}",
    }


def _items_to_check(
    now: Snapshot, source: str, subject: str | None, *, everything: bool,
    only: Collection[str] | None = None,
) -> list[str]:
    """Items that ``source`` can prove or speak against, that count, and that asking about again
    could change something for (``compared.py``).

    All of them, or those not settled yet, those never compared with this ``subject`` (the file, the
    commit; None for the logs) and those asked about before the partner changed their words. With
    ``only``, those of them whose answer is missing or old.
    What another file or source says about an item is no reason to leave it out: this one may
    contradict it.
    """
    compared_before = compared.compared(now, source, subject)
    same = compared.answered(now, source, subject)
    otherwise = compared.asked_otherwise(now, source, subject)
    wanted = []
    for r in now.results:
        item: Item = r.item
        if r.status == "not_applicable" or not any(source in group for group in item.proof):
            continue
        if item.id in same:
            continue
        never = item.id not in compared_before
        if only is not None:
            # A search of the logs is no more out of date for one of these than for the others
            if item.id in only and (never or source != "log"):
                wanted.append(item.id)
        elif (
            everything or never or item.id in otherwise or r.status in ("failed", "conflict")
            or any(source in group for group in r.unmet)
        ):
            wanted.append(item.id)
    return wanted


def _plan(
    event: Event, now: Snapshot, file_id: str | None, only: Collection[str] | None
) -> list[tuple[str, dict[str, Any]]]:
    """Which rows an event calls for, and what each one reads."""
    cycle, ref = now.cycle, now.cycle["checklist"]
    checked = {f["file_id"]: f for f in now.files if f["state"] == "checked"}

    def one_file(kind: str, fid: str) -> tuple[str, dict[str, Any]]:
        return kind, {"file_id": fid, "target": fid}

    def read_file(fid: str, everything: bool) -> list[tuple[str, dict[str, Any]]]:
        """Compare one checked file with the checklist, once a track is confirmed."""
        source = compared.source_of(checked[fid])
        if source is None:
            return []
        items = _items_to_check(now, source, fid, everything=everything, only=only)
        kind = "match_evidence" if source == "demo" else "read_diagram"
        given = {"file_id": fid, "checklist": ref, "target": f"{ref}|{fid}", "item_ids": items,
                 "asked_with": compared.asked_with(now, source, fid)}
        return [(kind, given)] if items else []

    def review(everything: bool) -> list[tuple[str, dict[str, Any]]]:
        ready = cycle["repo"] is not None or cycle["source_file_id"] in checked
        items = _items_to_check(
            now, "repo", cycle["commit_sha"], everything=everything, only=only
        ) if ready else []
        given = {**_source_input(cycle), "item_ids": items,
                 "asked_with": compared.asked_with(now, "repo", cycle["commit_sha"])}
        return [("repo_review", given)] if items else []

    def first_review() -> list[tuple[str, dict[str, Any]]]:
        """With the partner's first file in a yearly check. The date alone starts no review: it
        costs a model call for most items, and the partner may never come back (#531). What a
        press on Check had looked at before is not looked at again."""
        if cycle["origin"] != "renewal":
            return []
        had = {i for w in now.work if w["kind"] == "repo_review"
               for i in w["input"].get("item_ids") or ()}
        return [
            (kind, {**given, "item_ids": items}) for kind, given in review(False)
            if (items := [i for i in given["item_ids"] if i not in had])
        ]

    def search_logs(everything: bool) -> list[tuple[str, dict[str, Any]]]:
        product = now.validation["user_agent_product"]
        # Only what a query can decide; without a User-Agent, only what is not found by it
        items = [
            i for i in _items_to_check(now, "log", None, everything=everything, only=only)
            if compared.log_can_tell(now, i)
        ]
        given = {"user_agent": product, "checklist": ref, "target": f"{ref}|{product or ''}",
                 "item_ids": items}
        return [("log_check", given)] if items else []

    def propose(*, again: bool = True) -> list[tuple[str, dict[str, Any]]]:
        """Once the expectations are confirmed and a demo was read, and no track is there. Without
        ``again`` not if the newest suggestion was asked for with the same moments and words."""
        said = now.validation["expectations_confirmed_at"] is not None
        if ref is not None or not said or not compared.moments_that_count(now):
            return []
        asked = compared.track_asked_with(now)
        newest = [w["input"].get("asked_with") for w in now.work if w["kind"] == "propose_track"]
        return [] if not again and newest[-1:] == [asked] else [
            ("propose_track", {"target": "", "asked_with": asked})]

    def compare_moments(fid: str) -> list[tuple[str, dict[str, Any]]]:
        """What a change of a clip's moments calls for: only the answers that were about others, or
        that nobody asked for yet. Nothing, if no moment changed (#567)."""
        # One that has not ended and is about other moments: its answers will be the newest, and
        # older ones about the moments as they are would not count any more. So it takes on these
        # moments, and a running one runs once more (``create_work_for``)
        asked = compared.asked_with(now, "demo", fid)
        ending = [
            w for w in now.work
            if w["kind"] == "match_evidence" and w["input"].get("file_id") == fid
            and w["state"] in ("ready", "running", "waiting")
            and (w["input"].get("asked_with") or "").partition(":")[0] != asked.partition(":")[0]]
        if ending:
            items = sorted({i for w in ending for i in w["input"].get("item_ids") or []})
            return [("match_evidence", {"file_id": fid, "checklist": ref, "target": f"{ref}|{fid}",
                                        "item_ids": items, "asked_with": asked})]
        if compared.moments_are_asked_about(now, fid):
            return []
        known = compared.compared(now, "demo", fid)
        return [
            (kind, {**given, "item_ids": items}) for kind, given in read_file(fid, True)
            if (items := [i for i in given["item_ids"] if i not in known])
        ]

    if event == "file_received" and file_id is not None:
        return [one_file("check_file", file_id), *(first_review() if len(now.files) == 1 else [])]
    if event == "file_checked" and file_id in checked:
        kind = checked[file_id]["kind"]
        if kind == "demo":
            if not compared.moments_settled(now, file_id):
                return [one_file("read_demo", file_id)]
            # It was here before, and has its moments again (``_take_moments``)
            return propose(again=False) + read_file(file_id, True)
        if kind == "repo_bundle":
            return review(True) if cycle["source_file_id"] == file_id else []
        return read_file(file_id, True)
    if event == "source_set":
        return review(True)
    if event == "user_agent_set":
        return search_logs(True)
    if event == "expectations_confirmed":
        return propose()
    if event == "points_confirmed":
        # Also once they are read, whatever the partner says to them (#567). Dismissing them all
        # counts as well: the clip can still speak against an item
        return propose(again=False) + (compare_moments(file_id) if file_id in checked else [])
    if event not in ("track_confirmed", "cycle_copied", "check", "items_count_again"):
        return []

    plan = [row for fid in checked for row in read_file(fid, False)]
    # Before the first file of a yearly check, only a press on Check starts it (``first_review``)
    if event == "check" or cycle["origin"] != "renewal" or now.files:
        plan += review(False)
    plan += search_logs(False)
    if event == "check":
        plan += [one_file("check_file", f["file_id"])
                 for f in now.files if f["state"] == "received"]
        # A demo copied from the cycle before brought its points along, so it was read already
        read = {w["input"].get("file_id") for w in now.work
                if w["kind"] == "read_demo" and w["state"] == "done"}
        read |= {p["file_id"] for p in now.points if p["source"] == "demo"}
        plan += [one_file("read_demo", fid) for fid, f in checked.items()
                 if f["kind"] == "demo" and fid not in read]
        plan += propose()
    return plan


# --- RUNNER_ONLY: no owner is checked below this line -----------------------------------------
# For the background runner, and for the functions above once they have checked the owner.


async def open_renewal(db: DbTarget, validation_id: str) -> str | None:
    """The runner's yearly check: a new cycle when ``next_check_at`` has passed, else None.

    With a cycle already open, that one becomes the fresh check, and the date is cleared. What it
    brought along from an earlier one is asked again; its files and questions stay. A new cycle
    waits for the partner's new demo, but the logs are searched by themselves, as in every check:
    nothing else would ever start that, because the partner type and the User-Agent are there
    already (#531). The newest commit is reviewed with the partner's first upload, or Check.
    """
    async with _tx(db) as conn:
        validation = await _lock(conn, validation_id, _RUNNER)
        due = await conn.execute(
            "UPDATE codaf.live_validations SET next_check_at = NULL"
            " WHERE validation_id = %s AND next_check_at <= NOW()",
            (validation_id,),
        )
        if due.rowcount == 0:
            return None
        previous = await _newest_cycle(conn, validation_id)
        if previous["sent_at"] is None and previous["closed_at"] is None:
            now = (await _snapshots(conn, [validation], evidence=False))[0]
            if any(o["evidence"].get("from_check") and o["source"] != "partner"
                   for o in now.observations):  # also of an item that may apply again later
                await _ask_everything_again(conn, previous["cycle_id"])
                await raise_alert(conn, previous["cycle_id"], "lapsed")
                await create_work_for(conn, "cycle_copied", cycle_id=previous["cycle_id"])
            return None
        track = validation["track"]
        checklist, sha256 = load_checklist(track, current_version(track))
        cycle_id = await _next_cycle(
            conn, validation, previous, origin="renewal", checklist=checklist.ref,
            checklist_sha256=sha256,
        )
        await _forget_wordings(conn, validation_id)
        await raise_alert(conn, cycle_id, "renewal_started")
        await create_work_for(conn, "cycle_copied", cycle_id=cycle_id)
        return cycle_id


async def _clip_seconds(conn: psycopg.AsyncConnection, cycle_id: str) -> float:
    """How long the clips that count are together, whatever each was uploaded as."""
    row = await _one(
        conn,
        "SELECT COALESCE(SUM(duration_s), 0) AS total FROM codaf.validation_files"
        " WHERE cycle_id = %s AND state = 'checked'",
        cycle_id,
    )
    assert row is not None
    return float(row["total"])


async def mark_file_checked(
    db: DbTarget,
    file_id: str,
    *,
    media_type: str,
    duration_s: float | None = None,
    has_sound: bool | None = None,
) -> bool:
    """False when the file is no longer waiting to be checked, such as after its removal, or when it
    is a clip that would make the demo too long, and is rejected.

    The validation is locked, so of two clips that only fit alone, the second is refused. Only whole
    seconds count: an export of "15 minutes" is often a few hundredths longer.
    """
    async with _tx(db) as conn:
        _, cycle, _ = await _lock_file(conn, file_id)
        if duration_s is not None:
            total = await _clip_seconds(conn, cycle["cycle_id"]) + duration_s
            if total >= MAX_DEMO_SECONDS + 1:
                await conn.execute(
                    "UPDATE codaf.validation_files SET state = 'rejected', media_type = %s,"
                    " duration_s = %s, reject_code = 'demos_too_long', checked_at = NOW()"
                    " WHERE file_id = %s AND state = 'received'",
                    (media_type, duration_s, file_id),
                )
                return False
        done = await conn.execute(
            "UPDATE codaf.validation_files SET state = 'checked', media_type = %s,"
            " duration_s = %s, checked_at = NOW() WHERE file_id = %s AND state = 'received'",
            (media_type, duration_s, file_id),
        )
        if done.rowcount == 0:
            return False
        if has_sound is not None:  # kept with the check that found it; see clip_has_sound
            await conn.execute(
                "UPDATE codaf.validation_work SET input = input || %s"
                " WHERE cycle_id = %s AND kind = 'check_file' AND input ->> 'file_id' = %s",
                (Jsonb({"has_sound": has_sound}), cycle["cycle_id"], file_id),
            )
        await create_work_for(conn, "file_checked", cycle_id=cycle["cycle_id"], file_id=file_id)
        return True


async def clip_has_sound(db: DbTarget, file_id: str) -> bool | None:
    """What ``mark_file_checked`` was told about a clip, for the demo reader. None: not known.

    A file copied to the next cycle has a new id and is not checked again, so the check is found
    by the stored object, which the copy shares.
    """
    async with acquire_connection(db) as conn:
        row = await _one(
            conn,
            "SELECT (w.input ->> 'has_sound')::boolean AS sound FROM codaf.validation_files f"
            " JOIN codaf.validation_files was ON was.volume_path = f.volume_path"
            " JOIN codaf.validation_work w ON w.cycle_id = was.cycle_id"
            " AND w.kind = 'check_file' AND w.input ->> 'file_id' = was.file_id"
            " WHERE f.file_id = %s AND w.input ? 'has_sound' LIMIT 1",
            file_id,
        )
    return row["sound"] if row else None


async def mark_file_rejected(db: DbTarget, file_id: str, reject_code: str) -> bool:
    async with _tx(db) as conn:
        await _lock_file(conn, file_id)
        done = await conn.execute(
            "UPDATE codaf.validation_files SET state = 'rejected', reject_code = %s,"
            " checked_at = NOW() WHERE file_id = %s AND state = 'received'",
            (reject_code, file_id),
        )
        return done.rowcount == 1


async def propose_points(db: DbTarget, file_id: str, points: Sequence[Mapping[str, Any]]) -> bool:
    """Store what a demo shows (``start_s``, ``what``, ``evidence``), and have the demo compared.
    The partner may answer these moments, and need not (#567).

    Reading the same demo again replaces only what the partner has not answered. A token that was
    seen there is not forgotten with it: its second and its kinds stay with the row that read the
    demo, never its text (#525). False when the demo stopped counting meanwhile.
    """
    async with _tx(db) as conn:
        validation, cycle, file = await _lock_file(conn, file_id)
        if file["state"] != "checked" or cycle["sent_at"] or cycle["closed_at"]:
            return False
        replaced = await _all(
            conn,
            "DELETE FROM codaf.validation_points WHERE file_id = %s AND state = 'proposed'"
            " RETURNING *",
            file_id,
        )
        seen = [
            {"start_s": p["start_s"], "kinds": kinds} for p in replaced
            if (kinds := sorted({kind for part in ("title", "detail", "evidence_text")
                                 for kind in kinds_in(p[part] or "")}))
        ]
        if seen:
            await conn.execute(
                "UPDATE codaf.validation_work SET input = input || jsonb_build_object("
                "'seen_before', COALESCE(input -> 'seen_before', '[]') || %s) WHERE work_id = ("
                "SELECT work_id FROM codaf.validation_work WHERE cycle_id = %s"
                " AND kind = 'read_demo' AND input ->> 'file_id' = %s"
                " ORDER BY created_at DESC, work_id LIMIT 1)",
                (Jsonb(seen), file["cycle_id"], file_id),
            )
        for point in points:
            what = str(point["what"]).strip()
            if not what:
                continue
            await _insert(
                conn, "validation_points", validation, point_id=_new_id(),
                cycle_id=file["cycle_id"], title=what[:200],
                detail=what[:2000] if len(what) > 200 else None, source="demo", file_id=file_id,
                start_s=point.get("start_s"),
                evidence_text=str(point.get("evidence") or "")[:500] or None, state="proposed",
            )
        if not points:  # so its moments are settled (``_take_over``)
            await conn.execute(
                "UPDATE codaf.validation_observations SET evidence = evidence - 'moments_to_come'"
                " WHERE subject = %s", (file_id,))
        await create_work_for(
            conn, "points_confirmed", cycle_id=file["cycle_id"], file_id=file_id
        )
        return True


async def add_observation(
    db: DbTarget,
    *,
    cycle_id: str,
    work_id: str,
    item_id: str,
    source: str,
    subject: str,
    observation: str,
    evidence: Mapping[str, Any],
) -> bool:
    """Append one answer. False when this work row already stored it, so a retry changes nothing.

    An answer to another question (``asked_with``, see ``compared.py``) than the row's last one is
    a new answer, also when the question is one from before: the owner changed a moment back."""
    key, asked = f"{work_id}:{item_id}:{source}:{subject}", evidence.get("asked_with")
    async with _tx(db) as conn:
        if asked:
            last = await _one(
                conn,
                "SELECT observation_id, evidence ->> 'asked_with' AS asked"
                " FROM codaf.validation_observations WHERE cycle_id = %s AND work_id = %s"
                " AND item_id = %s AND source = %s AND subject = %s"
                " ORDER BY observation_id DESC LIMIT 1",
                cycle_id, work_id, item_id, source, subject,
            )
            if last is not None and last["asked"] == asked:
                return False
            key += f":{asked}:{last['observation_id'] if last else ''}"
        done = await conn.execute(
            "INSERT INTO codaf.validation_observations (observation_key, cycle_id, team_id,"
            " launched_by, factory_id, item_id, source, subject, observation, work_id, evidence)"
            " SELECT %s, cycle_id, team_id, launched_by, factory_id, %s, %s, %s, %s, %s, %s"
            " FROM codaf.validation_cycles WHERE cycle_id = %s"
            " ON CONFLICT (observation_key) DO NOTHING",
            (key, item_id, source, subject,
             observation, work_id, Jsonb(dict(evidence)), cycle_id),
        )
        if done.rowcount and (of := await _one(
            conn, "SELECT validation_id FROM codaf.validation_cycles WHERE cycle_id = %s", cycle_id
        )):
            await _forget_wordings(conn, of["validation_id"])
        return done.rowcount == 1


async def store_proposed_track(
    db: DbTarget, validation_id: str, track: str | None, reason: str
) -> None:
    """A suggestion only: it takes effect when the owner confirms it (``confirm_track``)."""
    async with _tx(db) as conn:
        await _lock(conn, validation_id, _RUNNER)
        await conn.execute(
            "UPDATE codaf.live_validations SET proposed_track = %s, proposed_track_reason = %s"
            " WHERE validation_id = %s",
            (track, reason[:500], validation_id),
        )


async def resolve_commit(db: DbTarget, work_id: str, commit_sha: str) -> str | None:
    """The commit a ``repo_review`` row reads: the source's own, else ``commit_sha`` (its newest).

    None when the row has nothing to do: the source was changed after it was created, or another
    live row already reviews this commit.
    """
    async with _tx(db) as conn:
        work = await _one(
            conn, "SELECT cycle_id FROM codaf.validation_work WHERE work_id = %s", work_id
        )
        if work is None:
            raise RecordError("not_found")
        validation, cycle = await _lock_cycle(conn, work["cycle_id"], _RUNNER)
        work = await _one(
            conn, "SELECT input FROM codaf.validation_work WHERE work_id = %s", work_id
        )
        assert work is not None
        made_for = work["input"]
        if not compared.same_code(cycle, made_for):
            return None
        if cycle["commit_sha"] is not None:
            return str(cycle["commit_sha"])
        await conn.execute(
            "UPDATE codaf.validation_cycles SET commit_sha = %s WHERE cycle_id = %s",
            (commit_sha, cycle["cycle_id"]),
        )
        await _forget_wordings(conn, cycle["validation_id"])
        # The row now stands for this commit, so asking again while it runs is no second review
        source = _source_input({**cycle, "commit_sha": commit_sha})
        try:
            async with conn.transaction():
                await conn.execute(
                    "UPDATE codaf.validation_work SET input = input || %s, updated_at = NOW()"
                    " WHERE work_id = %s",
                    (Jsonb(source), work_id),
                )
        except psycopg.errors.UniqueViolation:
            await _note_named(conn, validation, {**cycle, "commit_sha": commit_sha})
            # The other row may have been made when fewer items counted
            await conn.execute(
                "UPDATE codaf.validation_work w SET input = "  # noqa: S608 - a constant
                f"{_TAKES_ON.format(more='%s::jsonb')} WHERE cycle_id = %s"
                " AND kind = 'repo_review' AND input ->> 'target' = %s AND work_id <> %s"
                " AND state IN ('waiting', 'ready', 'running')",
                (Jsonb(made_for), Jsonb(made_for), cycle["cycle_id"], source["target"], work_id),
            )
            return None
        return commit_sha


_DATES: Final = ("renewal_started", "lapsed")


async def raise_alert(
    db: DbTarget, cycle_id: str, kind: AlertKind, item_id: str | None = None
) -> bool:
    """Raise an alert once per cycle and item. False when it was raised before.

    The two about a date say the same to the partner, so they are told once for each package that
    was sent (#531): a second one is stored as seen. ``mark_sent`` closes what is still open. A
    new one also says what an open "it ran out" of the package before it says (#549), so that one
    is seen then: the yearly check starts, or its date falls into a check that is open.
    """
    async with _tx(db) as conn:
        told = kind in _DATES and await _one(
            conn,
            "SELECT 1 FROM codaf.validation_alerts a JOIN codaf.validation_cycles c"
            " USING (cycle_id) WHERE a.kind = ANY(%s) AND c.validation_id ="
            " (SELECT validation_id FROM codaf.validation_cycles WHERE cycle_id = %s)"
            " AND c.number > (SELECT COALESCE(MAX(s.number), 0)"
            " FROM codaf.validation_cycles s WHERE s.validation_id = c.validation_id"
            " AND s.sent_at IS NOT NULL) LIMIT 1",
            list(_DATES), cycle_id,
        ) is not None
        key = f"{cycle_id}:{kind}:{item_id or ''}"
        done = await conn.execute(
            "INSERT INTO codaf.validation_alerts (alert_key, validation_id, cycle_id, team_id,"
            " launched_by, factory_id, kind, item_id, seen_at)"
            " SELECT %s, validation_id, cycle_id, team_id, launched_by, factory_id, %s, %s,"
            " CASE WHEN %s THEN NOW() END"
            " FROM codaf.validation_cycles WHERE cycle_id = %s ON CONFLICT (alert_key) DO NOTHING",
            (key, kind, item_id, told, cycle_id),
        )
        if done.rowcount and kind in _DATES and not told:
            await conn.execute(
                "UPDATE codaf.validation_alerts SET seen_at = NOW() WHERE kind = 'lapsed'"
                " AND seen_at IS NULL AND alert_key <> %s AND validation_id = (SELECT validation_id"
                " FROM codaf.validation_cycles WHERE cycle_id = %s)", (key, cycle_id))
        return done.rowcount == 1


async def create_work_for(
    db: DbTarget, event: Event, *, cycle_id: str, file_id: str | None = None,
    only: Collection[str] | None = None,
) -> list[str]:
    """Create, or end, the background work an event calls for; returns the new rows' ids.

    Call it in the event's own transaction, after the change it reports. A row that is still live
    for the same reader and the same thing to read is not doubled: it takes on the new items
    instead. One that is running may have passed them already, so it runs once more after this
    (``again``). A cycle that is closed or sent gets no work.
    """
    async with _tx(db) as conn:
        validation, _ = await _lock_cycle(conn, cycle_id, _RUNNER)
        if event in ("file_removed", "cycle_ended"):
            await _cancel(conn, cycle_id, file_id=file_id)
            return []
        now = (await _snapshots(conn, [validation], evidence=False))[0]
        if now.cycle["cycle_id"] != cycle_id or not now.is_open:
            return []
        if await _take_over(conn, now):
            now = (await _snapshots(conn, [validation], evidence=False))[0]
        created = []
        for kind, given in _plan(event, now, file_id, only):
            row = await _one(
                conn,
                f"""
                INSERT INTO codaf.validation_work AS w
                  (work_id, cycle_id, team_id, launched_by, factory_id, kind, state, input)
                VALUES (%s, %s, %s, %s, %s, %s, 'ready', %s)
                ON CONFLICT (cycle_id, kind, (input ->> 'target'))
                  WHERE state IN ('waiting', 'ready', 'running')
                DO UPDATE SET updated_at = NOW(), input = {_TAKES_ON.format(more='EXCLUDED.input')}
                WHERE EXCLUDED.input ? 'item_ids'
                RETURNING work_id, xmax = 0 AS is_new
                """,  # noqa: S608 - constants
                _new_id(), cycle_id, validation["team_id"], validation["launched_by"],
                validation["factory_id"], kind, Jsonb(given),
            )
            if row is not None and row["is_new"]:
                created.append(row["work_id"])
        return created
