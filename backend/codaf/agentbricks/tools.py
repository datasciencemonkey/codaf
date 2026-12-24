"""MainAgent tools for the embedded Agent Bricks agent (#182, spec §5.1 table).

* **Bounded tools** (``render_surface``, ``draft_tickets``, ``list_factories``, ``query_runs``,
  ``get_run``, ``list_sandboxes``, ``invoke_mcp_tool``) live in ``codaf.agentbricks.bounded``
  (moved out of the retired orchestrator, #257, with the same names and JSON schemas).
* **Genie One** (#221): ``genie_ask`` is the agent's own tool (``build_genie_tool``), so the agent
  routes data questions itself: no modes, and its turns land in ``codaf.turns``.
* **New tools**: ``dispatch_run`` (#221: proposes one run on a public repo named in chat; never
  approves, launches, or changes an approved ticket or a factory config), ``run_status``
  (read-only), ``read_evidence`` (the stored evidence pack summary, #187), and the read-only
  skills tools (#187, ``build_skills_tools``: the built-in skills from the app bundle since #264,
  plus the owner's Unity Catalog skills through the Skills MCP).
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import httpx
from agents import FunctionTool, RunContextWrapper

from codaf.a2ui.engine import A2UIValidationError
from codaf.agentbricks.bounded import MAX_TOOL_RESULT_BYTES, cap_tool_result, redact
from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import (
    CHAT_ISSUE_BASE,
    MAIN_AGENT_INTAKE_SOURCE,
    MAX_PENDING_PROPOSALS,
    FactoryConfig,
    FactoryRepo,
    IntakeRepo,
)
from codaf.evidence.store import load_evidence_summary
from codaf.genie.client import GenieAuthRequiredError, build_genie_a2ui_blocks, mcp_http_status
from codaf.github.parser import compute_ticket_hash
from codaf.github.public_repo import PublicRepo, lookup_public_repo, repo_slug
from codaf.memory.conversation import load_genie_conversation, save_genie_conversation
from codaf.skills.mcp import skills_tool_call
from codaf.skills.partner import Track

if TYPE_CHECKING:
    from codaf.api.views import Via

logger = logging.getLogger(__name__)

DISPATCH_SOURCE = MAIN_AGENT_INTAKE_SOURCE


def _json_tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
    fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    secrets: tuple[str, ...] = (),
    max_bytes: int = MAX_TOOL_RESULT_BYTES,
) -> FunctionTool:
    async def _invoke(_ctx: RunContextWrapper[Any], raw_args: str) -> str:
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError as exc:
            return json.dumps({"error": f"Invalid tool arguments: {exc.msg}"})
        if not isinstance(args, dict):
            return json.dumps({"error": "Tool arguments must be a JSON object"})
        try:
            text = json.dumps(await fn(args), default=str)
            return redact(cap_tool_result(text, max_bytes=max_bytes), secrets)
        except (TypeError, ValueError) as exc:
            return redact(json.dumps({"error": str(exc)}), secrets)
        except Exception as exc:  # e.g. a database error: a type name only, never its text
            return json.dumps({"error": f"{name} failed ({type(exc).__name__})"})

    return FunctionTool(
        name=name,
        description=description,
        params_json_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": required,
        },
        on_invoke_tool=_invoke,
        strict_json_schema=False,
    )


RepoLookup = Callable[[str], Awaitable[PublicRepo]]
# #264: list_skills carries the 57 built-in skills (about 7.3 KiB, one short line each) plus the
# owner's Unity Catalog list; the default cap would cut the list, and its UC half, mid-JSON.
LIST_SKILLS_MAX_BYTES = 16 * 1024
# #221 review: the approval card (title only, today) must show everything the worker will run, so
# a chat ask is one line (whitespace collapsed) of at most this many characters, which is the
# ticket title, the PR title and the run's intent alike. Raise it once the card shows `intent`.
CHAT_INTENT_CHARS = 200


def _repo_key(repo: Any) -> str | None:
    try:
        return repo_slug(str(repo or "")).lower()
    except ValueError:
        return None


def repo_factory_id(slug: str) -> str:
    """The id of a repo's own factory (created by ``dispatch_run`` when the owner has none)."""
    digest = hashlib.sha256(slug.lower().encode()).hexdigest()[:8]
    return f"gh-{slug.lower().replace('/', '-')}"[:100] + f"-{digest}"


