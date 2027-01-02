"""What the runner does with each kind of work: fetch, ask the reader, store (#377).

``make_handlers`` returns one handler per kind of ``validation_work``. A handler reads the record,
gets the file or the code with the owner's token, calls the reader for each checklist item that has
no answer yet, and stores each answer as soon as it has it. No reader logic lives here.

Every way a reader can fail is turned into the classes of ``gateway.py`` in ``_translated``; the
runner decides from those what happens to the row. What to ask an admin for is kept in the row's
``input.needs`` for the screen. It can name the owner, so it is never logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import shutil
import tempfile
import threading
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import httpx2
import openai
import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from codaf.interfaces.main_agent import DEFAULT_MAIN_AGENT_MODEL
from codaf.validation import compared, demo, diagram, log_checks, record, repo_source, review
from codaf.validation.file_checks import MAX_BYTES, CheckedFile, FileRefused, check_file
from codaf.validation.gateway import (
    AccessDenied,
    AuthExpired,
    GatewayError,
    PermanentFailure,
    TemporaryFailure,
    clip,
    storable,
)
from codaf.validation.log_checks import NoRowsYet
from codaf.validation.record import Row, Snapshot
from codaf.validation.runner import Handler, NotYet, Store, Work, WorkEnded
from codaf.validation.volumes import download

# One file is opened at a time in the whole process: a hostile pdf can take seconds of CPU and
# hundreds of MB. The thread holds it, so that stays true when a check outlives its handler.
_ONE_CHECK = threading.Lock()
# The code could not be read now, although the source may be fine
_REPO_MAY_WORK_LATER = frozenset({"timed_out", "unreadable"})


def make_handlers(
    db: AsyncConnectionPool[Any],
    *,
    host: str,
    review_model: str = DEFAULT_MAIN_AGENT_MODEL,
    transport: httpx.AsyncBaseTransport | None = None,
    review_transport: httpx2.AsyncBaseTransport | None = None,
) -> dict[str, Handler]:
    """The runner's ``handlers``. ``host`` is the workspace's https URL."""
    use = _Handlers(db, host, review_model, transport, review_transport)
    return {
        "check_file": _translated(use.check_file),
        "read_demo": _translated(use.read_demo),
        "propose_track": _translated(use.propose_track),
        "match_evidence": _translated(use.compare_file),
        "read_diagram": _translated(use.compare_file),
        "repo_review": _translated(use.repo_review),
        "log_check": _translated(use.log_check),
    }


# --- Errors -------------------------------------------------------------------------------------


def _translated(handler: Handler) -> Handler:
    async def run(work: Work, token: str, store: Store) -> None:
        try:
            await handler(work, token, store)
        except Exception as error:
            known = _known(error)
            if isinstance(known, AccessDenied) and known.statement:
                needs = {"code": known.code, "statement": known.statement}
                await store(_note, work.work_id, {"needs": needs})
            if known is error:
                raise
            # ``from None``: the message of the other can quote a header, a path or a reply
            raise known from None

    return run


def _known(error: Exception) -> Exception:
    """``error`` as the runner knows it; one it does not know stays as it is."""
    if isinstance(error, PermanentFailure) and error.code == "http_403":
        return AccessDenied("needs_grant")
    if isinstance(error, FileRefused):  # after it had passed: the stored file was changed
        return PermanentFailure(error.code)
    if isinstance(error, repo_source.RepoSourceError):
        later = error.code in _REPO_MAY_WORK_LATER
        return (TemporaryFailure if later else PermanentFailure)(error.code)
    if isinstance(error, httpx.TimeoutException | openai.APITimeoutError):
        return TemporaryFailure("timeout")
    if isinstance(error, httpx.HTTPError | openai.APIConnectionError):
        return TemporaryFailure("connection")
    if isinstance(error, openai.APIStatusError):
        status = error.status_code
        code = f"http_{status}"
        if status == 401:
            return AuthExpired(code)
        if status == 403:
            return AccessDenied("needs_grant")
        if status in (408, 409, 429) or status >= 500:
            return TemporaryFailure(code)
        return PermanentFailure(code)
    if isinstance(error, openai.APIError):
        return TemporaryFailure("unreadable_reply")
    return error


# --- Writes that ``record`` has no function for. Each runs inside ``store``. --------------------


async def _note(tx: psycopg.AsyncConnection, work_id: str, values: Mapping[str, Any]) -> None:
    """Add facts about a row's own run to its ``input``: never file text, never a token."""
    await tx.execute(
        "UPDATE codaf.validation_work SET input = input || %s WHERE work_id = %s",
        (Jsonb(dict(values)), work_id),
    )


