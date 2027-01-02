#!/usr/bin/env python3
"""The live test of the interview, and the gate (#568).

The real agent: the validation app's Agent Bricks agent, with its tools, instructions and second
reader, as ``codaf.editions`` builds it for the validation app. Real Postgres: one ``pgserver``,
started here and stopped at the end. Real models through Unity Gateway. A model plays each made-up
partner of ``interview_products.json`` from its truth sheet only (``interview_partner.py``). Each
talk starts on an empty validation, ends with the partner's press on the card, and is graded by
``interview_grading.py``.

    uv run --no-sync python scripts/spikes/interview_live.py --profile <CLI profile> \\
        [--products acme_sync,harborline_segments] [--runs 3] [--out talks.json]

The profile is required and has no default: no profile, workspace or token is in any file. The
token is taken from the Databricks CLI (``databricks auth token``) inside this script, kept in
memory only and taken again before it expires. It is never printed, logged, written or put on a
command line. The talks, which are all made up, go to ``--out``.

At most 4 talks run at once. Only all 42 talks (3 of each product, the default) are the gate.
Exit 0: the gate passed. 1: it did not, or it was a smoke run (fewer products or runs). 2: the
harness or the partner model failed: not a gate round, so it uses up none of the three.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextvars import ContextVar
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "backend")]

import interview_partner as partner  # noqa: E402
from interview_grading import (  # noqa: E402
    HARNESS_FAILED,
    PRODUCTS,
    Card,
    Line,
    Product,
    Record,
    Turn,
    end_of,
    load_products,
    plants,
    questions_in,
    score_of,
    sheet_problems,
    verdict,
    with_plants,
)

MOST_AT_ONCE = 4
# The first message, the six questions, one from the second reader, and one after the end
MAX_MESSAGES = 10
TURN_SECONDS = 300.0
REFRESH_BEFORE = 600.0  # seconds before a token expires
SETTINGS = SimpleNamespace(
    app_host="partyfact.example.com", developer_mode=False, validation_private_volume=None,
    validation_outbox_volume=None,
)
_TALK: ContextVar[str] = ContextVar("pf_interview_talk", default="")
READS: dict[str, list[Any]] = {}  # what the second reader gave in each talk
# Each call of note_product in a turn, by turn_id: what the agent noted, and what the tool said
NOTES: dict[str, list[dict[str, Any]]] = {}


# --- The sign-in ----------------------------------------------------------------------------


class CliFailed(RuntimeError):
    """A Databricks CLI command failed. Its message holds no output of the command."""


def _cli(*args: str) -> dict[str, Any]:
    """A Databricks CLI command's JSON, read in memory. Neither its output nor its errors are
    shown: they can hold a token or the workspace."""
    exe = shutil.which("databricks")
    if exe is None:
        raise CliFailed("The Databricks CLI is not installed.")
    done = subprocess.run(  # noqa: S603 - the CLI's own path, and no token in the arguments
        [exe, *args, "--output", "json"], capture_output=True, text=True, timeout=120, check=False)
    if done.returncode != 0:
        raise CliFailed(f"`databricks {' '.join(args[:2])}` failed (exit {done.returncode}).")
    return json.loads(done.stdout)


def host_of(profile: str) -> str:
    host = str(_cli("auth", "describe", "--profile", profile)["details"]["host"]).rstrip("/")
    return host if "://" in host else f"https://{host}"


class CliToken:
    """The profile's short-lived token, in memory only."""

    def __init__(self, profile: str) -> None:
        self._profile = profile
        self._token = ""
        self._until = 0.0
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        return "CliToken(...)"

    async def get(self) -> str:
        async with self._lock:
            if time.time() > self._until - REFRESH_BEFORE:
                data = await asyncio.to_thread(_cli, "auth", "token", "--profile", self._profile)
                self._token = str(data["access_token"])
                self._until = time.time() + float(data.get("expires_in") or 0)
            return self._token


# --- Postgres, the agent and the second reader ----------------------------------------------


@contextlib.contextmanager
def postgres() -> Iterator[str]:
    """One embedded Postgres for this run, stopped and removed at the end."""
    import pgserver

    data = Path(tempfile.mkdtemp(prefix="pf_interview_pg_"))  # a short socket path
    server = pgserver.get_server(str(data), cleanup_mode="stop")
    try:
        yield server.get_uri()
    finally:
        server.cleanup()
        shutil.rmtree(data, ignore_errors=True)


class _Runner:
    """The app has a runner, and the agent's state says so. Nothing here waits for it."""

    def kick(self, reason: str) -> None:
        return None