async def _owner_repo_factory(db: Any, *, owner_user: str, slug: str) -> dict[str, Any] | None:
    """The owner's oldest Sandbox factory for ``slug`` (any spelling of the repo), or None.

    A config saved before #205 that still names ``in_app`` is skipped: its runs would only fail.
    """
    for item in await FactoryRepo(db).list_factories(owner=owner_user):
        config = item.get("config") or {}
        if config.get("execution_target") == "in_app":
            continue
        if _repo_key(config.get("repo")) == slug.lower():
            return item
    return None


def _launch_body(issue_number: int) -> str:
    return json.dumps({"action": "launch", "issues": [issue_number]})


async def dispatch_run(
    conn: DbTarget,
    *,
    owner_user: str,
    repo: str,
    intent: str,
    lookup: RepoLookup = lookup_public_repo,
    turn_id: str | None = None,
    via: Via,
    mcp_client: str | None = None,
) -> dict[str, Any]:
    """Propose one run of ``intent`` on a public GitHub repo. Never approves, launches or gates.

    #221: repos come from chat. The repo must pass the Sandbox clone rules and exist publicly
    (``lookup``), else nothing is written and the agent can say it cannot find it. Then, in one
    transaction: the owner's factory for the repo (created when there is none, never changed),
    one **unapproved** chat ticket holding the ask (one line of at most ``CHAT_INTENT_CHARS``,
    which is also its title, so the approval card shows all of it; ``CHAT_ISSUE_BASE``
    numbering, the factory's ``allowed_paths``; an identical unapproved one is reused),
    and one ``codaf.intake`` row (``source='main_agent'``) naming it, reused when queued already.
    The owner approves or dismisses it as a proposed run in Needs you (the Floor); approval queues
    the run and the 6-check Gate decides when it starts, exactly as for a GitHub issue.
    A new proposal records ``turn_id``, the agent turn that raised it (#220: the card and the run
    chips under that turn); a reused one stays under the turn that first raised it. It also
    records ``via`` (#346): the chat agent's ``app``, or ``mcp`` with the MCP client's
    self-reported name for the ``/mcp`` ``start_run`` tool; a reused one keeps its first.
    """
    ask = " ".join((intent or "").split())
    if not ask:
        raise ValueError("intent is required")
    if len(ask) > CHAT_INTENT_CHARS:
        return {
            "status": "intent_too_long",
            "chars": len(ask),
            "note": f"Keep intent to at most {CHAT_INTENT_CHARS} characters, in the owner's "
            "words, so the approval card shows all of it. Ask the owner to split a larger task.",
        }
    try:
        slug = repo_slug(repo)
    except ValueError:
        return {
            "status": "invalid_repo",
            "repo": str(repo or "")[:200],
            "note": "Name a public GitHub repo as owner/name or https://github.com/owner/name.",
        }
    found = await lookup(slug)
    if found.status == "not_found":
        return {
            "status": "repo_not_found",
            "repo": slug,
            "note": "GitHub has no public repo by that name. Tell the owner you can't find it "
            "and ask them to check the owner/name; never guess another repo.",
        }
    if found.status != "found":
        return {
            "status": "repo_check_unavailable",
            "repo": slug,
            "note": "GitHub could not be reached to check the repo. Nothing was recorded; ask "
            "the owner to try again shortly.",
        }
    title = ask  # the whole ask, as the owner approves it
    body_hash = compute_ticket_hash(title, ask)
    async with acquire_connection(conn) as db, db.transaction():
        factory = await _owner_repo_factory(db, owner_user=owner_user, slug=found.slug)
        reuse: int | None = None
        if factory is not None:
            fid0 = str(factory["factory_id"])
            # Serializes this factory's chat-ticket numbering (parallel tool calls in one turn)
            await db.execute(
                "SELECT 1 FROM codaf.factories WHERE factory_id = %s FOR UPDATE", (fid0,)
            )
            cur = await db.execute(
                """
                SELECT issue_number FROM codaf.tickets
                WHERE factory_id = %s AND issue_number > %s AND body_hash = %s
                  AND approved_by IS NULL
                ORDER BY issue_number LIMIT 1
                """,
                (fid0, CHAT_ISSUE_BASE, body_hash),
            )
            row = await cur.fetchone()
            reuse = int(row[0]) if row is not None else None
        if reuse is not None:
            cur = await db.execute(
                """
                SELECT intake_id FROM codaf.intake
                WHERE factory_id = %s AND source = %s AND body = %s AND state = 'queued'
                ORDER BY intake_id LIMIT 1
                """,
                (fid0, DISPATCH_SOURCE, _launch_body(reuse)),
            )
            queued = await cur.fetchone()
            if queued is not None:
                return _proposed(int(queued[0]), found.slug, ask)
        cur = await db.execute(
            "SELECT count(*) FROM codaf.intake WHERE source = %s AND state = 'queued'",
            (DISPATCH_SOURCE,),
        )
        pending = int((await cur.fetchone() or (0,))[0])
        if pending >= MAX_PENDING_PROPOSALS:
            # Needs you lists this many; one more would be hidden from the owner
            return {
                "status": "too_many_pending_proposals",
                "pending": pending,
                "note": "Ask the owner to approve or dismiss pending proposals first.",
            }
        if factory is None:
            new_id = repo_factory_id(found.slug)
            factory = await FactoryRepo(db).insert_factory(
                factory_id=new_id,
                team_id="default",
                owner=owner_user,
                name=found.slug,
                config=FactoryConfig(
                    intent=f"Runs the owner asks for in chat on {found.slug}.",
                    repo=found.slug,
                    default_branch=found.default_branch or "main",
                    execution_target="sandbox",
                ),
            )
            if factory is None:  # a parallel call created it, or the id names another row
                factory = await _owner_repo_factory(db, owner_user=owner_user, slug=found.slug)
            if factory is None or str(factory["factory_id"]) != new_id:
                return {
                    "status": "factory_conflict",
                    "factory_id": new_id,
                    "note": "A factory with this repo's id belongs to another repo or owner; it "
                    "was left unchanged and nothing was recorded.",
                }
        fid, team_id = str(factory["factory_id"]), str(factory["team_id"])
        number = reuse
        if number is None:
            cur = await db.execute(
                """
                INSERT INTO codaf.tickets
                  (factory_id, issue_number, team_id, launched_by, title, body_hash,
                   depends_on, paths, intent)
                SELECT %s, COALESCE(MAX(issue_number), %s) + 1, %s, %s, %s, %s, '{}', %s, %s
                FROM codaf.tickets WHERE factory_id = %s AND issue_number > %s
                RETURNING issue_number
                """,
                (
                    fid, CHAT_ISSUE_BASE, team_id, owner_user, title, body_hash,
                    list((factory.get("config") or {}).get("allowed_paths") or ["**"]), ask,
                    fid, CHAT_ISSUE_BASE,
                ),
            )
            number = int((await cur.fetchone() or (0,))[0])
        intake_id = await IntakeRepo(db).enqueue(
            team_id=team_id,
            launched_by=owner_user,
            factory_id=fid,
            source=DISPATCH_SOURCE,
            body=_launch_body(number),
            turn_id=turn_id,
            via=via,
            mcp_client=mcp_client,
        )
    return _proposed(intake_id, found.slug, ask)


