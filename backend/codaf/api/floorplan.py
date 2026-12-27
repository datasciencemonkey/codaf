"""Auto-registered read-only routes that fill the Floorplan view models (#198).

* ``GET /api/connections`` → ``ConnectionsView``
* ``GET /api/agent`` → ``AgentView``
* ``GET /api/conversation`` → ``ConversationView`` (the owner's current conversation; ``?before=``)
* ``GET /api/conversation/earlier`` → ``EarlierConversationsView`` (read-only, #303)
* ``GET /api/conversation/earlier/{conversation_id}`` → ``ConversationView`` (its turns)

Thin compositions of the tables and services the legacy routes already read: the legacy routes
and their JSON are unchanged, because the old UI still reads them. Values that do not exist yet
are null, never invented. A device flow in progress carries only its opaque id, user code,
verification URL and expiry (#220), never the device code or a token. The Floor's own routes
(``/api/floor*``, ``/api/approvals*``) are in ``codaf.api.floor_views`` (developer mode only, #373).
Guarded like every route by ``TrustBoundaryMiddleware``; owner-scoped like their siblings
(conversations, skills and preferences filter on the owner, as their legacy routes do).
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from codaf.api.attention import latest_worker_heartbeat
from codaf.api.sandboxes import settings_view
from codaf.api.setup import injection_judge, sandbox_reachability
from codaf.api.skills import SKILLS_READ_ONLY
from codaf.api.views import (
    AgentReadiness,
    AgentView,
    BuiltinSkills,
    ConnectionsView,
    ConversationView,
    DatabricksBackground,
    DatabricksConnection,
    DeviceFlowView,
    EarlierConversationsView,
    EarlierConversationView,
    GitHubConnection,
    InjectionJudgeReadout,
    InstallReadout,
    OwnerView,
    PreferenceView,
    SandboxesReadout,
    SkillAdditionView,
    SkillFile,
    SkillsLocation,
    SkillText,
    SkillView,
    TurnView,
    WorkerView,
)
from codaf.auth.secure_code import SecureCodeError, sign_in_for
from codaf.bootstrap.verifier import inspect_installed_tools
from codaf.db.pool import request_db_connection
from codaf.github.public_repo import DEFAULT_GITHUB_HOST
from codaf.memory.conversation import (
    ConversationScope,
    TurnLinks,
    conversation_scope,
    current_conversation_id,
    earlier_conversation_scope,
    earlier_conversations,
    owner_conversation_id,
    turn_links,
)
from codaf.memory.preferences import PreferenceStore
from codaf.skills import store
from codaf.skills.builtin import builtin_names, builtin_skills
from codaf.skills.bundle import MAX_ARCHIVE_BYTES
from codaf.skills.service import skills_access
from codaf.skills.uc import UcSkillsError

router = APIRouter(tags=["floorplan"])

CONVERSATION_PAGE = 25
# Pending skill additions shown in full (each up to 1 MiB of text) on one Agent sheet load
PENDING_REVIEWS = 10
SIGN_IN_FIRST = "Sign in with a code first."
AGENT_NOT_SET_UP = "The agent isn't set up on this install."
SECURE_CODE_UNAVAILABLE = "Sign-in with a code isn't available on this app."
def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


def _github_host(request: Request) -> str:
    vault = getattr(request.app.state, "github_vault", None)
    return str(getattr(vault, "host", None) or DEFAULT_GITHUB_HOST)


# --- Connections -----------------------------------------------------------------------------


def _hostname(url: str) -> str:
    return url.removeprefix("https://").removeprefix("http://").split("/", 1)[0]


def _device_flow(flow: dict[str, Any] | None, step: str) -> DeviceFlowView | None:
    """A sign-in in progress (#220): only what the owner reads and the page resumes with."""
    if flow is None:
        return None
    return DeviceFlowView(
        flow_id=str(flow["flow_id"]),
        user_code=str(flow["user_code"]),
        verification_uri=str(flow["verification_uri"]),
        expires_at=datetime.fromtimestamp(float(flow["expires_at"]), UTC).isoformat(),
        step=step,
        error=None,
    )


async def _background(service: Any) -> DatabricksBackground:
    if service is None:
        return DatabricksBackground(
            state="unavailable", expires_at=None, unavailable_reason=SECURE_CODE_UNAVAILABLE
        )
    try:
        status = await service.status()
    except SecureCodeError as exc:
        return DatabricksBackground(state="unavailable", expires_at=None,
                                    unavailable_reason=exc.message)
    if status["state"] == "signed_in":
        expires = datetime.fromtimestamp(float(status["renews_until"]), UTC).isoformat()
        return DatabricksBackground(state="on", expires_at=expires, unavailable_reason=None)
    state = "expired" if status["state"] == "sign_in_again" else "off"
    return DatabricksBackground(state=state, expires_at=None, unavailable_reason=None)


@router.get("/api/connections", response_model=ConnectionsView)
async def connections(request: Request) -> ConnectionsView:
    settings = request.app.state.settings
    bound = await request.app.state.install_owner.owner()
    service = sign_in_for(request.app.state.broker)
    # #373: without the sign-in service, the host the runtime was booted with
    known_host = getattr(request.app.state, "workspace_host", None) or settings.app_host
    workspace_host = _hostname(service.workspace_host if service else known_host)
    background = await _background(service)
    vault = getattr(request.app.state, "github_vault", None)
    gh = vault.status() if vault is not None else {}
    github_flow: DeviceFlowView | None = None
    if gh.get("authenticated"):
        github_state = "connected"
    elif gh.get("configured"):
        # GitHub's flows only wait for the owner to approve: the page polls them
        github_flow = _device_flow(vault.pending_flow(), "waiting")
        github_state = "pending" if github_flow else "disconnected"
    else:
        github_state = "not_set_up"
    missing = sorted(
        name for name, tool in inspect_installed_tools().items()
        if tool.get("required") and not tool.get("installed")
    )
    github_host = _hostname(_github_host(request))
    return ConnectionsView(
        owner=OwnerView(
            user_name=bound.user_name if bound is not None else _owner(request), display_name=None
        ),
        workspace_host=workspace_host,
        # GitHub, the workspace, and the host the A2UI openUrl validator allows (app_host)
        allowed_link_hosts=list(dict.fromkeys([github_host, workspace_host, settings.app_host])),
        dev_mode=bool(settings.dev_mode),
        # A sign-in again while signed in keeps the background state: runs keep going
        databricks=DatabricksConnection(
            background=background,
            flow=_device_flow(service.pending_flow() if service else None, "enter_confirmation"),
        ),
        github=GitHubConnection(state=github_state, login=gh.get("login"), flow=github_flow),
        missing_tools=missing,
        ready_for_runs=(
            background.state == "on" and github_state == "connected" and not missing
        ),
    )


# --- Agent -----------------------------------------------------------------------------------


_PREF_ORIGIN = {"llm_suggested": "suggested_in_chat", "human_prefer": "added_by_you"}
_PREF_STATUS = {"quarantined": "suggested", "active": "active"}


async def _published_skills(
    access: Any, settings: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], str | None]:
    """The UC schema's skills, and why they couldn't be read (None: read, or no catalog yet)."""
    if settings is None:
        return [], None
    try:
        return await access.client().list_skills(settings["catalog"], settings["schema"]), None
    except Exception as exc:  # the Agent sheet still loads, and says the list is unread (#233)
        if isinstance(exc, UcSkillsError) and exc.status == 404:
            return [], None  # the schema is not created yet: no skills
        where = f"{settings['catalog']}.{settings['schema']}"
        return [], f"Couldn't read the skills in {where}. Try again."