def watch_the_second_reader() -> None:
    """Keep what the second reader gives in each talk. It is called as it is, once a talk."""
    from codaf.validation import interview_tool

    real = interview_tool.read_again

    async def read_again(talk: Any, drafted: Any, **given: Any) -> Any:
        doubts = await real(talk, drafted, **given)
        READS.setdefault(_TALK.get(), []).append(doubts)
        return doubts

    interview_tool.read_again = read_again


def doubted(reads: Sequence[Any]) -> frozenset[str] | None:
    """What the second reader doubted in one talk, over its reads: at most two, the second after
    answers that came after the second look. None: no read gave an answer."""
    answered = [read.facts for read in reads if read is not None]
    return frozenset().union(*answered) if answered else None


def watch_the_note_tool() -> None:
    """Keep each call of ``note_product``: its arguments and the tool's answer (what was noted, and
    what was refused and why). The talks are made up, so they may stay in the run's output."""
    from codaf.validation import interview_tool

    real = interview_tool.build_note_tool

    def build_note_tool(db: Any, turn: Any, **given: Any) -> Any:
        tool = real(db, turn, **given)
        invoke = tool.on_invoke_tool

        async def on_invoke_tool(ctx: Any, raw: str) -> str:
            reply = await invoke(ctx, raw)
            NOTES.setdefault(turn.turn_id, []).append(
                {"args": json.loads(raw or "{}"), "reply": json.loads(reply)})
            return reply

        tool.on_invoke_tool = on_invoke_tool
        return tool

    interview_tool.build_note_tool = build_note_tool


def build_agent(pool: Any, dsn: str, host: str, model: str) -> Any:
    from codaf.a2ui.engine import A2UIEngine
    from codaf.agentbricks.agent import AgentBricksMainAgent
    from codaf.agentbricks.store import build_engine
    from codaf.validation.part import ValidationAgent

    runner = _Runner()
    part = ValidationAgent(conn=pool, settings=SETTINGS, runner=lambda: runner, workspace_host=host)
    return AgentBricksMainAgent(
        conn=pool, a2ui_engine=A2UIEngine(workspace_host=host, db=pool), workspace_host=host,
        engine=build_engine(dsn), parts=[part], model=model)


async def one_turn(agent: Any, turn: Any) -> tuple[str, str]:
    """The turn's outcome and the agent's reply, as the page shows it."""
    from codaf.interfaces.main_agent import MainAgentEventKind

    outcome, text = "no_answer", ""
    try:
        async with asyncio.timeout(TURN_SECONDS):
            async for event in agent.stream_turn(turn):
                if event.kind == MainAgentEventKind.DONE:
                    outcome = str(event.payload.get("outcome") or "")
                    text = str(event.payload.get("text") or "")
                elif event.kind == MainAgentEventKind.ERROR:
                    outcome = "error"
    except TimeoutError:
        outcome = "timeout"
    return outcome, text


# --- One talk -------------------------------------------------------------------------------


def _card(summary: Any) -> Card:
    def lines(part: Sequence[Any]) -> tuple[Line, ...]:
        return tuple(Line(tuple(x.fact_ids), x.source, x.quote) for x in part)

    return Card(lines(summary.does), lines(summary.does_not), lines(summary.not_clear))


def owner_of(product: Product, run: int) -> str:
    return f"partner-{product.id}-{run}@example.com"


async def new_talk(db: Any, product: Product, run: int) -> tuple[str, str]:
    """A new validation with the product's two names, and its talk started, as the page does.
    The validation and its owner. Each talk is a partner, and a team of its own: a team has one
    validation of a product per type, and the three talks of a product share this database."""
    from codaf.validation import interview_store as store
    from codaf.validation import record

    owner = owner_of(product, run)
    vid = await record.create_validation(
        db, partner_name=product.partner_name, product_name=product.product_name,
        launched_by=owner, team_id=f"talk-{product.id}-{run}")
    await store.start(db, vid, owner=owner)
    return vid, owner