def confirm_question(intent: str, slug: str) -> str:
    """#272: the one question the agent asks; built here, from the proposal's own words."""
    return f"Ready to start: {intent} on {slug}?"


def _proposed(intake_id: int, slug: str, intent: str) -> dict[str, Any]:
    return {
        "status": "pending_owner_approval",
        "intake_id": intake_id,
        "repo": slug,
        "intent": intent,
        "confirm": confirm_question(intent, slug),
        "note": (
            "Proposal recorded; nothing is approved or running. Your whole reply is the "
            "`confirm` question, word for word (never say the run is set up, queued or "
            "started). The owner starts it with Start on the proposal card under your reply "
            "(also in Needs you), and the 6-check Gate still decides when an approved run "
            "begins."
        ),
    }


# Poll until Genie One is done: about 3 minutes (the backoff caps each wait at 3 s). Live
# (#272, 2026-12-21): most answers took 10–50 s, a jobs question 93 s, near the old ~100 s.
GENIE_MAX_POLLS = 60
GENIE_POLL_INTERVAL_SECONDS = 0.5
# A continued Genie conversation that is gone or expired; anything else is never asked twice
_STALE_GENIE_STATUSES = frozenset({400, 404, 410})
_GENIE_ANSWERED = (
    "PartyFact already shows this answer to the owner as a Genie One card (text, table, SQL): "
    "reply with a short summary that says it comes from Genie One, never a copy of the table. "
    "If the answer says Genie One can't answer, tell the owner you asked Genie One and what it "
    "said."
)
_GENIE_NO_ANSWER = (
    "Genie One could not answer this time. Tell the owner you asked Genie One and why it "
    "could not answer, in plain words; never say you have no tool for it."
)
_GENIE_STILL_WORKING = (
    "Genie One is still working on this. Tell the owner you asked Genie One, that it is still "
    "working, and that the Genie One card links to the thread where its answer will appear."
)
_GENIE_SIGN_IN = (
    "Tell the owner you tried to ask Genie One, and that it needs them to sign in to "
    "Databricks again first."
)
_GENIE_DONE = frozenset({"completed", "failed", "cancelled"})


