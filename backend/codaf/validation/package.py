"""The one door out: what a package holds, the owner's approval of it, and sending it.

The rule this module exists for has no exceptions: a partner's file goes into their own private
volume, is opened and checked there, and only then may leave, in a package the owner approved.
Source code never leaves.

* Only this module writes to the outbox, and only the owner's request may call it. No agent tool
  and no background handler may import it; ``tests/test_validation_package_w7.py`` asserts that.
* ``read_sent`` gives the partner their own copy of what was sent, and only if it is still that.
* Nothing the caller says about the contents is believed. ``approve`` and ``send`` each work out
  the files, ``can_send`` and the manifest again from the record. No item, answer or score holds
  them (#567): only what the partner has to give, a check that runs, and a seen token.

**A crash can neither lose a package nor send it twice.** Each approval has its own path in the
outbox and always gives the same bytes. The path is committed before the write; "written" and
"sent" are recorded together, after it. So if the app dies in between, the cycle is still open, and
sending again puts the same zip in the same place and records it.

**A write can outlive its send.** The lock can be lost while the zip is on its way, and the volume
can finish a request whose client is gone. So a write can only ever land at its own approval's path,
never on a newer package. The package that was sent is the one at the recorded ``outbox_path`` of
the ``written`` row; any other zip in the outbox is a leftover. Once the owner changes anything,
``take_back`` removes what a failed send left, and the record keeps the note until no write can
bring it back.

**An update of the app takes back no approval by itself (#485).** The approved hash is of all of
``manifest.json``, also of the values that only describe the app (``app_version``). Those are fixed
at the approval, like the layout of the two pages that a person reads (``readable.py``): from then
on the package is built with the values of the approved manifest. So an
approval ends only when the contents would be others, and ``changes`` says which.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import math
import re
import tempfile
import zipfile
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Iterator
from typing import Any, BinaryIO, Final, Protocol, TypeVar

import httpx
import psycopg
from psycopg_pool import AsyncConnectionPool

from codaf import __version__
from codaf.validation import compared, interview_store, readable, record, volumes
from codaf.validation.checklist import load_ref
from codaf.validation.file_checks import (
    SECRET_WORDS,
    is_text,
    kinds_in,
    secret_in,
    without_secrets,
)
from codaf.validation.gateway import (
    AuthExpired,
    GatewayError,
    PermanentFailure,
    TemporaryFailure,
)
from codaf.validation.record import HeldForPackage, RecordError, Row, Snapshot, parse_volume
from codaf.validation.status import FILE_SOURCES

logger = logging.getLogger(__name__)

# A repo bundle is not here, and never may be
SHAREABLE_KINDS = frozenset({"demo", "diagram", "other"})
MAX_NAME = 80
MAX_FILE_BYTES = 24_000_000  # the largest upload of a shareable kind
MAX_PACKAGE_BYTES = 250_000_000  # of files; the zip is built on the app's disk
# A zip that was sent, when it is read back: the files, and room for the manifest and its pages
MAX_ZIP_BYTES = MAX_PACKAGE_BYTES + 50_000_000
READ_SECONDS = 300.0  # for reading it back
WRITE_SECONDS = 300.0  # the write to the outbox holds the validation's row
ARRIVAL_SECONDS = 60.0  # a volume may still finish a write after its client is gone
REMOVE_SECONDS = 20.0  # for one zip, with the validation's row held
WRITE_CHUNK_BYTES = 1024 * 1024
_T = TypeVar("_T")
_FILE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


class PrivateReader(Protocol):
    """Reads one file of the private volume, in chunks, and stops with an error over ``cap``."""

    def __call__(self, path: str, *, cap: int) -> AsyncGenerator[bytes, None]: ...


class OutboxWriter(Protocol):
    """Writes ``size`` bytes to ``path``, in place of what is there. All of it, or an error."""

    def __call__(self, path: str, content: BinaryIO, *, size: int) -> Awaitable[None]: ...


class OutboxRemover(Protocol):
    """Removes a package from the outbox; one that is not there is no error."""

    def __call__(self, path: str) -> Awaitable[None]: ...


class CannotSend(RecordError):
    """``can_send`` is false; ``stops`` says why."""

    def __init__(self, stops: list[str]) -> None:
        super().__init__("cannot_send")
        self.stops = stops


class SecretFound(RecordError):
    """What would be sent holds what looks like a password or a token (#444). It keeps which kind
    and where, never the text, so nothing that logs or shows this error can repeat it."""

    def __init__(self, kind: str, where: str, fix: str) -> None:
        super().__init__("secret_found")
        self.kind = kind
        self.words = (
            f"{where} has what looks like {SECRET_WORDS[kind]}, so this cannot be sent. {fix}"
            " If it is not a real one, write it another way, such as <your-token>."
        )


# The screen says the same (``SeenSecrets.tsx``)
IF_REAL: Final = (
    "If it is real, make it invalid first, because others may have seen it. Then hide it, upload"
    " the file again and remove the old one. Changing your words does not take it out of the file."
)


class SecretSeen(SecretFound):
    """A reader saw one in a file that would be sent (#510). Other words do not take it out of the
    file, so the way on is another file, or the partner's word that it is not a real one."""

    def __init__(self, place: str, looks_like: str, more: int) -> None:
        RecordError.__init__(self, "secret_found")
        self.words = (
            f"{place} shows what looks like {looks_like}, so this package cannot be approved or"
            f" sent. {IF_REAL} If you looked and it is not a real one, say so in the list on this"
            " screen."
        ) + (f" {more} more {'place is' if more == 1 else 'places are'} in the list."
             if more else "")


# --- The manifest -----------------------------------------------------------------------------


def _last_part(name: str) -> str:
    """The file's own name: a path in front of it could be a path in the partner's repo."""
    return re.split(r"[/\\]", name)[-1]


def entry_name(file_id: str, name: str) -> str:
    """Where a file goes in the zip. A name can neither leave ``files/`` nor hide what it is."""
    plain = re.sub(r"[^A-Za-z0-9._-]+", "_", _last_part(name))
    plain = re.sub(r"^\.+", "_", plain) or "_"
    if len(plain) > MAX_NAME:
        stem, dot, suffix = plain.rpartition(".")
        end = dot + suffix if stem and len(suffix) <= 10 else ""
        plain = plain[: MAX_NAME - len(end)] + end
    return f"files/{file_id}-{plain}"


def shareable_files(snapshot: Snapshot) -> list[Row]:
    """The only files that may leave: of a shareable kind, checked, in the open cycle."""
    return [
        f for f in snapshot.files
        if f["kind"] in SHAREABLE_KINDS and f["state"] == "checked"
        and f["cycle_id"] == snapshot.cycle["cycle_id"]
    ]


def moment_times(moment: Any) -> dict[str, float | None] | None:
    """When something was seen, or None if a model's answer gives no such time.

    The screen lists moments by this too, so it shows the ones that are sent.
    """
    if not isinstance(moment, dict) or not {"start_s", "end_s"} <= moment.keys():
        return None
    start, end = moment["start_s"], moment["end_s"]
    times = (start,) if end is None else (start, end)
    if not all(isinstance(t, int | float) and not isinstance(t, bool) for t in times):
        return None
    try:
        start, end = float(start), None if end is None else float(end)
    except OverflowError:
        return None
    if not math.isfinite(start) or (end is not None and not start <= end < math.inf):
        return None
    return {"start_s": start, "end_s": end}


def _moments(evidence: Any) -> list[dict[str, float | None]]:
    """Only the times. What was seen at them is the reader's reasoning, which stays."""
    moments = evidence.get("moments")
    return [
        times for moment in (moments if isinstance(moments, list) else ())
        if (times := moment_times(moment)) is not None
    ]


def _evidence(snapshot: Snapshot) -> tuple[dict[str, list[Row]], list[Row]]:
    """Per item, what each source answered; and the partner's own words, which are not evidence.

    Only answers that count toward the status are listed: the newest about each subject.
    """
    listed: dict[str, list[Row]] = {}
    claims: list[Row] = []
    older = {o["observation_id"] for o in compared.of_older_code(snapshot)}
    for row in sorted(
        compared.counting(snapshot), key=lambda o: (o["item_id"], o["source"], o["subject"])
    ):
        item_id, source, subject = row["item_id"], row["source"], row["subject"]
        first = row["evidence"].get("from_check")
        if source == "partner":
            claims.append({"item_id": item_id, "words": row["evidence"]["words"],
                           **({"from_check": first} if first else {})})
            continue
        entry = {"source": source, "observation": row["observation"]}
        if first:  # not looked at in this check, because it is the same as then (#451)
            entry["from_check"] = first
        if compared.found_before_rewording(snapshot, row):  # the words of now are others (#514)
            entry["found_before_rewording"] = True
        if row["observation_id"] in older:  # the last code that was read, not the one of now (#560)
            entry["commit_sha"] = subject
        if source in FILE_SOURCES:
            entry["file_id"] = subject
        if source == "demo":
            entry["moments"] = _moments(row["evidence"])
        listed.setdefault(item_id, []).append(entry)
    return listed, claims


def _withdrawn(snapshot: Snapshot) -> list[Row]:
    """Files the partner removed after a reader found that they contradicted an item. Not one whose
    bytes are in this package under any name: ``earlier_contradictions`` links the two (#509)."""
    here = {f["sha256"] for f in shareable_files(snapshot)}
    against: dict[str, set[str]] = {}
    for o in snapshot.observations:
        if o["source"] in FILE_SOURCES and o["observation"] == "contradicts":
            against.setdefault(o["subject"], set()).add(o["item_id"])
    return [
        {"file_id": f["file_id"], "name": _last_part(f["name"]), "kind": f["kind"],
         "size_bytes": f["size_bytes"], "sha256": f["sha256"],
         "contradicted": sorted(against[f["file_id"]])}
        for f in snapshot.files
        if f["kind"] in SHAREABLE_KINDS and f["state"] == "removed" and f["file_id"] in against
        and f["sha256"] not in here
    ]


def _item_of(checklist: str, item_id: str) -> dict[str, Any]:
    """An item as its own checklist names it, which need not be the one of this check."""
    with contextlib.suppress(LookupError):
        for item in load_ref(checklist)[0].items:
            if item.id == item_id:
                return {"id": item_id, "title": item.title, "must_pass": item.must_pass}
    return {"id": item_id, "title": None, "must_pass": None}


def _earlier_contradictions(snapshot: Snapshot) -> list[Row]:
    """Everything that spoke against an item and no longer counts, in any check, by evidence. It
    blocks nothing: Databricks is told, and the owner sees it before they approve (#439)."""
    here = {f["sha256"]: f for f in shareable_files(snapshot)}
    grouped: dict[tuple[Any, ...], Row] = {}
    for row, why in compared.no_longer_counts(snapshot):
        source, is_file = row["source"], row["source"] in FILE_SOURCES
        named = is_file and row["file_kind"] in SHAREABLE_KINDS
        # The same bytes in this package: a new check has a copy of each file, and a removed one can
        # have been uploaded again, with any name
        is_other = row["check"] != snapshot.cycle["number"] or row["file_state"] == "removed"
        copy = here.get(row["file_sha256"]) if is_other else None
        subject = "" if source == "log" else row["subject"]  # two searches are the same logs
        entry = grouped.setdefault((row["check"], source, subject, why), {
            "check": row["check"],
            "source": source,
            "file_id": (copy["file_id"] if copy else row["subject"]) if named else None,
            "name": _last_part(row["file_name"]) if named else None,
            "sha256": row["file_sha256"] if named else None,
            "commit_sha": row["subject"] if source == "repo" else None,
            "why": why,
            "items": [],
        })
        if any(item["id"] == row["item_id"] for item in entry["items"]):
            continue  # searches for two User-Agents, neither of them the one of now
        entry["items"].append({
            **_item_of(row["checklist"], row["item_id"]),
            "moments": _moments(row["evidence"]) if source == "demo" else [],
        })
    for entry in grouped.values():
        entry["items"].sort(key=lambda item: item["id"])
    return [grouped[key] for key in sorted(grouped)]


# --- What the readers saw in the files (#510) ----------------------------------------------------


def _second(start_s: float | None) -> int | None:
    """A place in a clip is a whole second, as the page writes it."""
    return None if start_s is None else min(max(int(start_s), 0), 2**31 - 1)


def _seen_texts(row: Row) -> Iterator[tuple[int | None, int | None, str]]:
    """Every text of a row of ``Snapshot.read_in_files``, with its second or its page."""
    for text in row["texts"]:
        if text:
            yield _second(row["start_s"]), None, text
    evidence = dict(row["evidence"] or {})
    moments = evidence.pop("moments", None)
    for moment in moments if isinstance(moments, list) else ():
        times = moment_times(moment)
        for _, text in _texts(moment):
            yield _second(times["start_s"] if times else None), None, text
    page = evidence.get("page")
    page = page if row["has_pages"] and type(page) is int and 1 <= page < 2**31 else None
    for _, text in _texts(evidence):
        yield None, page, text


def seen_secrets(now: Snapshot) -> list[Row]:
    """Each place in a file of this package where a reader wrote down what looks like a password or
    a token: the file, the second or the page, the kinds, and whether the partner said that it is
    not a real one. Never the text. From the moment that the file was read: a real one has to be
    made invalid now, and not once the package is ready (#525)."""
    if not now.is_open or not (now.read_in_files or now.not_real):
        return []
    seen: dict[tuple[str, int | None, int | None], dict[str, None]] = {}
    for row in now.read_in_files:
        for second, page, text in _seen_texts(row):
            for kind in kinds_in(text):
                seen.setdefault((row["sha256"], second, page), {})[kind] = None
        for kind in row.get("kinds", ()):  # of a point that a later read replaced
            seen.setdefault((row["sha256"], _second(row["start_s"]), None), {})[kind] = None
    said = {(r["sha256"], r["start_s"], r["page"]): set(r["kinds"]) for r in now.not_real}
    for place, kinds in said.items():  # so that it can be taken back
        seen.setdefault(place, dict.fromkeys(sorted(kinds)))
    return [
        {"file_id": f["file_id"], "name": without_secrets(_last_part(f["name"])),
         "start_s": second, "page": page, "kinds": sorted(kinds),
         "looks_like": " and ".join(dict.fromkeys(SECRET_WORDS[k] for k in sorted(kinds))),
         "not_real": kinds.keys() <= said.get((sha256, second, page), set())}
        for f in shareable_files(now)
        for (sha256, second, page), kinds in sorted(
            seen.items(), key=lambda p: (p[0][0], p[0][1] or 0, p[0][2] or 0))
        if sha256 == f["sha256"]
    ]


def open_places(now: Snapshot) -> list[Row]:
    """Those that still stop the approval and the send."""
    return [s for s in seen_secrets(now) if not s["not_real"]]


def refuse_seen(now: Snapshot) -> None:
    left = open_places(now)
    if not left:
        return
    first = left[0]
    at = (
        f" at {first['start_s'] // 60}:{first['start_s'] % 60:02}" if first["start_s"] is not None
        else f" on or near page {first['page']}" if first["page"] is not None else ""
    )
    raise SecretSeen(
        f"Your file \u201c{first['name']}\u201d{at}", first["looks_like"], len(left) - 1)


async def answer_seen(
    db: record.DbTarget,
    validation_id: str,
    *,
    file_id: str,
    start_s: int | None,
    page: int | None,
    kinds: list[str],
    not_real: bool,
    owner: str,
    private_override: str | None = None,
    outbox_override: str | None = None,
) -> None:
    """The partner looked at one place and says that it is not a real one, or takes that back. It
    counts for this file, this place and the kinds they were shown, and for nothing else."""
    async with record.hold_for_package(
        db, validation_id, owner=owner, private_override=private_override,
        outbox_override=outbox_override,
    ) as held:
        if not held.now.is_open:
            raise RecordError("no_open_cycle")
        if held.now.checklist is None or held.now.validation["expectations"] is None:
            raise CannotSend(held.now.stops)  # there is no package yet to say it in
        here = [
            s for s in seen_secrets(held.now)
            if (s["file_id"], s["start_s"], s["page"]) == (file_id, start_s, page)
        ]
        shown = [k for s in here for k in s["kinds"] if k in kinds]
        if not shown:
            raise RecordError("not_found")
        sha256 = next(f["sha256"] for f in held.now.files if f["file_id"] == file_id)
        await record.keep_not_real(held, sha256, start_s, page, shown, not_real=not_real)


def canonical_json(manifest: dict[str, Any]) -> bytes:
    """The one spelling of a manifest: these bytes are what is hashed, approved and sent."""
    return json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def build_manifest(
    snapshot: Snapshot, *, app_version: str | None = None, layout: int | None = None
) -> tuple[dict[str, Any], str]:
    """What the package would hold now, and the SHA-256 the owner approves.

    ``app_version`` and ``layout`` (of its pages): only for a package that was approved, see
    ``as_approved``.

    Every field is named here on purpose, so nothing new in the record can leave by itself. It has
    no date: the same record always gives the same manifest.
    """
    validation, cycle, checklist = snapshot.validation, snapshot.cycle, snapshot.checklist
    evidence, claims = _evidence(snapshot)
    files = shareable_files(snapshot)
    included = {f["file_id"] for f in files}

    def is_before(first: int) -> bool:
        """Whether this is for the pages of a package that was approved before layout ``first``."""
        return layout in readable.LAYOUTS and layout < first

    # Not in a package that was approved before there was a place for it on the page
    in_the_demo = {} if is_before(readable.FIRST_WITH_NO_AND_DEMO) \
        else interview_store.against_a_no(snapshot)
    # The clips that the confirmed points are from: also one that was withdrawn, or is not known
    spoken_for = {
        record.clip_of(p) for p in snapshot.points
        if p["state"] == "confirmed" and (record.clip_of(p) or p["source"] == "demo")
    }

    def is_gone(point: Row) -> bool | None:
        return record.clip_withdrawn(point, snapshot.files)

    manifest = {
        "format": "partyfact-package@1",
        "app_version": app_version or __version__,
        "validation_id": validation["validation_id"],
        "cycle_id": cycle["cycle_id"],
        "cycle_number": cycle["number"],
        # The partner can read this in their own outbox: not that some checks come round every year
        "origin": "first" if cycle["origin"] == "first" else "repeated",
        "partner_name": validation["partner_name"],
        "product_name": validation["product_name"],
        "track": validation["track"],
        # The hash of the file the statuses below were worked out with
        "checklist": {"id": checklist.ref, "sha256": snapshot.checklist_sha256}
        if checklist else None,
        # Before the partner's word earned points, the score was what is shown (#567). A package
        # that was approved then keeps that number, and so its hash
        "score": snapshot.score.shown if is_before(readable.FIRST_WITH_WORD)
        else snapshot.score.total,
        # Of what the code says below: an earlier check's, if the newest could not be looked up
        "commit_sha": snapshot.basis.commit_sha,
        "expectations": validation["expectations"],
        "points": [
            {**({"title": p["title"], "detail": p["detail"]} if _is_typed(p) else {
                "title": without_secrets(p["title"]), "detail": without_secrets(p["detail"])}),
             "source": p["source"],
             # By the partner; null: answered before the app kept the reader's text (#442)
             "edited": record.was_edited(p),
             "read_as": without_secrets(record.read_as(p)) if record.was_edited(p) else None,
             "file_id": p["file_id"] if p["file_id"] in included else None,
             "clip_withdrawn": is_gone(p), "start_s": p["start_s"]}
            for p in snapshot.points if p["state"] == "confirmed"
        ],
        # Of the demos in this package, and of a withdrawn one as long as a confirmed point of it is
        # here. It stops nothing: there are good reasons to leave one out
        "left_out_points": [
            {"read_as": without_secrets(record.read_as(p)),
             # Only if the reader's text was not kept: these may be the partner's own words
             "title": None if record.read_as(p) else without_secrets(p["detail"] or p["title"]),
             # False: the clip was withdrawn first. Null: not known which of the two it was
             "answered": record.was_answered(p) if is_gone(p) else True,
             "file_id": p["file_id"] if p["file_id"] in included else None,
             "clip_withdrawn": is_gone(p), "start_s": p["start_s"]}
            for p in snapshot.points
            if p["state"] == "dismissed" and p["source"] == "demo"
            and (p["file_id"] in included or record.clip_of(p) in spoken_for)
        ],
        # What the reader saw and the partner did not answer (#567): never among their points. Left
        # out when there is none, and in a package that was approved before there was a place for it
        **({"points_not_answered": seen} if (seen := [
            {"read_as": without_secrets(p["detail"] or p["title"]), "file_id": p["file_id"],
             "start_s": p["start_s"]}
            for p in snapshot.points if p["state"] == "proposed" and p["file_id"] in included
        ]) and not is_before(readable.FIRST_WITH_NOT_ANSWERED) else {}),
        "facts": [
            {"id": fact_id, "value": f["value"], "reason": None if f["value"] else f["reason"],
             # Where the demo seems to show what the partner says no to (#568). Their answer
             # stands, and it costs no points
             **({"file_id": seen[0], "start_s": seen[1]}
                if (seen := in_the_demo.get(fact_id)) else {})}
            for fact_id, f in sorted(snapshot.facts.items())
        ],
        "items": [
            {"id": r.item.id, "title": r.item.title, "must_pass": r.item.must_pass,
             "status": r.status, "evidence": evidence.get(r.item.id, []),
             # No answer counts as yes, so the item is here only by assumption (#455)
             "unanswered": list(r.unanswered)}
            for r in snapshot.results
        ],
        "claims": claims,
        # What this check answers (#451). The app has no link to Databricks: this is only the
        # partner's copy of what they were asked. Left out when there is none, so that a package
        # approved before this keeps its hash
        **({"questions_copied_by_partner": [
            {"after_check": q["after_check"], "item_id": q["item_id"],
             "title": _item_of(q["checklist"], q["item_id"])["title"] if q["item_id"] else None,
             "words": q["words"], "answer": q["answer"]}
            for q in snapshot.questions
        ]} if snapshot.questions else {}),
        # Where a reader saw what looks like a token, and the partner says it is not one (#510).
        # Never what it was. Left out when there is none, as above
        **({"partner_says_not_real": said} if (said := [
            {"file_id": f["file_id"], "start_s": r["start_s"], "page": r["page"],
             "kinds": r["kinds"]}
            for f in files for r in snapshot.not_real if r["sha256"] == f["sha256"]
        ]) else {}),
        "files": [
            {"file_id": f["file_id"], "name": _last_part(f["name"]), "kind": f["kind"],
             "size_bytes": f["size_bytes"], "sha256": f["sha256"],
             "entry": entry_name(f["file_id"], f["name"])}
            for f in files
        ],
        "withdrawn_files": _withdrawn(snapshot),
        "earlier_contradictions": _earlier_contradictions(snapshot),
        # Also when an item is verified by something else: this could have spoken against it
        "not_compared": compared.by_evidence([
            m for m in compared.not_compared(snapshot) if m["file_id"] in (None, *included)
        ]),
    }
    # Made from the rest of it. With their hashes in here, the approval is of the pages too (#450)
    manifest["pages"] = readable.listed(manifest, _terms(manifest), layout)
    return manifest, hashlib.sha256(canonical_json(manifest)).hexdigest()


def _is_typed(point: Row) -> bool:
    """The partner typed these words, or changed them. False also if nobody can tell."""
    return point["source"] == "partner" or record.was_edited(point) is True


def _terms(manifest: dict[str, Any]) -> readable.Terms:
    """What the manifest's own checklist says about its questions and items. That version is never
    edited, so an update does not change the pages of an approved package."""
    with contextlib.suppress(LookupError, TypeError):
        checklist = load_ref(manifest["checklist"]["id"])[0]
        return readable.Terms(
            questions={f.id: f.question for f in checklist.facts},
            applies_when={i.id: i.applies_when for i in checklist.items},
            proof={i.id: i.proof for i in checklist.items},
            is_draft=checklist.status == "draft",
            not_scored={i.id for i in checklist.items if i.who == "partner_confirms"},
        )
    return readable.Terms()


def pages_of(manifest: dict[str, Any]) -> dict[str, str] | None:
    """The very pages that a manifest names, see ``readable.of``."""
    return readable.of(manifest, _terms(manifest))


def summary_of(manifest: dict[str, Any]) -> list[Row] | None:
    """The summary on the first of those pages, or None if it has none (#508)."""
    return readable.summary_of(manifest, _terms(manifest))


# --- What an approval still covers (#485) --------------------------------------------------------


async def approved_manifest(db: record.DbTarget, now: Snapshot) -> dict[str, Any] | None:
    """The newest manifest the owner approved in this check and that was not sent."""
    if now.package is None or now.package["state"] != "approved":
        return None
    return await record.get_manifest(
        db, now.package["package_id"], owner=now.validation["launched_by"]
    )


def as_approved(now: Snapshot, approved: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The package of now, with what describes the app as it was at the approval. It has the
    approved hash for as long as the contents are the approved ones, whatever version runs."""
    return build_manifest(
        now, app_version=approved["app_version"],
        layout=approved["pages"]["layout"] if "pages" in approved else None,
    )


# Fields that are only there when they say something. One that comes or goes is another value
_SOMETIMES: Final = {
    "questions_copied_by_partner", "from_check", "partner_says_not_real", "found_before_rewording",
    "commit_sha", "points_not_answered"}


def _in_both(value: Any, other: Any) -> Any:
    """``value`` without the fields that ``other`` does not have."""
    if isinstance(value, dict) and isinstance(other, dict):
        return {k: _in_both(v, other.get(k)) for k, v in value.items()
                if k in other or k in _SOMETIMES}
    if isinstance(value, list) and isinstance(other, list) and len(value) == len(other):
        return [_in_both(a, b) for a, b in zip(value, other, strict=True)]
    return value


def _only_reworded(items: Any, other: Any) -> bool:
    """Whether the items differ only in which answers are from before the description changed."""
    def plain(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items() if k != "found_before_rewording"}
        return [plain(v) for v in value] if isinstance(value, list) else value

    return plain(items) == plain(other)


def _hides(value: Any) -> Any:
    """The words of points, as this version sends them: with nothing that looks like a token."""
    if isinstance(value, dict):
        return {k: _hides(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_hides(v) for v in value]
    return without_secrets(value) if isinstance(value, str) else value


def changes(approved: dict[str, Any], manifest: dict[str, Any]) -> list[Row]:
    """The parts of the manifest that are not as they were approved.

    ``by_update``: all that is different is that a field was added or is gone, which only another
    version of the app can do. If it is false, a value is different: the partner or a check changed
    it, or an update did, which cannot be told apart. The pages are made from the other fields, so
    they are named only if they are new, or if nothing else is different. Nor are the items named if
    the description changed and all that is new in them is which answers are from before that.
    ``hides_secret``: all that is different is that the reader's words for a point no longer show
    what looks like a token. The app knows more of them since, so an update did that (#510).
    """
    hidden = {
        field for field in ("points", "left_out_points", "points_not_answered")
        if field in approved and approved[field] != manifest.get(field) == _hides(approved[field])
    }
    found = [
        {"field": field, **({"hides_secret": True} if field in hidden else {}),
         "by_update": field in hidden or field not in _SOMETIMES and (
            field not in approved or field not in manifest
            or _in_both(approved[field], manifest[field])
            == _in_both(manifest[field], approved[field]))}
        for field in sorted((approved.keys() | manifest.keys()) - {"app_version", "pages"})
        if field not in approved or field not in manifest or approved[field] != manifest[field]
        if not (field == "items" and approved.get("expectations") != manifest.get("expectations")
                and _only_reworded(approved["items"], manifest["items"]))
    ]
    if "pages" not in approved or (not found and approved["pages"] != manifest.get("pages")):
        found.append({"field": "pages", "by_update": True})
    return found


# --- Passwords and tokens in the text (#444) -----------------------------------------------------


def _texts(value: Any, *path: Any) -> Iterator[tuple[tuple[Any, ...], str]]:
    """Every text in the manifest with the way to it, so that a new field is never left out."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict | list):
        for key, inner in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _texts(inner, *path, key)


def refuse_secrets(manifest: dict[str, Any], now: Snapshot) -> None:
    for path, text in _texts(manifest):
        if kind := secret_in(text):
            raise SecretFound(kind, *_where(path, manifest, now))


def _where(path: tuple[Any, ...], manifest: dict[str, Any], now: Snapshot) -> tuple[str, str]:
    """What the owner calls the field, and how to change it. Never a text that they typed."""
    part = path[0]
    if part in ("partner_name", "product_name"):
        what = "partner" if part == "partner_name" else "product"
        return f"The {what} name", "Take it out of the name, then approve again."
    if part == "expectations":
        return "Your description", "Take it out of the text, then approve again."
    if part == "points":
        at = manifest["points"][path[1]]["start_s"]
        if at is None:
            return ("A point that is not in a demo",
                    "Leave that point out, and add it again without it.")
        return (
            f"What you wrote for the point at {int(at) // 60}:{int(at) % 60:02} in your demo",
            "Change your words. If the demo itself shows it, that does not take it out: hide it,"
            " upload the demo again, remove this one and make it invalid.",
        )
    if part == "facts":
        asked = {f.id: f.question for f in (now.checklist.facts if now.checklist else ())}
        question = asked.get(manifest["facts"][path[1]]["id"], "a question")
        return f"Your answer to \u201c{question}\u201d", "Give the reason again without it."
    if part == "claims":
        title = _item_of(now.cycle["checklist"], manifest["claims"][path[1]]["item_id"])["title"]
        return f"What you told us about \u201c{title}\u201d", "Tell us again without it."
    if part == "questions_copied_by_partner":
        if path[2] == "answer":
            return "Your answer to a question from Databricks", "Change your answer to it."
        return (
            "A question you copied in from Databricks",
            "Remove the question and add it again without it.",
        )
    if part == "files":
        return (
            "The name of one of your files",
            "Remove that file, rename it and upload it again.",
        )
    if part in ("withdrawn_files", "earlier_contradictions"):
        return (
            "The name of a file you removed",
            "That name stays on the record, so start a new validation, with a product name that is"
            " a little different.",
        )
    return "The package", "Go over what you typed, and take it out."


# --- Approving and sending --------------------------------------------------------------------


def _check(
    now: Snapshot, approved_sha256: str, approved: dict[str, Any] | None
) -> dict[str, Any]:
    """The manifest, if it is the approved one and may leave. ``approve`` and ``send`` both ask.
    ``approved``: the one from before, which counts if it is the one that was named."""
    if not now.is_open:
        raise RecordError("no_open_cycle")
    if not now.can_send:
        raise CannotSend(now.stops)
    files = shareable_files(now)
    if any(_FILE_ID_RE.fullmatch(f["file_id"]) is None for f in files):
        raise RecordError("bad_file_id")
    # Without case, which some systems ignore when they unpack
    if len({entry_name(f["file_id"], f["name"]).lower() for f in files}) != len(files):
        raise RecordError("duplicate_entry")
    if sum(f["size_bytes"] for f in files) > MAX_PACKAGE_BYTES:
        raise RecordError("package_too_large")
    is_named = now.package is not None and now.package["manifest_sha256"] == approved_sha256
    manifest, sha256 = (
        as_approved(now, approved) if approved is not None and is_named else build_manifest(now)
    )
    if sha256 != approved_sha256:
        raise RecordError("package_changed")
    refuse_seen(now)
    refuse_secrets(manifest, now)
    return manifest


def is_approved(now: Snapshot, outbox: str | None, approved: dict[str, Any] | None) -> bool:
    """The owner's approval is of the package as it would be built and sent now. ``approved`` is
    the ``approved_manifest``."""
    package = now.package
    return (
        package is not None
        and approved is not None
        and package["state"] == "approved"
        and now.is_open
        and now.can_send
        and not outbox_changed(now, outbox)
        and package["manifest_sha256"] == as_approved(now, approved)[1]
    )


def outbox_changed(now: Snapshot, outbox: str | None) -> bool:
    """The approved package may have a zip in another outbox than the one in use, so it cannot be
    sent any more, though its contents are the approved ones."""
    package = now.package
    return package is not None and package["outbox_path"] not in (None, _path_in(outbox, package))


async def approve(
    db: record.DbTarget,
    validation_id: str,
    manifest_sha256: str,
    *,
    owner: str,
    private_override: str | None = None,
    outbox_override: str | None = None,
) -> str:
    """The owner approves the exact manifest they were shown. Returns the package's id."""
    async with record.hold_for_package(
        db, validation_id, owner=owner, private_override=private_override,
        outbox_override=outbox_override,
    ) as held:
        manifest = _check(
            held.now, manifest_sha256, await approved_manifest(held.conn, held.now)
        )
        last = held.now.package
        if (
            last is not None
            and last["manifest_sha256"] == manifest_sha256
            and last["outbox_path"] in (None, _path_in(held.outbox, last))
        ):
            return str(last["package_id"])
        return await record.approve_package(held, manifest, manifest_sha256)


async def send(
    db: AsyncConnectionPool,
    validation_id: str,
    manifest_sha256: str,
    *,
    read_private: PrivateReader,
    write_outbox: OutboxWriter,
    owner: str,
    private_override: str | None = None,
    outbox_override: str | None = None,
) -> str:
    """Write the approved package to the outbox and record that it was sent. Returns its id.

    ``manifest_sha256`` names the package the owner is looking at. Another tab may have approved
    another one since, so only that one is sent (``package_changed``), or already sent it
    (``no_open_cycle``).
    Everything is checked three times: before any file is read, again once the zip is built, and
    again with the validation locked while the zip is written. So a change by the owner is either
    seen by the last check or waits until this ends. A reader's answer stored during the write
    itself does not wait, and is not in the package. Sending a package that was already sent
    changes nothing.
    ``db`` is the pool, never a connection: the first two checks must commit before the write. The
    write itself has a connection of its own, because it can take minutes and the pool is small.
    """

    def hold(
        db: record.DbTarget = db, *, hold_settings: bool = True
    ) -> contextlib.AbstractAsyncContextManager[HeldForPackage]:
        return record.hold_for_package(
            db, validation_id, owner=owner, private_override=private_override,
            outbox_override=outbox_override, hold_settings=hold_settings,
        )

    async with hold() as held:
        package = held.now.package
        if package is None or package["manifest_sha256"] != manifest_sha256:
            if (package is not None and package["state"] == "written") or (
                await record.was_sent(held, manifest_sha256)  # in an earlier check
            ):
                raise RecordError("no_open_cycle")
            raise RecordError("not_approved" if package is None else "package_changed")
        package_id = str(package["package_id"])
        if package["state"] == "written":
            return package_id
        manifest = await _ready_to_send(held, package_id, manifest_sha256)
        files = shareable_files(held.now)

    # Has no name on disk, so it is gone when it is closed, even if the app is killed
    with tempfile.TemporaryFile() as content:
        await _build_zip(content, manifest, files, read_private)
        size = content.tell()
        content.seek(0)
        zip_sha256 = (await _in_thread(hashlib.file_digest, content, "sha256")).hexdigest()

        async with hold() as held:
            if _was_sent(held, package_id):
                return package_id
            await _ready_to_send(held, package_id, manifest_sha256)
            path = _outbox_path(held)
            give_up_at = asyncio.get_running_loop().time() + WRITE_SECONDS
            began, alone = await record.begin_package_write(held, path, zip_sha256)

        ended = True  # no write is on its way
        try:
            # The settings may change from here on: this volume is an outbox for good
            async with (
                record.own_connection(db) as conn, hold(conn, hold_settings=False) as held
            ):
                if _was_sent(held, package_id):
                    return package_id
                await _ready_to_send(held, package_id, manifest_sha256)
                check_outbox_path(path, held.outbox)
                content.seek(0)
                ended = False
                try:
                    async with asyncio.timeout_at(give_up_at):
                        await write_outbox(path, content, size=size)
                except TimeoutError:
                    raise RecordError("outbox_timeout") from None
                except (AuthExpired, PermanentFailure, RecordError):
                    ended = True  # refused, by the volume or before it was asked
                    raise
                ended = True
                await record.mark_package_written(held)
        except BaseException:
            if ended and alone:
                # If this fails too, the note stays, and only time ends it
                with contextlib.suppress(psycopg.Error, RecordError):
                    await record.end_package_write(db, package_id, began, owner=owner)
            raise
    return package_id


def _was_sent(held: HeldForPackage, package_id: str) -> bool:
    """Another request for the same package got there first."""
    package = held.now.package
    return (
        package is not None
        and package["package_id"] == package_id
        and package["state"] == "written"
    )


async def _ready_to_send(
    held: HeldForPackage, package_id: str, manifest_sha256: str
) -> dict[str, Any]:
    package = held.now.package
    if (
        package is None
        or package["package_id"] != package_id
        or package["manifest_sha256"] != manifest_sha256
    ):
        raise RecordError("package_changed")
    manifest = _check(
        held.now, package["manifest_sha256"], await approved_manifest(held.conn, held.now)
    )
    if package["outbox_path"] not in (None, _outbox_path(held)):
        # An earlier try may have left a zip in the other outbox, and this row remembers it
        raise RecordError("outbox_changed")
    return manifest


def _outbox_path(held: HeldForPackage) -> str:
    if held.now.package is None:
        raise RecordError("not_approved")
    return _path_in(held.outbox, held.now.package)


def _path_in(outbox: str | None, package: Row) -> str:
    """One path per approval, so an old write that lands late can never replace a newer package."""
    return f"{outbox}/{package['cycle_id']}-{package['package_id']}.zip"


def check_outbox_path(path: str, outbox: str) -> None:
    """The last look before the write: a file directly in the outbox, and nowhere else."""
    folder, _, name = path.rpartition("/")
    if folder != outbox or re.fullmatch(r"[A-Za-z0-9_-]+\.zip", name) is None:
        raise RecordError("outside_outbox")


async def write_outbox(
    path: str,
    content: BinaryIO,
    *,
    size: int,
    outbox: str,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """The ``OutboxWriter`` for a real volume, once ``outbox``, ``host`` and ``token`` are bound.

    It is here, not in ``volumes.py``, because nothing but the owner's request may reach it. The
    path is checked again against the ``outbox`` it was given. Fails with the errors of
    ``volumes.py``.
    """
    check_outbox_path(path, parse_volume(outbox))
    volumes._check_access(host, token)

    async def pieces() -> AsyncIterator[bytes]:
        while piece := await _in_thread(content.read, WRITE_CHUNK_BYTES):
            yield piece

    try:
        async with volumes._client(token, transport) as client:
            response = await client.put(
                volumes._url(host, path), params={"overwrite": "true"}, content=pieces(),
                headers={"Content-Length": str(size)},  # so that fewer bytes are an error
            )
    except httpx.HTTPError as error:
        raise volumes._failure(error) from None
    volumes._check_status(response, 200, 201, 204)


@contextlib.contextmanager
def _storing() -> Iterator[None]:
    try:
        yield
    except OSError as error:
        logger.error("The copy of a package was not stored: errno %s", error.errno)
        raise RecordError("copy_not_stored") from None


async def read_sent(
    path: str,
    zip_sha256: str,
    *,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> BinaryIO:
    """A copy of the package that was sent, from its first byte, once all of it has the recorded
    hash (#515). ``path`` and ``zip_sha256`` come from its ``written`` row, never from a request.

    The copy is what was compared, so what is in the volume may change after that. It has no name
    on disk and is gone when it is closed, which is up to the caller. ``package_altered`` if it is
    another file, ``package_gone`` if there is none, ``copy_not_stored`` if the disk is full.
    """
    try:
        check_outbox_path(path, parse_volume(path.rpartition("/")[0]))
    except RecordError:
        raise RecordError("not_a_package") from None
    volumes._check_access(host, token)
    with _storing():
        copy = tempfile.TemporaryFile()  # noqa: SIM115 - the caller closes it
    try:
        size, digest = 0, hashlib.sha256()

        def keep(chunk: bytes) -> None:
            digest.update(chunk)
            with _storing():
                copy.write(chunk)

        async with (
            asyncio.timeout(READ_SECONDS),
            volumes._client(token, transport) as client,
            client.stream("GET", volumes._url(host, path)) as response,
        ):
            if response.status_code == 404:
                raise RecordError("package_gone")
            volumes._check_status(response, 200)
            async for chunk in response.aiter_bytes(WRITE_CHUNK_BYTES):
                size += len(chunk)
                if size > MAX_ZIP_BYTES:
                    raise RecordError("package_altered")
                await _in_thread(keep, chunk)
        if digest.hexdigest() != zip_sha256:
            raise RecordError("package_altered")
        with _storing():
            copy.seek(0)  # writes out what is still in the buffer
        return copy
    except BaseException as error:
        with contextlib.suppress(OSError):  # it tries to write the rest once more
            copy.close()
        if isinstance(error, httpx.HTTPError):
            raise volumes._failure(error) from None
        if isinstance(error, TimeoutError):
            raise TemporaryFailure("timeout") from None
        raise


def leftover_packages(
    now: Snapshot, unsent: list[Row], outbox: str | None, approved: dict[str, Any] | None
) -> list[Row]:
    """Of ``record.unsent_packages``, those that are not what the owner approves of now. The
    current approval is not one: sending again puts the same zip in the same place."""
    stands = is_approved(now, outbox, approved)
    current = now.package["package_id"] if now.package and stands else None
    return [p for p in unsent if p["package_id"] != current]


async def take_back(
    db: AsyncConnectionPool,
    validation_id: str,
    *,
    remove: OutboxRemover,
    owner: str,
    outbox: str | None,
) -> int:
    """Remove what failed sends may have left in an outbox, and record it. Returns how many paths
    were cleared for good. The others stay listed, and are tried again next time: one that could
    not be removed, and one whose write may not have ended, so the zip could still land.

    ``outbox`` is the volume in use. The validation is locked meanwhile, but a send that lost its
    lock can still be writing.
    """
    cleared = 0
    async with (
        record.own_connection(db) as conn,
        record.hold_unsent(conn, validation_id, owner=owner) as (held, now, unsent),
    ):
        approved = await approved_manifest(held, now)
        for left in leftover_packages(now, unsent, outbox, approved):
            path, began_ago = left["outbox_path"], left["write_began_ago"]
            try:
                async with asyncio.timeout(REMOVE_SECONDS):
                    await remove(path)
            except (GatewayError, TimeoutError) as error:
                logger.warning(
                    "An unsent package was not removed: %s", getattr(error, "code", "timeout")
                )
                continue
            # As it was before the removal, so nothing could land after that
            if began_ago is None or began_ago > WRITE_SECONDS + ARRIVAL_SECONDS:
                await record.mark_package_removed(held, path)
                cleared += 1
    return cleared


async def remove_from_outbox(
    path: str, *, host: str, token: str, transport: httpx.AsyncBaseTransport | None = None
) -> None:
    """The ``OutboxRemover`` for a real volume. Removes only a package: an upload's path never
    looks like one."""
    check_outbox_path(path, parse_volume(path.rpartition("/")[0]))
    volumes._check_access(host, token)
    try:
        async with volumes._client(token, transport) as client:
            response = await client.delete(volumes._url(host, path))
    except httpx.HTTPError as error:
        raise volumes._failure(error) from None
    volumes._check_status(response, 200, 204, 404)


async def _in_thread(work: Callable[..., _T], *args: Any) -> _T:
    """Run ``work`` off the event loop. A cancelled caller still waits for it to end, because the
    caller then closes the file that the thread is using."""
    task = asyncio.create_task(asyncio.to_thread(work, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait([task])
        if not task.cancelled():
            task.exception()  # seen, so asyncio does not report it
        raise


async def _build_zip(
    content: BinaryIO, manifest: dict[str, Any], files: list[Row], read_private: PrivateReader
) -> None:
    """The manifest, its pages and the files, each file read again from the private volume and
    compared with its hash. Stored, not compressed, and with no dates, so the same manifest gives
    the same bytes."""
    pages = pages_of(manifest)
    if pages is None:  # not the ones that were approved
        raise RecordError("package_changed")
    with zipfile.ZipFile(content, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr(_entry("manifest.json"), canonical_json(manifest))
        for name, page in pages.items():
            archive.writestr(_entry(name), page.encode())
        for file in files:
            entry = _entry(entry_name(file["file_id"], file["name"]))
            entry.file_size = file["size_bytes"]
            size, digest = 0, hashlib.sha256()
            text = bytearray() if is_text(file["name"]) else None
            with archive.open(entry, "w") as out:
                async with contextlib.aclosing(
                    read_private(file["volume_path"], cap=MAX_FILE_BYTES)
                ) as chunks:
                    async for chunk in chunks:
                        size += len(chunk)
                        if size > file["size_bytes"]:
                            raise RecordError("file_changed")
                        digest.update(chunk)
                        if text is not None:
                            text += chunk
                        await _in_thread(out.write, chunk)
            if size != file["size_bytes"] or digest.hexdigest() != file["sha256"]:
                raise RecordError("file_changed")
            # Again, for a file that was checked by a version that did not look for this (#444)
            if text and (kind := await _in_thread(secret_in, text.decode("utf-8", "replace"))):
                raise SecretFound(
                    kind, f"Your file \u201c{_last_part(file['name'])}\u201d",
                    "Remove the file, take it out of the text and upload it again.",
                )


def _entry(name: str) -> zipfile.ZipInfo:
    entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    entry.create_system = 3  # the same bytes on every system
    entry.external_attr = 0o600 << 16
    return entry