async def _default_catalog(access: Any) -> str | None:
    """The workspace default catalog, or None (none set, or it couldn't be read)."""
    try:
        return await access.client().default_catalog()
    except Exception:  # only a prefill: the field still works empty
        return None


async def _install(state: Any) -> InstallReadout | None:
    """#278: ``/api/setup/status``'s Sandboxes and injection-judge rows (#163), read the same way
    (the Sandboxes answer is cached; a first read waits for one list probe, at most 4 s)."""
    try:
        reach = await sandbox_reachability(state)
    except Exception:  # the sheet still loads; null says the row is unknown, never "unreachable"
        reach = None
    judge = injection_judge(state)
    if reach is None and judge is None:
        return None
    return InstallReadout(
        sandboxes=None if reach is None else SandboxesReadout(
            state=reach.state,
            checked_at=(
                None if reach.checked_at is None
                else datetime.fromtimestamp(reach.checked_at, UTC).isoformat()
            ),
            error=reach.error,
        ),
        injection_judge=None if judge is None else InjectionJudgeReadout(**judge),
    )


@router.get("/api/agent", response_model=AgentView)
async def agent(request: Request) -> AgentView:
    owner = _owner(request)
    # #373: the validation app has no worker, no Sandboxes and no route that adds a skill
    developer_mode = request.app.state.settings.developer_mode
    # Started first: a cold Sandboxes cache waits for one probe (at most 4 s), which then overlaps
    # the reads below instead of adding to them. ``_install`` never raises.
    install = asyncio.ensure_future(_install(request.app.state))
    access = skills_access(request.app.state)
    signed_in = await access.signed_in()
    async with request_db_connection(request) as conn:
        assert conn is not None
        settings = await store.get_settings(conn, owner)
        pack_on = await store.builtin_skills_enabled(conn, owner)
        additions = await store.list_additions(conn, owner)
        pending, pending_total = await store.pending_additions(conn, owner, PENDING_REVIEWS)
        reviews = [
            row
            for addition_id in pending
            if (row := await store.get_addition(conn, owner, addition_id)) is not None
        ]
        prefs = await PreferenceStore(conn).list_preferences(owner=owner)
        cur = await conn.execute("SELECT factory_id, config ->> 'repo' FROM codaf.factories")
        repos = {str(r[0]): r[1] for r in await cur.fetchall()}
        heartbeat = await latest_worker_heartbeat(conn) if developer_mode else None
        sandboxes = await settings_view(request, conn, owner) if developer_mode else None  # #290
    published, list_failed = (
        await _published_skills(access, settings) if signed_in else ([], None)
    )
    default_catalog = (
        await _default_catalog(access) if signed_in and settings is None else None
    )

    # #264: the chat agent reads every built-in skill from the app bundle (runs get the
    # Databricks ones, and the Dev-Kit: their track's bundle, or all 18 with no track, #334),
    # so they are in use with no catalog and no publish, until the owner turns the pack off
    # (#280): then all are off. Their names are reserved, on or off: a UC skill under one
    # (folder or SKILL.md name) is never what chat loads, so it is not listed.
    builtin = builtin_skills()
    reserved = builtin_names()
    added_names = {a["published_name"] for a in additions if a["published_name"]}
    skills = [
        SkillView(skill_id=s.skill_id, name=s.name, description=s.description, source=s.source,
                  status="in_use" if pack_on else "off", status_reason=None, can_remove=False)
        for s in builtin
    ]
    for row in sorted(published, key=lambda r: str(r.get("name") or "")):
        full = str(row.get("name") or "").removeprefix("skills/")
        if not full or full.rsplit(".", 1)[-1] in reserved or full in added_names:
            continue
        skills.append(
            SkillView(
                skill_id=full,
                name=str(row.get("bundle_name") or full.rsplit(".", 1)[-1]),
                description=str(row.get("description") or ""),
                source="unity_catalog",
                status="in_use" if row.get("finalize_time") else "off",
                status_reason=None,
                can_remove=False,
            )
        )
    for a in additions:
        if a["status"] not in {"published", "publishing", "failed"}:
            continue
        skills.append(
            SkillView(
                skill_id=a["addition_id"],
                name=a["skill_name"],
                description=a["description"],
                source="added",
                status={"published": "in_use", "failed": "failed"}.get(a["status"], "off"),
                status_reason=a["failure_reason"] if a["status"] == "failed" else None,
                can_remove=developer_mode and a["status"] == "published",
            )
        )
    worker = getattr(request.app.state, "worker", None)
    main_agent = getattr(request.app.state, "main_agent", None)
    ready = main_agent is not None
    return AgentView(
        agent=AgentReadiness(
            ready=ready,
            not_ready_reason=None if ready else AGENT_NOT_SET_UP,
            # Only a public `model` attribute counts; none of today's agents expose one
            model=model if isinstance(model := getattr(main_agent, "model", None), str) else None,
        ),
        skills=skills,
        # On by default (#264), one owner switch for the pack (#280): nothing blocks it and no
        # turn-on can fail. Sharing them to UC (POST /api/skills/publish-vendored) is optional
        # and changes nothing
        builtin=BuiltinSkills(
            state="on" if pack_on else "off",
            count=len(builtin),
            # The old turn-on (the UC share the sheet's button calls) turns nothing on; while the
            # pack is off, state says so and PUT /api/agent/builtin-skills turns it back on
            can_turn_on=False,
            can_turn_off=pack_on,
            blocked_reason=None,
            destination=f"{settings['catalog']}.{settings['schema']}" if settings else None,
            failed_reason=None,
        ),
        skills_location=SkillsLocation(
            catalog=settings["catalog"] if settings else None,
            schema=settings["schema"] if settings else None,
            can_write=developer_mode and signed_in,
            blocked_reason=(
                SKILLS_READ_ONLY if not developer_mode else None if signed_in else SIGN_IN_FIRST
            ),
            default_catalog=default_catalog,
            list_failed_reason=list_failed,
        ),
        pending_skills=[
            SkillAdditionView(
                addition_id=r["addition_id"],
                name=r["skill_name"],
                description=r["description"],
                source_kind=r["source_kind"],
                source_ref=r["source_ref"],
                files=[
                    SkillFile(path=f["path"], size=int(f["size"]), sha256=f.get("sha256"))
                    for f in r["files"]
                ],
                skill_md=r.get("skill_md") or "",
                text_files=[SkillText(path=t["path"], text=t["text"]) for t in r["text_files"]],
                bundle_sha256=r["bundle_sha256"],
                status="pending",
                status_reason=None,
            )
            for r in reviews
        ],
        worker=WorkerView(
            paused=bool(getattr(worker, "paused", False)),
            online=heartbeat.online if heartbeat else None,
            last_seen_at=_iso(heartbeat.last_seen) if heartbeat else None,
        ),
        preferences=[
            PreferenceView(
                preference_id=str(p["pref_id"]),
                text=str(p["value_text"]),
                origin=_PREF_ORIGIN.get(str(p["source_type"]), "learned"),
                origin_text=p["raw_signal"],
                scope_repo=repos.get(str(p["factory_id"])) if p["scope"] == "factory" else None,
                status=_PREF_STATUS.get(str(p["status"]), "replaced"),
                pref_key=str(p["pref_key"]),
                scope="one_repo" if p["scope"] == "factory" else "all_repos",
            )
            for p in prefs
        ],
        pending_total=pending_total,
        max_upload_bytes=MAX_ARCHIVE_BYTES,
        install=await install,
        sandboxes=sandboxes,
    )