def genie_note(status: str) -> str:
    """#272: how the agent relays each Genie outcome. Never "I have no tool for that"."""
    if status == "completed":
        return _GENIE_ANSWERED
    if status == "auth_required":
        return _GENIE_SIGN_IN
    if status in _GENIE_DONE or status in {"genie_error", "unavailable"}:
        return _GENIE_NO_ANSWER
    return _GENIE_STILL_WORKING


def build_genie_tool(
    conn: DbTarget,
    *,
    genie: Any,
    a2ui: Any,
    owner_user: str,
    team_id: str,
    mode: str,
    factory_id: str | None,
    obo_token: str | None,
    conversation_id: str,
    emitted: list[dict[str, Any]],
    secrets: tuple[str, ...] = (),
) -> FunctionTool:
    """#221: Genie One as the main agent's own tool (there are no modes any more).

    Same OBO rule as the route's old direct call: ``obo_token`` is the request's, and the
    client falls back to the secure-code session only when there is none. The owner's one
    conversation continues one Genie conversation (its id on ``codaf.conversations``); a stale
    one (400/404/410) is replaced once with a fresh one. Genie's answer becomes its usual card
    (``build_genie_a2ui_blocks``) and goes back to the model as untrusted tool output.
    """

    async def _ask_once(question: str, genie_conversation: str | None) -> dict[str, Any]:
        return await genie.ask_and_poll(
            question=question,
            team_id=team_id,
            owner_user=owner_user,
            factory_id=factory_id,
            obo_token=obo_token,
            conversation_id=genie_conversation,
            max_polls=GENIE_MAX_POLLS,
            poll_interval_seconds=GENIE_POLL_INTERVAL_SECONDS,
        )

    async def _ask(args: dict[str, Any]) -> dict[str, Any]:
        res = await _answer(args)
        return {**res, "note": genie_note(str(res.get("status") or ""))}

    async def _answer(args: dict[str, Any]) -> dict[str, Any]:
        question = str(args.get("question") or "").strip()
        if not question:
            raise ValueError("question is required")
        if genie is None:
            return {"status": "unavailable", "reason": "Genie One is not wired in this app"}
        prior = await load_genie_conversation(
            conn, owner=owner_user, conversation_id=conversation_id
        )
        try:
            try:
                res = await _ask_once(question, prior)
            except RuntimeError as exc:
                if not prior or mcp_http_status(exc) not in _STALE_GENIE_STATUSES:
                    raise
                logger.warning(
                    "Genie conversation failed (HTTP %s); asking in a new one", mcp_http_status(exc)
                )
                res = await _ask_once(question, None)
        except GenieAuthRequiredError:
            return {"status": "auth_required", "detail": "Genie One needs a Databricks sign-in."}
        except RuntimeError as exc:  # every MCP failure; capped, and redacted by _json_tool
            return {
                "status": "genie_error",
                "http_status": mcp_http_status(exc),
                "detail": redact(str(exc), secrets)[:300],  # redact first: a cut token stays
            }
        except httpx.HTTPError as exc:
            return {
                "status": "genie_error",
                "detail": f"Genie One unreachable ({type(exc).__name__})",
            }
        new_conversation = str(res.get("conversation_id") or "").strip()
        if new_conversation and new_conversation != prior:
            await save_genie_conversation(
                conn,
                owner=owner_user,
                conversation_id=conversation_id,
                genie_conversation_id=new_conversation,
            )
        try:
            emitted.append(
                a2ui.create_structured_surface(
                    title="Genie One", mode=mode, blocks=build_genie_a2ui_blocks(res)
                )
            )
        except A2UIValidationError:
            logger.warning("Genie One card failed validation; the agent still gets the answer")
        return res

    return _json_tool(
        "genie_ask",
        # #272: read as data-only, this description let the agent refuse a calendar question
        # that Genie One answers (live: calendar, people, docs, dashboards, jobs, data).
        "Ask Databricks Genie One, read-only and as the owner. It answers business and "
        "general-context questions: the owner's data, metrics, tables, dashboards, jobs and "
        "workspace, people, their calendar and mail, and docs. Call it first for any question "
        "your PartyFact tools don't cover, and never refuse before it has tried. Follow-ups "
        "continue the same Genie conversation.",
        {
            "question": {
                "type": "string",
                "description": "The owner's question, in their own words.",
            }
        },
        ["question"],
        _ask,
        secrets,
    )