async def _reject(tx: psycopg.AsyncConnection, file: Row, code: str) -> None:
    """Reject a file. A bundle stops being the cycle's source, so the owner is asked for one."""
    if await record.mark_file_rejected(tx, file["file_id"], code):
        await tx.execute(
            "UPDATE codaf.validation_cycles SET source_file_id = NULL, commit_sha = NULL"
            " WHERE cycle_id = %s AND source_file_id = %s",
            (file["cycle_id"], file["file_id"]),
        )


async def _propose_points(
    tx: psycopg.AsyncConnection, work: Work, points: Sequence[Row], sound: Mapping[str, Any]
) -> None:
    await record.propose_points(tx, work.input["file_id"], points)
    if sound:
        await _note(tx, work.work_id, sound)


async def _propose_track(
    tx: psycopg.AsyncConnection, work: Work, track: str | None, reason: str
) -> None:
    """A suggestion made while the owner chose is out of date, and is dropped."""
    chosen = await (
        await tx.execute(
            "SELECT track FROM codaf.live_validations WHERE validation_id = %s",
            (work.validation_id,),
        )
    ).fetchone()
    if chosen is not None and chosen[0] is None:
        await record.store_proposed_track(tx, work.validation_id, track, reason)


# --- The handlers -------------------------------------------------------------------------------