async def talk(world: SimpleNamespace, product: Product, run: int) -> Record:
    """From an empty validation to the partner's press on the card."""
    from codaf.interfaces.main_agent import MainAgentTurn
    from codaf.validation import interview_store as store
    from codaf.validation import record
    from codaf.validation.record import RecordError

    key = f"{product.id}-{run}"
    _TALK.set(key)
    began = time.monotonic()
    pool, calls = world.pool, {"partner": 0}
    vid, owner = await new_talk(pool, product, run)
    said = [("agent", partner.OPENING.format(product=product.product_name))]
    turns: list[Turn] = []
    noted: list[tuple[dict[str, Any], ...]] = []
    failed: list[str] = []
    ending = False
    for n in range(1, MAX_MESSAGES + 1):
        try:
            text = await partner.say(
                product, plants(product, n), said, host=world.host,
                token=await world.token.get(), model=world.partner_model)
        except partner.PartnerFailed as error:
            failed.append(f"partner: {error}")
            break
        calls["partner"] += 1
        text, turn_id = with_plants(product, n, text), f"{key}-m{n}"
        outcome, reply = await one_turn(world.agent, MainAgentTurn(
            owner_user=owner, prompt=text, mode="chat", obo_token=await world.token.get(),
            turn_id=turn_id, validation_id=vid))
        now = await store.read(pool, vid, owner=owner)
        asked = next((a.about for a in now.talk.asked if a.turn_id == turn_id), None)
        turns.append(Turn(text, reply, outcome == "ok", now.state, asked))
        noted.append(tuple(NOTES.pop(turn_id, ())))
        if outcome != "ok":
            failed.append(f"agent: {outcome}")
            break
        said += [("partner", text), ("agent", reply)]
        if ending:
            break
        ending = end_of(turns) is not None  # one more message after the end, as people do
    now = await store.read(pool, vid, owner=owner)
    reads = READS.get(key, [])
    if now.second_look == "done" and not reads:
        failed.append("harness: the second reader ran, and its answer was not seen")
    calls["reader"] = len(reads)
    draft, track, stored = now.talk.draft, None, {}
    try:
        await press_the_card(pool, vid, product, owner=owner)
    except RecordError as error:
        failed.append(f"press: {error.code}")
    else:
        stored_now = await record.get_validation(pool, vid, owner=owner)
        track, stored = stored_now.validation["track"], dict(stored_now.basis.facts)
    return Record(
        product=product.id, run=run, turns=tuple(turns), failed=tuple(failed), track=track,
        card=_card(now.summary), stored=stored,
        doubts=doubted(reads),
        description=draft.description, tip=draft.tip, user_agent=draft.user_agent, calls=calls,
        seconds=round(time.monotonic() - began, 1), notes=tuple(noted))


async def press_the_card(db: Any, vid: str, product: Product, *, owner: str) -> None:
    """The partner's last step, scripted from its sheet and not played by the model: "Change
    something", each question that it does not know "Not sure", and "Accept". With the functions
    behind the page's ``PUT`` and ``POST .../interview/confirm``: ``edit`` with a choice for each
    of those lines, then ``confirm`` with the card that this gave."""
    from codaf.validation import interview_store as store

    card = await store.read(db, vid, owner=owner)
    if unsure := {f: "unclear" for f, v in product.truth.facts.items() if v == "unknown"}:
        card = await store.edit(db, vid, card.digest, store.Card(choices=unsure), owner=owner)
    await store.confirm(db, vid, card.digest, owner=owner)


async def _model_calls(pool: Any, owner: str) -> dict[str, int]:
    """The agent's and the conversation summary's, as the app records them."""
    from codaf.agentbricks.memory import SUMMARY_MODE

    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT mode = %s, COUNT(*) FROM codaf.llm_calls WHERE launched_by = %s GROUP BY 1",
            (SUMMARY_MODE, owner))
        rows = dict(await cur.fetchall())
    return {"agent": int(rows.get(False, 0)), "summary": int(rows.get(True, 0))}


# --- The run --------------------------------------------------------------------------------


async def run(args: argparse.Namespace) -> int:
    from psycopg_pool import AsyncConnectionPool

    from codaf.db.migrations import run_migrations

    every = {p.id: p for p in load_products(PRODUCTS)}
    wanted = args.products.split(",") if args.products else list(every)
    if unknown := [name for name in wanted if name not in every]:
        raise SystemExit(f"No such product: {', '.join(unknown)}")
    planned = [every[name] for name in wanted]
    if broken := [f"{p.id}: {why}" for p in planned for why in sheet_problems(p)]:
        raise SystemExit("These truth sheets cannot be graded:\n" + "\n".join(broken))
    token, host = CliToken(args.profile), host_of(args.profile)
    await token.get()  # a sign-in that fails, fails before anything starts
    watch_the_second_reader()
    watch_the_note_tool()
    began = time.monotonic()
    with postgres() as dsn:
        pool = AsyncConnectionPool(dsn, min_size=2, max_size=12, open=False,
                                   kwargs={"autocommit": True})
        await pool.open()
        try:
            async with pool.connection() as conn:
                await run_migrations(conn)
            agent = build_agent(pool, dsn, host, args.agent_model)
            world = SimpleNamespace(pool=pool, agent=agent, host=host, token=token,
                                    partner_model=args.partner_model)
            gate = asyncio.Semaphore(args.at_once)

            async def one(product: Product, n: int) -> Record:
                async with gate:
                    try:
                        return await talk(world, product, n)
                    except Exception as error:  # noqa: BLE001 - its type only: text can be in it
                        return Record(product.id, n, (), (f"harness: {type(error).__name__}",),
                                      None, None, {}, None)

            try:
                records = await asyncio.gather(*(
                    one(p, n) for p in planned for n in range(1, args.runs + 1)))
            finally:
                await agent.aclose()
            try:
                records = [replace(r, calls={**r.calls, **await _model_calls(
                    pool, owner_of(every[r.product], r.run))}) for r in records]
            except Exception as error:  # noqa: BLE001 - the talks are kept all the same
                print(f"The agent's model calls were not counted ({type(error).__name__}).")
        finally:
            await pool.close()
    result = verdict(list(every.values()), records)
    _write(args, result, records, time.monotonic() - began)
    _report(result, every, time.monotonic() - began)
    return 0 if result.passed else 2 if HARNESS_FAILED in result.problems else 1


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, frozenset | set):
        return sorted(value)
    return value