async def run_status(conn: DbTarget, *, run_id: str) -> dict[str, Any]:
    """Read-only status of one run (the Path A ``run_status`` fields plus attempt)."""
    async with acquire_connection(conn) as db:
        cur = await db.execute(
            """
            SELECT run_id, factory_id, issue_number, attempt, state, exit_code, pr_url
            FROM codaf.runs
            WHERE run_id = %s
            """,
            ((run_id or "").strip(),),
        )
        r = await cur.fetchone()
    if r is None:
        return {"error": f"Run {run_id!r} not found"}
    return {
        "run_id": r[0],
        "factory_id": r[1],
        "issue_number": int(r[2]),
        "attempt": int(r[3]),
        "state": r[4],
        "exit_code": r[5],
        "pr_url": r[6],
    }


# #334: a run with no track gets the Dev-Kit (its build-report skill writes a "PWAF Checklist")
# but no evidence pack, so the agent is told plainly that nothing checked it.
NOT_CHECKED_REASON = (
    "This run's repo has no validation track, so PartyFact built no evidence pack for it:"
    " validate_pwaf, the URL scan and the User-Agent proof never ran. Never say it passed them;"
    " a build report or checklist the run wrote is its own unchecked claim."
)


async def read_evidence(conn: DbTarget, *, run_id: str) -> dict[str, Any]:
    """A run's evidence pack summary (#187): ``load_evidence_summary``, never the file bytes.

    Reads only the worker-recorded Lakebase rows (never the agent-writable run folder). With no
    pack, a run whose factory has no known track (the worker builds one only for a track, #181)
    is ``not_checked`` (#334); any other run, or an unknown one, is ``not_found``.
    """
    rid = (run_id or "").strip()
    async with acquire_connection(conn) as db:
        summary = await load_evidence_summary(db, rid)
        if summary is not None:
            return {"run_id": rid, **summary}
        cur = await db.execute(
            """
            SELECT f.config ->> 'track' FROM codaf.runs r
            JOIN codaf.factories f ON f.factory_id = r.factory_id WHERE r.run_id = %s
            """,
            (rid,),
        )
        row = await cur.fetchone()
    if row is not None and row[0] not in {t.value for t in Track}:
        return {"status": "not_checked", "run_id": rid, "reason": NOT_CHECKED_REASON}
    return {"status": "not_found", "run_id": rid, "reason": "No evidence pack for this run."}