class _Handlers:
    def __init__(
        self,
        db: AsyncConnectionPool[Any],
        host: str,
        review_model: str,
        transport: httpx.AsyncBaseTransport | None,
        review_transport: httpx2.AsyncBaseTransport | None,
    ) -> None:
        self._db = db
        self._host = host
        self._review_model = review_model
        self._transport = transport
        self._review_transport = review_transport

    async def check_file(self, work: Work, token: str, store: Store) -> None:
        file = _file(await self._snapshot(work), work, state=None)
        if file["state"] != "received":
            return  # an earlier try got this far
        try:
            _, checked = await self._open(file, token)
        except FileRefused as refused:
            await store(_reject, file, refused.code)
            return
        # The length comes from the content, never from what the partner says
        await store(
            record.mark_file_checked, file["file_id"],
            media_type=checked.media_type, duration_s=checked.duration_s,
            has_sound=checked.has_sound,
        )

    async def read_demo(self, work: Work, token: str, store: Store) -> None:
        file = _file(await self._snapshot(work), work)
        content, checked = await self._open(file, token)
        length = checked.duration_s or 0.0
        points, sound = await demo.read_points(
            content, length, media_type=checked.media_type, has_sound=checked.has_sound,
            **self._as(token),
        )
        await store(_propose_points, work, _clean_points(points, length), sound)

    async def propose_track(self, work: Work, token: str, store: Store) -> None:
        now = await self._snapshot(work)
        if now.validation["track"] is not None:
            return
        track, reason = await demo.propose_track(
            compared.moments_that_count(now), now.validation["expectations"] or "",
            **self._as(token),
        )
        await store(_propose_track, work, track, clip(reason))

    async def compare_file(self, work: Work, token: str, store: Store) -> None:
        """One file against its items. What it is, not how it was labelled, picks the reader: a
        clip uploaded as ``other`` is watched like a demo."""
        now = await self._snapshot(work)
        file = _file(now, work)
        if not self._owed(now, work):
            return
        content, checked = await self._open(file, token)
        is_clip = checked.duration_s is not None
        source = "demo" if is_clip else record.FILE_SOURCE[file["kind"]]
        async for now, item in self._each(work, (source, file["file_id"])):
            _file(now, work)  # or it was removed meanwhile
            expectations = now.validation["expectations"] or ""
            if is_clip:
                answer = await demo.match(
                    content, checked.duration_s or 0.0, item, expectations,
                    compared.moments_that_count(now, file["file_id"]),
                    media_type=checked.media_type, has_sound=checked.has_sound, **self._as(token),
                )
            else:
                answer = await diagram.read_diagram(
                    content, checked.media_type, item, expectations, **self._as(token)
                )
            await _observe(store, item["id"], source, file["file_id"], answer, now)

    async def repo_review(self, work: Work, token: str, store: Store) -> None:
        now = await self._snapshot(work)
        if not self._owed(now, work):
            return
        async with self._source(now, work, token) as source:
            newest = work.input.get("commit_sha") or await repo_source.resolve_head(source)
            commit = await store(record.resolve_commit, work.work_id, newest)
            if commit is None:
                return  # the source changed, or another row reviews this commit
            async with repo_source.commit_tree(source, commit) as tree:
                async for now, item in self._each(work, ("repo", commit)):
                    try:
                        answer = await review.review_item(
                            tree, item, now.validation["expectations"] or "", token=token,
                            workspace_host=self._host, model=self._review_model,
                            transport=self._review_transport,
                        )
                    except openai.PermissionDeniedError:
                        raise AccessDenied(
                            "needs_grant",
                            "Ask a workspace admin for access to the model"
                            f" {self._review_model}.",
                        ) from None
                    await _observe(store, item["id"], "repo", commit, answer, now)

    async def log_check(self, work: Work, token: str, store: Store) -> None:
        now = await self._snapshot(work)
        items = self._owed(now, work)
        said_before = {
            o["item_id"] for o in compared.counting(now) if o["source"] == "log"
            and o["observation"] != "not_found" and o["work_id"] != work.work_id
        }
        settings = await record.get_settings(self._db)
        today = datetime.now(UTC).date()

        async def keep(answers: Mapping[str, tuple[str, dict[str, Any]]]) -> None:
            for item_id, answer in answers.items():
                # The OpenSharing checks read what exists now, so they have no window
                window = answer[1].get("window") or f"{today}/{today}"
                await _observe(store, item_id, "log", window, answer)

        async def has_warehouse() -> None:
            await store(_note, work.work_id, {"has_warehouse": True})  # ``compared.searching``

        if not items:
            return
        try:
            found = await log_checks.run_log_check(
                items, user_agent=work.input.get("user_agent"),
                warehouse_id=settings["warehouse_id"],
                has_warehouse=has_warehouse, **self._as(token),
            )
        except GatewayError as error:
            await keep(error.found)
            # These were searched for in the whole window. What an earlier search said is over
            await keep({
                i: ("not_found", {**seen, "asked_with": compared.NO_ROWS_YET})
                for i, seen in error.waiting.items() if i in said_before
            })
            # For the owner: one item can fail while the row goes on waiting for the others
            if error.failed or work.input.get("failed_items"):
                await store(_note, work.work_id, {"failed_items": error.failed})
            # An item that can never be answered must not end the wait of the others
            if error.waiting and isinstance(error, NoRowsYet | PermanentFailure):
                if not work.last_poll:
                    raise NotYet from None
                await keep({i: ("not_found", seen) for i, seen in error.waiting.items()})
                if isinstance(error, NoRowsYet):
                    return
            raise
        await keep(found)
        if work.input.get("failed_items"):  # what failed the time before has its answer now
            await store(_note, work.work_id, {"failed_items": {}})

    # --- What they share --------------------------------------------------------------------------

    def _as(self, token: str) -> dict[str, Any]:
        return {"host": self._host, "token": token, "transport": self._transport}

    async def _snapshot(self, work: Work) -> Snapshot:
        """The validation as its owner sees it, or ``WorkEnded`` once the row's cycle is over."""
        now = await record.get_validation(self._db, work.validation_id, owner=work.launched_by)
        if now.cycle["cycle_id"] != work.cycle_id or not now.is_open:
            raise WorkEnded
        return now

    @staticmethod
    def _owed(
        now: Snapshot, work: Work, reads: tuple[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """The row's items that count and that it still has to ask about."""
        wanted = set(compared.owed(now, work.kind, work.input, work.work_id, reads=reads))
        return [r.item.model_dump(mode="json") for r in now.results if r.item.id in wanted]

    async def _each(
        self, work: Work, reads: tuple[str, str]
    ) -> AsyncIterator[tuple[Snapshot, dict[str, Any]]]:
        """The row's items one by one, with the record as it is at that moment: an answer given
        meanwhile can rule an item out, and its model call would be for nothing."""
        given: set[str] = set()
        while True:
            now = await self._snapshot(work)
            item = next((i for i in self._owed(now, work, reads) if i["id"] not in given), None)
            if item is None:
                return
            given.add(item["id"])
            yield now, item

    async def _open(self, file: Row, token: str) -> tuple[bytes, CheckedFile]:
        """The stored file, checked against what was uploaded every time it is read.

        A reader gets the type, the length and the sound track from this too: they are not all in
        the record, and the file in the volume can have been changed since.
        """
        parts = []
        try:
            async with contextlib.aclosing(
                download(file["volume_path"], cap=MAX_BYTES[file["kind"]], **self._as(token))
            ) as chunks:
                async for chunk in chunks:
                    parts.append(chunk)
        except PermanentFailure as error:
            if error.code == "too_large":  # the upload was not, so this is another file
                raise FileRefused("file_changed") from None
            if error.code == "http_403":
                volume = "/".join(file["volume_path"].split("/")[:5])
                raise AccessDenied(
                    "needs_grant", f"Ask an admin for READ VOLUME on {volume}."
                ) from None
            raise
        content = b"".join(parts)
        parts.clear()
        checked = await _alone(
            partial(check_file, file["kind"], file["name"], content, size=file["size_bytes"],
                    sha256=file["sha256"]),
        )
        return content, checked

    @contextlib.asynccontextmanager
    async def _source(
        self, now: Snapshot, work: Work, token: str
    ) -> AsyncIterator[str | Path]:
        """The public repo, or the partner's bundle as a file that lasts as long as the block."""
        if work.input.get("repo"):
            yield work.input["repo"]
            return
        content, _ = await self._open(_file(now, work), token)
        folder = Path(tempfile.mkdtemp(prefix="codaf_source_"))  # 0700
        try:
            path = folder / "source.bundle"
            await asyncio.to_thread(path.write_bytes, content)
            del content
            yield path
        finally:
            shutil.rmtree(folder, ignore_errors=True)


async def _alone(check: Callable[[], CheckedFile]) -> CheckedFile:
    """Run ``check`` in a thread, after any other. A daemon one: unlike a pool's threads, it
    cannot hold up the end of the process, which would wait for a check nobody needs any more."""
    loop = asyncio.get_running_loop()
    answer: asyncio.Future[CheckedFile] = loop.create_future()

    def settle(checked: CheckedFile | None, error: BaseException | None) -> None:
        if answer.done():  # the handler was stopped
            return
        if error is not None:
            answer.set_exception(error)
        else:
            answer.set_result(checked)  # type: ignore[arg-type]

    def run() -> None:
        checked, error = None, None
        with _ONE_CHECK:
            if answer.cancelled():
                return
            try:
                checked = check()
            except BaseException as exc:  # noqa: BLE001 - raised in the handler instead
                error = exc
        with contextlib.suppress(RuntimeError):  # the loop closed first
            loop.call_soon_threadsafe(settle, checked, error)

    threading.Thread(target=run, name="validation-check", daemon=True).start()
    return await answer


def _file(now: Snapshot, work: Work, *, state: str | None = "checked") -> Row:
    for file in now.files:
        if file["file_id"] == work.input["file_id"] and state in (None, file["state"]):
            return file
    raise WorkEnded  # removed meanwhile


def _clean_points(points: Sequence[Mapping[str, Any]], length: float) -> list[Row]:
    """The points that can be stored: some words, and a time inside the clip."""
    clean = []
    for point in points:
        start, what = point.get("start_s"), clip(str(point.get("what") or ""), 2000)
        is_time = isinstance(start, int | float) and not isinstance(start, bool)
        if what and is_time and math.isfinite(start) and 0 <= start <= length:
            evidence = clip(str(point.get("evidence") or ""))
            clean.append({"start_s": float(start), "what": what, "evidence": evidence})
    return clean


async def _observe(
    store: Store, item_id: str, source: str, subject: str, answer: tuple[str, dict[str, Any]],
    now: Snapshot | None = None,
) -> None:
    """``now``: the record that the question was made from, for a model's answer."""
    evidence = storable(answer[1])
    if now is not None:
        evidence["asked_with"] = compared.asked_with(now, source, subject)
        evidence["said"] = compared.said_with(now, source, subject)
    await store.observe(item_id, source, subject, answer[0], evidence)