def _write(args: argparse.Namespace, result: Any, records: Sequence[Record], took: float) -> None:
    out = Path(args.out) if args.out else Path(tempfile.gettempdir()) / (
        f"interview-live-{time.strftime('%Y%m%d-%H%M%S')}.json")
    by_talk = {(r.product, r.run): why for r, why in result.talks}
    out.write_text(json.dumps({
        "passed": result.passed, "problems": list(result.problems),
        "wrong_yes": list(result.wrong_yes), "seconds": round(took, 1),
        "talks": [{**_jsonable(asdict(r)), "problems": list(by_talk.get((r.product, r.run), ())),
                   "score": score_of(r.track, r.stored) if r.track else None} for r in records],
    }, indent=2, ensure_ascii=False) + "\n")
    print(f"The talks: {out}")
    if args.drafts:
        Path(args.drafts).write_text(json.dumps([
            {"product": r.product, "run": r.run, "track": r.track, "description": r.description,
             "tip": r.tip, "user_agent": r.user_agent, "facts": dict(sorted(r.stored.items()))}
            for r in records if r.track], indent=2, ensure_ascii=False) + "\n")


def _report(result: Any, every: dict[str, Product], took: float) -> None:
    for record, why in result.talks:
        end = end_of(record.turns)
        asking = sum(bool(questions_in(t.agent)) for t in record.turns[:end])
        calls = ", ".join(f"{k} {v}" for k, v in record.calls.items())
        print(f"{record.product} #{record.run}: {'passed' if not why else 'FAILED'}."
              f" {len(record.turns)} messages, {asking} with a question;"
              f" score {score_of(record.track, record.stored) if record.track else '-'}"
              f"{'' if every[record.product].truth.answers_everything else ' (only reported)'};"
              f" model calls: {calls}; {record.seconds:.0f} s")
        for one in why:
            print(f"    {one}")
    wrong, answers = result.wrong_yes
    print(f"Wrong yeses: {wrong} in {answers} stored answers.")
    for one in result.problems:
        print(f"FAILED: {one}")
    outcome = (HARNESS_FAILED if HARNESS_FAILED in result.problems
               else "smoke, not the gate" if not result.gate
               else "the gate passed" if result.passed else "the gate did NOT pass")
    print(f"{len(result.talks)} talks in {took:.0f} s: {outcome}.")


def main(argv: Sequence[str] | None = None) -> int:
    from codaf.interfaces.main_agent import DEFAULT_MAIN_AGENT_MODEL

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--profile", required=True, help="the Databricks CLI profile to sign in")
    parser.add_argument("--products", default="", help="ids, comma-separated (default: all)")
    parser.add_argument("--runs", type=int, default=3, help="talks of each product (default 3)")
    parser.add_argument("--at-once", type=int, default=MOST_AT_ONCE,
                        choices=range(1, MOST_AT_ONCE + 1), help="talks at once (at most 4)")
    parser.add_argument("--out", default="", help="where the talks go (default: a temp file)")
    parser.add_argument("--drafts", default="", help="also write the final drafts here")
    parser.add_argument("--agent-model", default=DEFAULT_MAIN_AGENT_MODEL)
    parser.add_argument("--partner-model", default=partner.MODEL)
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs is at least 1")
    logging.basicConfig(level=logging.WARNING)
    try:
        return asyncio.run(run(args))
    except Exception as error:  # noqa: BLE001 - its type only: a text can be in it
        why = str(error) if isinstance(error, CliFailed) else type(error).__name__
        print(f"{HARNESS_FAILED} ({why}).")
        return 2


if __name__ == "__main__":
    sys.exit(main())