# --- Conversation ----------------------------------------------------------------------------


# An older-turns cursor is URL-safe: `<first envelope time, epoch microseconds>~<surface id>`
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TURN_CURSOR = re.compile(r"^([0-9]{1,17})~([A-Za-z0-9_-]{1,128})$")


def _turn_cursor(first_at: datetime, surface_id: str) -> str:
    return f"{(first_at - _EPOCH) // timedelta(microseconds=1)}~{surface_id}"


def _parse_turn_cursor(before: str) -> tuple[datetime, str]:
    match = _TURN_CURSOR.fullmatch(before)
    if match is None:
        raise HTTPException(status_code=422, detail="Invalid before cursor")
    return _EPOCH + timedelta(microseconds=int(match.group(1))), match.group(2)


@router.get("/api/conversation", response_model=ConversationView)
async def conversation(
    request: Request, before: str | None = Query(default=None, max_length=200)
) -> ConversationView:
    """The owner's current conversation (#206; #303: the one New conversation last started).

    Before the first New conversation it is the #206 timeline: threads from before #206 are
    concatenated, not migrated, so every chat surface the owner has reads in time order, the old
    threads are the older pages (``?before=``) and no stored row changes. ``conversation_id`` is
    then the owner's one conversation once it exists, else the latest thread from before #206.
    """
    cursor = _parse_turn_cursor(before) if before is not None else None
    return await current_conversation_view(request, cursor=cursor)