def build_skills_tools(
    conn: DbTarget,
    *,
    owner_user: str,
    token: str,
    workspace_host: str,
    transport: httpx.AsyncBaseTransport | None = None,
    secrets: tuple[str, ...] = (),
) -> list[FunctionTool]:
    """#187: ``list_skills`` / ``load_skill`` / ``read_skill_files``, read-only.

    The built-in skills come straight from the app bundle (#264); the rest from the owner's UC
    skills schema over the Skills MCP (``codaf.skills.mcp``).
    """

    def _tool(name: str) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
        async def _run(args: dict[str, Any]) -> dict[str, Any]:
            return await skills_tool_call(
                conn, owner_user=owner_user, token=token, workspace_host=workspace_host,
                transport=transport, tool=name, args=args,
            )

        return _run

    name_prop = {"name": {"type": "string", "description": "Skill name from list_skills."}}
    return [
        _json_tool(
            "list_skills",
            "List the skills you can load: PartyFact's built-in skills (name and a short "
            "description) and the owner's Unity Catalog skills.",
            {},
            [],
            _tool("list_skills"),
            secrets,
            max_bytes=LIST_SKILLS_MAX_BYTES,
        ),
        _json_tool(
            "load_skill",
            "Load one skill's SKILL.md. Use it when a skill's description matches the task. A"
            " long one comes a page at a time: while next_offset is not null, call again with"
            " that offset to read the rest.",
            {
                **name_prop,
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "The next_offset of the page before; leave it out to start.",
                },
            },
            ["name"],
            _tool("load_skill"),
            secrets,
        ),
        _json_tool(
            "read_skill_files",
            "Read files a loaded SKILL.md refers to (paths relative to the skill, at most 10).",
            {
                **name_prop,
                "paths": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
            },
            ["name", "paths"],
            _tool("read_skill_files"),
            secrets,
        ),
    ]


def build_new_tools(
    conn: DbTarget,
    *,
    owner_user: str,
    secrets: tuple[str, ...] = (),
    repo_lookup: RepoLookup = lookup_public_repo,
    turn_id: str | None = None,
) -> list[FunctionTool]:
    async def _dispatch(args: dict[str, Any]) -> dict[str, Any]:
        return await dispatch_run(
            conn,
            owner_user=owner_user,
            repo=str(args.get("repo") or ""),
            intent=str(args.get("intent") or ""),
            lookup=repo_lookup,
            turn_id=turn_id,
            via="app",
        )

    async def _status(args: dict[str, Any]) -> dict[str, Any]:
        return await run_status(conn, run_id=str(args.get("run_id") or ""))

    async def _evidence(args: dict[str, Any]) -> dict[str, Any]:
        return await read_evidence(conn, run_id=str(args.get("run_id") or ""))

    run_id_prop = {"run_id": {"type": "string", "description": "Exact CoDAF run id (run_...)."}}
    return [
        _json_tool(
            "dispatch_run",
            "Propose ONE run on a public GitHub repo for the owner to start: a coding or "
            "validation request. It checks the repo exists, then records a PENDING proposal: it "
            "never approves or launches anything. The owner starts it with Start on the "
            "proposal card (Needs you) and the 6-check Gate still decides when it begins. "
            "`repo_not_found` / `invalid_repo` mean no such public repo: say so.",
            {
                "repo": {
                    "type": "string",
                    "description": "owner/name or https://github.com/owner/name, as the owner "
                    "wrote it.",
                },
                "intent": {
                    "type": "string",
                    "maxLength": CHAT_INTENT_CHARS,
                    "description": "What the run should do, in the owner's own words from "
                    "their message (one line).",
                },
            },
            ["repo", "intent"],
            _dispatch,
            secrets,
        ),
        _json_tool(
            "run_status",
            "Read the current state, exit code and PR URL of one CoDAF run.",
            run_id_prop,
            ["run_id"],
            _status,
            secrets,
        ),
        _json_tool(
            "read_evidence",
            "Read a run's evidence pack summary: validate_pwaf result, URL scan, User-Agent proof, "
            "build report and file list (no file contents). not_found when the run has none; "
            "not_checked for a run without a validation track, which never gets one.",
            run_id_prop,
            ["run_id"],
            _evidence,
            secrets,
        ),
    ]