async def current_conversation_view(
    request: Request, *, cursor: tuple[datetime, str] | None = None
) -> ConversationView:
    """``GET /api/conversation``'s view (also New conversation's reply, ``api/conversation.py``)."""
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        current = await current_conversation_id(conn, owner=owner)
        scope = conversation_scope(owner, current, current=True)
        conversation_id = scope.conversation_id
        if scope.before_first_fresh_start:
            cur = await conn.execute(
                """
                SELECT conversation_id FROM codaf.conversations
                WHERE launched_by = %s
                ORDER BY conversation_id = %s DESC, updated_at DESC, conversation_id DESC LIMIT 1
                """,
                (owner, owner_conversation_id(owner)),
            )
            row = await cur.fetchone()
            if row is None:
                return ConversationView(
                    conversation_id=None, turns=[], older_cursor=None, in_flight_turn_id=None
                )
            conversation_id = str(row[0])
        return await _conversation_page(
            request, conn, owner=owner, scope=scope, conversation_id=conversation_id,
            cursor=cursor,
        )


@router.get("/api/conversation/earlier", response_model=EarlierConversationsView)
async def earlier_conversation_list(request: Request) -> EarlierConversationsView:
    """The owner's earlier conversations (#303), newest first: read-only, never resumed."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        found, total = await earlier_conversations(conn, owner=_owner(request))
    return EarlierConversationsView(
        conversations=[
            EarlierConversationView(
                conversation_id=c.conversation_id,
                title=c.title,
                started_at=c.started_at.isoformat(),
                ended_at=c.ended_at.isoformat(),
                turn_count=c.turn_count,
            )
            for c in found
        ],
        total=total,
    )


@router.get("/api/conversation/earlier/{conversation_id}", response_model=ConversationView)
async def earlier_conversation(
    request: Request,
    conversation_id: str,
    before: str | None = Query(default=None, max_length=200),
) -> ConversationView:
    """One earlier conversation's turns (#303), like ``GET /api/conversation`` (``?before=``).
    Its run links, approvals and receipts resolve as they did: they are keyed by turn."""
    cursor = _parse_turn_cursor(before) if before is not None else None
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        scope = (
            await earlier_conversation_scope(conn, owner=owner, conversation_id=conversation_id)
            if len(conversation_id) <= 128
            else None
        )
        if scope is None:
            raise HTTPException(status_code=404, detail="No earlier conversation with that id")
        return await _conversation_page(
            request, conn, owner=owner, scope=scope, conversation_id=conversation_id,
            cursor=cursor,
        )


async def _conversation_page(
    request: Request,
    conn: Any,
    *,
    owner: str,
    scope: ConversationScope,
    conversation_id: str,
    cursor: tuple[datetime, str] | None,
) -> ConversationView:
    """One page of a conversation: each A2UI surface is the owner's prompt and the agent's
    newest envelope for it."""
    where, params = scope.where()
    # #220: page the turns on (first time, newest seq) alone, an index-only scan of the
    # surfaces' turn index (184; 187 per conversation), then read just the page's newest envelopes
    cur = await conn.execute(
        f"""
        WITH turns AS (
            SELECT a.surface_id, MIN(a.created_at) AS first_at, MAX(a.envelope_seq) AS last_seq
            FROM codaf.a2ui_surfaces a
            WHERE a.launched_by = %s AND a.conversation_id IS NOT NULL AND {where}
            GROUP BY a.surface_id
        ), page AS (
            SELECT * FROM turns t
            WHERE %s::timestamptz IS NULL
               OR (t.first_at, t.surface_id) < (%s::timestamptz, %s)
            ORDER BY t.first_at DESC, t.surface_id DESC
            LIMIT %s
        )
        SELECT p.surface_id, e.prompt, e.envelope_json, p.first_at, e.turn_error
        FROM page p
        JOIN codaf.a2ui_surfaces e
          ON e.surface_id = p.surface_id AND e.envelope_seq = p.last_seq
        ORDER BY p.first_at DESC, p.surface_id DESC
        """,  # noqa: S608 (where is a constant fragment; values are parameters)
        (
            owner,
            *params,
            cursor[0] if cursor else None,
            cursor[0] if cursor else None,
            cursor[1] if cursor else "",
            CONVERSATION_PAGE + 1,
        ),
    )
    rows = await cur.fetchall()
    page = list(reversed(rows[:CONVERSATION_PAGE]))
    links = await turn_links(conn, owner=owner, turn_ids=[str(r[0]) for r in page])
    engine = getattr(request.app.state, "a2ui_engine", None)
    turns: list[TurnView] = []
    in_flight: str | None = None
    for surface_id, prompt, envelope, first_at, turn_error in page:
        live = engine.get_surface(str(surface_id)) if engine is not None else None
        streaming = live is not None and not live.completed
        if streaming:
            in_flight = str(surface_id)
        # #220: what the turn proposed and started; a failed turn says why, not with a card
        link = links.get(str(surface_id), TurnLinks())
        failed = turn_error is not None and not streaming
        created = first_at.isoformat()
        turns.append(TurnView(turn_id=f"{surface_id}:owner", role="owner", text=prompt or "",
                              surface=None, status="done", activity=None, started_at=None,
                              error=None, approval_ids=[], run_ids=[], created_at=created))
        turns.append(
            TurnView(
                turn_id=str(surface_id),
                role="agent",
                created_at=created,
                text=None,
                surface=(
                    None
                    if failed
                    else envelope if isinstance(envelope, dict) else json.loads(envelope)
                ),
                status="streaming" if streaming else "error" if failed else "done",
                activity=live.activity if streaming and live is not None else None,
                started_at=created,
                error=turn_error if failed else None,
                approval_ids=list(link.approval_ids),
                run_ids=list(link.run_ids),
            )
        )
    oldest = page[0] if page else None
    return ConversationView(
        conversation_id=conversation_id,
        turns=turns,
        older_cursor=(
            _turn_cursor(oldest[3], str(oldest[0]))
            if oldest is not None and len(rows) > CONVERSATION_PAGE
            else None
        ),
        in_flight_turn_id=in_flight,
    )
