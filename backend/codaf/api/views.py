"""Floorplan view models: the contract between the frontend and backend factories (#198).

The fields follow the Floorplan spec's §7.2 ("The view models: exact fields the FE needs",
``docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md``, committed by #201): names
and meanings are binding, paths are the backend's choice. Fields beyond the spec exist only to
bind an owner decision to what was shown (hashes, paths), or because the issue asked for them.
``scripts/export_openapi.py`` writes them to ``shared/openapi.json`` (through the read-only
routes in ``api/floorplan.py``) and the live frames below to ``shared/events.schema.json``; a
drift test keeps both committed files equal to this module.

Rules for every view:

* Every field is required and always present. A value the backend does not have yet is
  ``null`` (or an empty list), never invented: there is no Sandbox URL, Omni session or trace
  link until that work lands.
* Timestamps are ISO 8601 strings with a UTC offset.
* "Untrusted" marks text an agent or a repository can write. Render it as text nodes only.
* Unknown fields are rejected (``extra="forbid"``), so a view never leaks a column by accident.

This module holds models only. It is owned by the contract lane (AGENTS.md, "Two factories, one
contract"); the routes that fill these views live in ``api/floorplan.py``, the launch replies are
filled in ``api/attention.py``, and the validation views in ``api/validations.py``.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class View(BaseModel):
    model_config = ConfigDict(extra="forbid")


RunState = Literal[
    "queued",
    "dispatched",
    "running",
    "publishing",
    "awaiting_input",
    "needs_human",
    "paused_auth",
    "in_review",
    "done",
    "failed",
    "cancelled",
    "closed_unmerged",
]
Stage = Literal["queued", "sandbox", "working", "publishing", "shipped"]
AgentName = Literal["claude", "codex"]
Track = Literal["connected_isv", "mcpm", "built_on", "delta_sharing"]


# --- Runs ------------------------------------------------------------------------------------


class RepoSummary(View):
    """One repo's chip and lane header. Counts cover every run, whatever the filter."""

    repo: str = Field(description="owner/name")
    repo_url: str | None = Field(description="https link to the repo; null if not owner/name")
    needs_you: int
    working: int
    shipped: int
    last_event_at: str | None


class SandboxLink(View):
    """``ended``: the attempt is over (failed, lost, timed out, cancelled) but not yet deleted."""

    name: str
    state: Literal["starting", "running", "ended", "deleted"]
    url: str | None = Field(description="null until the Sandbox UI link format is known")
    deleted_at: str | None
    reusable: bool | None = Field(
        description=(
            "true: the owner's reusable Sandbox (#290). It is kept after the run, so the link"
            " stays live (state ended, deleted_at null) until the owner deletes it"
        )
    )


class OmniSessionLink(View):
    state: Literal["starting", "live", "ended"]
    url: str | None
    ended_at: str | None


class PullRequestLink(View):
    url: str
    number: int
    state: Literal["open", "merged", "closed"] | None = Field(
        description=(
            "What GitHub last said (closed: without merging); null until the app has asked."
            " The worker asks every few minutes while GitHub is connected (#220)"
        )
    )


class NeedsYou(View):
    reason: Literal["approval", "stopped", "sign_in", "connect_github"] = Field(
        description=(
            "connect_github: a queued run the worker holds until GitHub is connected (#258), on"
            " an install whose GitHub is not set up too (ConnectionsView.github.state"
            " not_set_up). The token is in memory only, so every app restart disconnects it"
        )
    )
    approval_ids: list[str] = Field(description="ApprovalView.approval_id values for this run")


class RunHold(View):
    """Why the worker has not started a queued run yet (#302), in plain words."""

    check: Literal[
        "connect_github",
        "paused",
        "human_approval",
        "dependencies",
        "file_overlap",
        "concurrency",
        "spend_cap",
        "auth_runway",
        "base_commit",
        "reusable_sandbox",
    ] = Field(
        description=(
            "connect_github: GitHub is not connected or not set up (#258); paused: the owner"
            " paused the worker; human_approval through auth_runway: the Gate check that failed"
            " (auth_runway is the sign-in, also when signed out); base_commit: the repo's default"
            " branch could not be read yet, retried every tick; reusable_sandbox: no longer"
            " sent (#315: a run joins the shared Sandbox or gets its own, never waiting)"
        )
    )
    caption: str = Field(description="What to show in place of the queue position")


class RunOutcome(View):
    summary: str | None = Field(description="Untrusted: the agent's own report summary")
    reason: str | None = Field(description="Why a stopped run stopped, as the worker saw it")


class HookDenial(View):
    """A pf-guard denial from the run's results (untrusted: read from the agent's hook log)."""

    tool: str | None
    layer: str | None
    reason: str | None
    command: str | None


class JudgeFlag(View):
    """A pf-judge flag. ``blocked``: the judge blocked the output; false: flagged, let through."""

    tool: str | None
    probability: float | None
    blocked: bool


class Guardrails(View):
    hook_denials_total: int
    judge_blocked_total: int
    judge_flagged_total: int = Field(description="Flags that did not block")
    hook_denials: list[HookDenial]
    judge_flags: list[JudgeFlag]


class PwafSummary(View):
    PASS: int
    FAIL: int
    WARN: int
    SKIP: int


class Pwaf(View):
    overall: Literal["PASS", "WARN", "FAIL"] | None
    summary: PwafSummary


class ScanHits(View):
    found: bool
    hits_total: int


class EvidenceFileLink(View):
    name: str
    kind: str
    size: int
    url: str


class EvidencePackView(View):
    """The app-built evidence pack (``EvidencePackData`` in ``runs/RunResults.tsx``)."""

    status: Literal["built", "failed"]
    reason: str | None
    title: str | None
    track: str | None
    programme: str | None
    pr_url: str | None
    pwaf: Pwaf
    user_agent: ScanHits
    url_scan: ScanHits
    build_report: Literal["found", "missing"]
    files: list[EvidenceFileLink]
    zip_url: str | None
    stored_in: str | None


class WorkerReplyView(View):
    """The worker's latest reply in the run's Omni session (#312; live frame ``worker_reply``)."""

    run_id: str
    text: str = Field(
        description=(
            "Untrusted: the start of the worker's reply, clipped to at most 240 characters. The"
            " whole reply is in Omni (omni_session.url)"
        )
    )
    at: str = Field(description="When the worker finished it")


# #346: the route an owner's message or run proposal came in on. Both carry the owner's identity
# (an MCP client sends the owner's bearer), so this is a route, not proof of who acted: mcp is the
# signal to show; app is not "verified owner" (a holder of the bearer can call the app's routes)
Via = Literal["app", "mcp"]
VIA = (
    "The route it came in on (#346). app: PartyFact's own routes (Message the worker, the chat"
    " agent). mcp: PartyFact's /mcp, from an MCP client calling as the owner (a coding agent,"
    " Agent Bricks). A route, not proof of who acted: show mcp, never treat app as verified."
    " Null: recorded before PartyFact kept this"
)
MCP_CLIENT = (
    "Untrusted: the name the MCP client gave itself, self-reported and unverified; one line of"
    " at most 64 characters, render as text. Null unless via is mcp and the client sent one"
)


class WorkerMessageView(View):
    """One message the owner sent the run's worker from PartyFact (#312; ``POST
    /api/runs/{run_id}/messages`` and live frame ``worker_message``).

    The app posts it to that run's own Omni session as the owner, as it posts the task. Every
    message is recorded on the run (who, when, its text), never with a token.
    """

    message_id: str
    run_id: str
    text: str = Field(description="What the owner sent, as sent; render as text")
    sent_at: str
    state: Literal["sent", "delivered", "failed"] = Field(
        description=(
            "sent: posted to the run's Omni session; it waits there while the worker is busy."
            " delivered: the worker took it (a turn started on it). failed: it never reached"
            " the session, reason says why"
        )
    )
    reason: str | None = Field(
        description="Why it failed, in plain words; app-written. Null unless failed"
    )
    via: Via | None = Field(description=VIA)
    mcp_client: str | None = Field(description=MCP_CLIENT)


class ChatView(View):
    """The run's worker chat (#312). After its first task the run's Omni session stays live,
    in the same folder and branch, until the owner closes the run, and each reply that changed
    files is pushed to the same PR. One Omni session = one worker = one folder.
    """

    state: Literal["none", "open", "closing", "closed"] = Field(
        description=(
            "none: no chat yet or ever (queued, still on its first task, or it ended without"
            " one, as a failed run does). open: the first task ended without failing; the"
            " owner can keep chatting. closing: the app is making the final push and stopping"
            " this run's worker. closed: it was open and has ended, closed_reason says why"
        )
    )
    opened_at: str | None
    closes_at: str | None = Field(
        description=(
            "The latest it can stay open: its Sandbox's 24 h per-start cap. Null unless open"
        )
    )
    closed_reason: str | None = Field(
        description=(
            "Why it closed, in plain words; app-written (the owner closed it, the Sandbox hit"
            " its 24 h cap or stopped, the worker died, the shared Sandbox was deleted, the"
            " sign-in ran out). Null unless closed"
        )
    )
    can_close: bool = Field(description="POST /api/runs/{run_id}/close accepts it now")
    close_blocked_reason: str | None = Field(description="Why not, in plain words")
    worker_busy: bool | None = Field(
        description=(
            "true: the worker is mid-reply, so a message waits for it and Close asks first (it"
            " stops that reply and pushes only what the last finished reply left). Null: not"
            " known"
        )
    )
    can_message: bool = Field(
        description=(
            "POST /api/runs/{run_id}/messages accepts it now: on a working run and on an open"
            " chat, while the worker is reachable"
        )
    )
    message_blocked_reason: str | None = Field(
        description=(
            "Why Message the worker is disabled, in plain words (starting, closed, Omni not"
            " reachable)"
        )
    )
    latest_message: WorkerMessageView | None = Field(
        description="The owner's newest message to this worker, with how far it got"
    )
    latest_reply: WorkerReplyView | None
    last_push_at: str | None = Field(
        description="When the app last pushed the chat's changes to the PR"
    )
    push_held_reason: str | None = Field(
        description=(
            "Why the newest changes are not on the PR, in plain words: the bundle check failed,"
            " the PR changed on GitHub (ask the worker to pull it in), GitHub is disconnected,"
            " or the PR was closed without merging. Null when the PR is current"
        )
    )
    follow_up_prs: list[PullRequestLink] = Field(
        description=(
            "PRs opened after pr merged while the chat was open, oldest first; later pushes go"
            " to the newest"
        )
    )


class UpdateMatter(View):
    """One thing in an update that deserves a look. Computed by the app from the bundle it
    checked and pushed, never taken from the worker's word."""

    kind: Literal["dependency", "migration", "ci", "deletion", "blocked_command"] = Field(
        description=(
            "dependency: a dependency manifest or lockfile changed; migration: a database"
            " migration was added or changed; ci: a CI file changed; deletion: files were"
            " deleted; blocked_command: a guardrail blocked a command in this update"
        )
    )
    text: str = Field(
        description=(
            "One plain-words line, app-written (\"Updates a dependency (httpx 0.27 -> 0.28)\")."
            " File and package names in it come from the repository: render as text"
        )
    )


class UpdateSummary(View):
    """A human summary of one update to the PR: its first publish, or a push from the open chat
    (#312). ``done`` and ``you`` come from the worker's ``summary.json``."""

    at: str = Field(description="When the update was pushed")
    done: str | None = Field(description="Untrusted: what the worker says it did")
    you: str | None = Field(
        description="Untrusted: what the worker says the owner must do; null: nothing"
    )
    matters: list[UpdateMatter] = Field(description="Empty: nothing risky")


class RunTerminalView(View):
    """Open terminal (#348): whether the owner can watch this run's worker pane now, composed as
    ``WS /ws/runs/{run_id}/terminal`` checks it when it opens."""

    can_open: bool
    blocked_reason: str | None = Field(
        description="Why it cannot open, in plain words with one next step; null when it can"
    )
    path: Literal["omni", "direct"] | None = Field(
        description="How it opens: omni (Omnigent's attach, with the secure-code sign-in);"
        " direct (the Sandbox path, #351, on the browser's sign-in) when that is missing, or"
        " when Omni turns out to be down at open; null when it cannot open"
    )
    can_take_control: bool = Field(
        description="Take control (#350) would be granted now: on the omni path always (a shared"
        " Sandbox only adds the notice); on the direct path only while the Sandbox holds just"
        " this run; never while another tab holds control"
    )
    shared_sandbox: bool = Field(
        description="Other runs are active in this run's Sandbox (the app's records); their"
        " workers can see and type into its session: show the notice"
    )
    sandbox_id: str | None = Field(
        description="The run's live Sandbox id (#359), what `databricks sandbox ssh` takes"
        " (RunView.sandbox.name is the pf-run-* display name); null when its newest attempt"
        " has no Sandbox or has ended"
    )
    control_blocked_reason: str | None = Field(
        description="Why Take control is not offered, in plain words with one next step; null"
        " when it is (#350)"
    )


class RunView(View):
    """One run (a bay on the Floor).

    Floor section, first match wins: **Needs you** when ``needs_you`` is not null; **Working**
    when ``state`` is queued, dispatched, running, publishing, awaiting_input or paused_auth;
    **Shipped** when ``state`` is in_review or done and ``pr`` is not null; else **Stopped**.
    An archived run (``archived_at`` set) is in no section: only the Archive page lists it.
    """

    run_id: str
    seq: int = Field(description="The bay number: stable, rising per install")
    repo: str = Field(description="owner/name")
    repo_url: str | None
    intent: str = Field(description="Untrusted: what the run should check")
    title: str | None = Field(description="Untrusted: the run's ticket title, when it has one")
    track: Track | None
    agent: AgentName
    state: RunState
    stage: Stage = Field(description="The furthest station reached")
    queue_position: int | None = Field(description="1 = next in line; null unless queued")
    attempt: int
    created_at: str
    started_at: str | None = Field(description="When its Sandbox was created")
    ended_at: str | None
    last_event_at: str | None
    event_count: int
    sandbox: SandboxLink | None
    omni_session: OmniSessionLink | None
    trace_url: str | None
    pr: PullRequestLink | None
    needs_you: NeedsYou | None
    held_reason: RunHold | None = Field(
        description=(
            "Why this queued run has not started (#302); null when it is simply next in line,"
            " or not queued. Its check agrees with needs_you when that is set"
        )
    )
    outcome: RunOutcome
    guardrails: Guardrails
    evidence: EvidencePackView | None
    can_cancel: bool
    can_retry: bool
    archived_at: str | None = Field(
        description=(
            "When the owner archived the run, together with its attempt chain (#266); null on"
            " the Floor"
        )
    )
    can_archive: bool | None = Field(
        description=(
            "POST /api/runs/{run_id}/archive accepts it now: not archived, and every run in"
            " chain_run_ids is finished (shipped, stopped, cancelled or failed)"
        )
    )
    chain_run_ids: list[str] | None = Field(
        description=(
            "The attempt chain: every run of this run's ticket (its retries and resumes), oldest"
            " attempt first, this one included. Archive, restore and delete move them together"
        )
    )
    parent_run_id: str | None = Field(
        description=(
            "The attempt this run retried or resumed, one of chain_run_ids (#278); null on a"
            " ticket's first attempt and on a relaunch of the same ticket"
        )
    )
    waiting_for_sandbox: str | None = Field(
        description=(
            "Always null since #315: a run joins the shared Sandbox when it is available and"
            " otherwise gets a Sandbox of its own; it never waits for one (#290 sent the name"
            " of a busy one here)"
        )
    )
    chat: ChatView | None = Field(
        description="The worker chat (#312); null until the backend reports it"
    )
    updates: list[UpdateSummary] | None = Field(
        description=(
            "One summary per update to the PR, newest first (#312); null until the backend"
            " reports them"
        )
    )
    terminal: RunTerminalView | None = Field(
        description="Open terminal (#348); null while the app's run terminal is off (no button)"
    )


class RunsView(View):
    """Every unfinished and recently stopped run, plus the newest page of Shipped, newest first.

    Stopped runs are capped at the newest 50. Shipped pages with ``?shipped_cursor=``. Archived
    runs are left out, repo counts too (``GET /api/floor/archive`` lists them).
    """

    runs: list[RunView]
    repos: list[RepoSummary]
    shipped_total: int
    shipped_cursor: str | None = Field(description="Pass as ?shipped_cursor= for the next page")
    archived_total: int | None = Field(description="Every archived run, in every repo (#266)")


class ArchivedRunsView(View):
    """The Archive page (#266): every archived run, newest first. Pages with ``?cursor=``."""

    runs: list[RunView]
    total: int
    cursor: str | None = Field(description="Pass as ?cursor= for the next page")


class DayDone(View):
    day: str = Field(description="YYYY-MM-DD, on the clock of the asked utc_offset_minutes")
    done: int


class _FloorCounts(View):
    in_work: int = Field(description="Runs in the Working section now")
    needs_you: int = Field(description="Runs in the Needs you section now")
    done_today: int = Field(description="The last day of done_per_day")
    done_per_day: list[DayDone] = Field(
        description=(
            "The last 7 days, oldest first, ending today. Done: the run shipped (a PR), counted"
            " on the day it shipped; archived runs still count"
        )
    )


class RepoFloorStats(_FloorCounts):
    repo: str = Field(description="owner/name")


class FloorStatsView(_FloorCounts):
    """The Floor's status chart (#312): today's numbers and a 7-day trend, with the same for
    each repo. The sections are the Floor's own (``RunView``'s docstring); archived runs are in
    none of them."""

    as_of: str
    utc_offset_minutes: int = Field(
        description=(
            "The clock the days are on, in minutes east of UTC (?utc_offset_minutes=, default 0:"
            " UTC); a browser sends -new Date().getTimezoneOffset()"
        )
    )
    repos: list[RepoFloorStats] = Field(
        description="Every repo with a run on the Floor or done in the 7 days, by name"
    )


class RunEventView(View):
    """One line of a run's activity (live frame ``run_event``)."""

    seq: int = Field(
        description=(
            "The line's number in its source: the codaf.events id, or the events.jsonl line"
            " (the SSE id, `<id>` or `f:<line>`, is the unique key and the resume cursor)"
        )
    )
    at: str = Field(description="ISO 8601, or empty when the line carries no time")
    kind: str = Field(description="tool_call, tool_output, ...")
    text: str = Field(description="Untrusted")
    guardrail: Literal["hook_denied", "judge_blocked", "judge_flagged"] | None


# --- Approvals -------------------------------------------------------------------------------


class ProposedRun(View):
    """One ticket of a proposal. Approving echoes ``issue_number``, ``body_hash``, ``paths``
    and ``depends_on`` back, so the decision binds to the ticket as shown (#184)."""

    repo: str
    intent: str = Field(description="Untrusted")
    agent: AgentName
    title: str | None = Field(description="Untrusted")
    issue_number: int
    body_hash: str
    paths: list[str]
    depends_on: list[int]
    est_usd: float
    issue_url: str | None = Field(description="Built only from the factory's repo")


class ApprovalProposal(View):
    runs: list[ProposedRun]
    unknown_issues: list[int] = Field(description="Named tickets that no longer exist")
    via: Via | None = Field(description=VIA)
    mcp_client: str | None = Field(description=MCP_CLIENT)


class ApprovalCommand(View):
    """A blocked command. The browser re-hashes ``command`` and sends the sha256 to allow it."""

    tool: str
    command: str = Field(description="Untrusted")
    command_sha256: str = Field(description="The app's own sha256 of command")
    approvable: bool
    not_approvable_reason: str | None


class ApprovalToolWrite(View):
    """A main-agent MCP write. Allowing it echoes ``arguments_sha256`` and ``mcp_service``
    back, so the decision binds to exactly the arguments and service shown (#184)."""

    tool_name: str
    arguments_preview: str = Field(
        description=(
            "Untrusted: the stored arguments object as indented JSON (Python"
            " `json.dumps(arguments, indent=2, sort_keys=True)`), so every character outside"
            " printable ASCII is a `\\uXXXX` escape"
        )
    )
    arguments_sha256: str = Field(
        description=(
            "sha256 (lowercase hex) of the UTF-8 bytes of the canonical JSON of"
            ' `{"arguments": A, "tool": tool_name}`, where A is `JSON.parse(arguments_preview)`:'
            " object keys sorted by code point at every level; no whitespace (separators `,`"
            ' and `:`); `\\"`, `\\\\`, `\\b`, `\\f`, `\\n`, `\\r`, `\\t` for those characters;'
            " every other character outside U+0020-U+007E as a lowercase `\\uXXXX` escape (a"
            " UTF-16 surrogate pair above U+FFFF); numbers as Python's json module writes them"
            ' (Python `json.dumps(obj, sort_keys=True, separators=(",", ":"))`). A browser'
            " re-derives it exactly when every number in arguments_preview is an integer within"
            " +/-(2^53 - 1) written without `.`, `e` or `E`; otherwise it can only echo it"
        )
    )
    mcp_service: str | None = Field(description="null: queued before #184; it can only be denied")


class ApprovalQuestion(View):
    text: str = Field(description="Untrusted")


class ApprovalFlag(View):
    source: str | None = Field(description="The tool whose output was flagged")
    probability: float | None
    blocked: bool
    results_event_id: int | None = Field(
        description=(
            "The run results these flags come from. Dismissing echoes it back, so the"
            " dismissal binds to the flags shown (#220)"
        )
    )


ApprovalKind = Literal["run_proposal", "command", "tool_write", "question", "flagged_content"]
ApprovalAction = Literal["approve", "deny", "answer", "dismiss"]


class ApprovalView(View):
    """One decision the owner owes: a card in Needs you and under the agent turn that raised it.

    Exactly one of ``proposal``, ``command``, ``tool_write``, ``question`` and ``flag`` is set,
    matching ``kind``. ``actions`` lists only decisions a route accepts today. A decided one
    (only ever the owner's own decision) has a ``status`` other than pending, ``decided_at``,
    a ``receipt`` and no ``actions``.
    """

    approval_id: str
    kind: ApprovalKind
    status: Literal["pending", "approved", "denied", "answered", "dismissed", "expired"]
    created_at: str
    decided_at: str | None
    run_id: str | None = Field(description="null for a proposal")
    seq: int | None
    repo: str | None
    actions: list[ApprovalAction]
    requires_hold: bool = Field(description="Allow with a hold-to-confirm button")
    agent_text: str | None = Field(description="Untrusted: the agent's stated reason")
    proposal: ApprovalProposal | None
    command: ApprovalCommand | None
    tool_write: ApprovalToolWrite | None
    question: ApprovalQuestion | None
    flag: ApprovalFlag | None
    receipt: str | None = Field(
        description=(
            "The one-line receipt after a decision, without its time (decided_at): Approved,"
            " Allowed, Denied, Answered or Dismissed"
        )
    )


# --- Connections -----------------------------------------------------------------------------


class OwnerView(View):
    user_name: str
    display_name: str | None


class DeviceFlowView(View):
    """A sign-in in progress, so a reloaded page picks it back up: the opaque id the page polls
    or confirms with, and what the owner reads. Never the device code or a token."""

    flow_id: str
    user_code: str
    verification_uri: str
    expires_at: str
    step: Literal["show_code", "enter_confirmation", "waiting"]
    error: str | None


class DatabricksBackground(View):
    """The secure-code ("background") sign-in that keeps runs going."""

    state: Literal["off", "pending", "on", "expired", "unavailable"]
    expires_at: str | None
    unavailable_reason: str | None


class DatabricksConnection(View):
    background: DatabricksBackground
    flow: DeviceFlowView | None


class GitHubConnection(View):
    state: Literal["not_set_up", "disconnected", "pending", "connected"]
    login: str | None
    flow: DeviceFlowView | None


class ConnectionsView(View):
    owner: OwnerView
    workspace_host: str
    allowed_link_hosts: list[str] = Field(description="Hosts the frontend may open links to")
    dev_mode: bool
    databricks: DatabricksConnection
    github: GitHubConnection
    missing_tools: list[str]
    ready_for_runs: bool


# --- Conversation ----------------------------------------------------------------------------


class TurnView(View):
    """One turn of the owner's conversation with the main agent (live frame ``turn``)."""

    turn_id: str
    role: Literal["owner", "agent"]
    created_at: str
    text: str | None = Field(description="The owner's message")
    surface: dict[str, Any] | None = Field(
        description="The agent's reply: an A2UI envelope (shared/a2ui-catalog.json)"
    )
    status: Literal["streaming", "done", "error"]
    activity: str | None
    started_at: str | None
    error: str | None
    approval_ids: list[str]
    run_ids: list[str]


class ConversationView(View):
    conversation_id: str | None = Field(description="null until the owner's first message")
    turns: list[TurnView] = Field(description="The newest page, oldest first")
    older_cursor: str | None = Field(description="Pass as ?before= for the previous page")
    in_flight_turn_id: str | None


class EarlierConversationView(View):
    """One conversation New conversation replaced (#303). Read-only: no route writes to it."""

    conversation_id: str = Field(
        description="Read its turns at /api/conversation/earlier/{conversation_id}"
    )
    title: str | None = Field(
        description="The owner's first message in it, cut to 120 characters; render as text"
    )
    started_at: str = Field(description="Its first turn")
    ended_at: str = Field(description="When New conversation replaced it")
    turn_count: int = Field(description="The owner's messages in it, each with the agent's reply")


class EarlierConversationsView(View):
    conversations: list[EarlierConversationView] = Field(
        description="Newest first, at most 50"
    )
    total: int = Field(description="Every earlier conversation that has turns")


# --- Agent -----------------------------------------------------------------------------------


class AgentReadiness(View):
    ready: bool
    not_ready_reason: str | None
    model: str | None = Field(description="The main agent's model; null when unknown")


class SkillView(View):
    skill_id: str
    name: str = Field(description="Untrusted when source is added")
    description: str = Field(description="Untrusted when source is added")
    source: Literal["builtin_databricks", "builtin_partner", "unity_catalog", "added"]
    status: Literal["in_use", "off", "failed"]
    status_reason: str | None
    can_remove: bool


class BuiltinSkills(View):
    state: Literal["off", "turning_on", "on"] = Field(
        description=(
            "The built-in skill pack, all of them at once: on by default (#264), off when the"
            " owner turned it off (PUT /api/agent/builtin-skills, #280). On, the chat agent reads"
            " them all from the app bundle, and every run gets the Databricks skills and the"
            " Partner AI Dev-Kit (its track's bundle, or all 18 with no track, #334); off, neither"
            " chat nor a run prepared after it gets any. Never turning_on since #264"
        )
    )
    count: int = Field(description="How many built-in skills the pack holds, on or off")
    can_turn_on: bool = Field(
        description="False since #264: the old turn-on (POST /api/skills/publish-vendored, a"
        " share to Unity Catalog) turns nothing on. While state is off, PUT"
        " /api/agent/builtin-skills with {\"enabled\": true} turns the pack back on (#280)"
    )
    blocked_reason: str | None = Field(description="Null since #264: nothing blocks them")
    destination: str | None = Field(
        description=(
            "catalog.schema that sharing them to Unity Catalog (POST"
            " /api/skills/publish-vendored, optional since #264) publishes to"
        )
    )
    failed_reason: str | None = Field(
        description="Why the last turn-on failed, while they are off; app-written (#233)."
        " Null since #264"
    )
    can_turn_off: bool | None = Field(
        description="True while the pack is on: PUT /api/agent/builtin-skills with"
        " {\"enabled\": false} turns every built-in skill off for the agent in chat and for"
        " runs prepared after it; a run already going keeps them (#280)"
    )


class BuiltinSkillsSetting(View):
    """``PUT /api/agent/builtin-skills``: the pack's stored switch (#280)."""

    enabled: bool


class SkillsLocation(View):
    catalog: str | None
    schema_: str | None = Field(alias="schema")
    can_write: bool
    blocked_reason: str | None
    default_catalog: str | None = Field(
        description=(
            "The workspace default catalog, to prefill the field while none is saved; null once"
            " one is saved, signed out, or when the workspace has none (#233)"
        )
    )
    list_failed_reason: str | None = Field(
        description=(
            "Set when reading the skills in catalog.schema failed, so their absence is not"
            " \"none\"; null when they were read, or not tried (signed out: blocked_reason;"
            " no catalog saved) (#233)"
        )
    )

    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)


class SkillFile(View):
    path: str
    size: int
    sha256: str | None = Field(
        description=(
            "sha256 (hex) of an image's stored bytes, so a review can re-hash a bundle with an"
            " image it cannot show (#233); null for a file shown as text, which the review"
            " hashes from that text"
        )
    )


class SkillText(View):
    path: str
    text: str = Field(description="Untrusted: shown as plain text")


class SkillAdditionView(View):
    addition_id: str
    name: str = Field(description="Untrusted")
    description: str = Field(description="Untrusted")
    source_kind: Literal["upload", "git", "uc"]
    source_ref: str
    files: list[SkillFile]
    skill_md: str = Field(description="Untrusted: shown as plain text")
    text_files: list[SkillText] = Field(
        description="Every other text file, so the owner reads all they approve (#187)"
    )
    bundle_sha256: str = Field(description="Approving echoes it back as expected_sha256")
    status: Literal["pending", "failed"]
    status_reason: str | None


class WorkerView(View):
    paused: bool
    online: bool | None = Field(description="null until a worker has ever reported in")
    last_seen_at: str | None


class PreferenceView(View):
    preference_id: str
    text: str
    origin: Literal["learned", "suggested_in_chat", "added_by_you"]
    origin_text: str | None
    scope_repo: str | None = Field(
        description="The repo of a one_repo preference; null: all repos, or a repo no longer known"
    )
    status: Literal["suggested", "active", "replaced"]
    pref_key: str | None = Field(
        description=(
            "What the agent is told it as (`- [scope] pref_key: value`); using a preference"
            " replaces any in use with the same key (#233)"
        )
    )
    scope: Literal["all_repos", "one_repo"] | None = Field(
        description="one_repo with a null scope_repo: its repo is no longer known (#233)"
    )


class SandboxesReadout(View):
    """Whether the Sandboxes API answers the owner's secure-code sign-in (#163): the last SDK
    call's outcome, or one cached list probe (never a create)."""

    state: Literal["reachable", "unreachable", "needs_sign_in"] = Field(
        description="needs_sign_in: signed out, so nothing was called"
    )
    checked_at: str | None = Field(description="When the API last answered; null signed out")
    error: str | None = Field(description="The SDK error's type name only, when unreachable")


class InjectionJudgeReadout(View):
    """What every run's pf-judge is configured with (config only, no warehouse call)."""

    warehouse_id: str | None = Field(
        description="null: the worker discovers a serverless PRO warehouse inside the Sandbox"
    )
    block_threshold: float = Field(description="A score at or above it blocks the output")
    flag_threshold: float = Field(
        description="A score at or above it, below block_threshold, flags but lets it through"
    )


class InstallReadout(View):
    """The install's run prerequisites, as ``GET /api/setup/status`` reports them (#278)."""

    sandboxes: SandboxesReadout | None = Field(
        description="null: no Sandbox client in this build, or it could not be read"
    )
    injection_judge: InjectionJudgeReadout | None = Field(
        description="null: no worker preparer in this build"
    )


class ReusableSandboxView(View):
    """One reusable Sandbox PartyFact created and hardened for the owner (#290).

    Only Sandboxes PartyFact recorded as created are ever listed: no other Sandbox in the
    workspace is shown or touched. Runs share it (#315), each in its own folder as its own worker,
    and can see each other's and earlier runs' files. A deleted one is not listed.
    """

    name: str
    status: Literal["creating", "ready", "failed", "retired"] = Field(
        description=(
            "creating: being created and hardened (about half a minute); runs get their own"
            " Sandbox meanwhile."
            " failed: it could not be made, or its guardrails could not be confirmed."
            " retired: deleted outside PartyFact. A stopped one stays ready: the next run"
            " starts it and hardens it again"
        )
    )
    status_reason: str | None = Field(description="Why it failed, in plain words; app-written")
    state: Literal["running", "stopping", "stopped", "starting", "gone"] | None = Field(
        description=(
            "What the Sandboxes API says now. gone: deleted outside PartyFact. null: not asked"
            " (signed out, or the call failed)"
        )
    )
    created_at: str
    in_use_by_run_id: str | None = Field(
        description="The longest-running run at work in it now (not counting open chats)"
    )
    selected: bool = Field(description="The setting sends runs here")
    can_select: bool = Field(
        description="PUT /api/sandboxes/setting with mode reuse and this name accepts it"
    )
    can_stop: bool = Field(
        description=(
            "POST /api/sandboxes/{name}/stop accepts it: running and no run using it. Stopping"
            " keeps its files; the next run starts it again"
        )
    )
    can_delete: bool = Field(
        description=(
            "DELETE /api/sandboxes/{name} accepts it: no run is using it and it is not being"
            " created. Deleting removes its files"
        )
    )
    active_runs: int | None = Field(
        description=(
            "Runs in it now, open chats included (#312); null until the backend reports it"
        )
    )
    capacity: int | None = Field(
        description=(
            "How many active runs it takes at once (4, #312): it is available to a new run"
            " only below this; null until the backend reports it"
        )
    )


class SandboxSettingsView(View):
    """The global Sandbox setting (#290): a new Sandbox for each run (the default), or reuse one.

    **"Prefer same Sandbox when available" (#312) is ``mode``:** on is ``reuse`` (with
    ``sandbox_name``, the selected PartyFact Sandbox), off is ``new_each_run``. A new run joins
    that Sandbox in its own folder, with its own Omni session, while it is available
    (``ReusableSandboxView.active_runs`` below ``capacity``, and enough of its 24 h left), and
    otherwise gets its own new Sandbox, never waiting for another run (#315).

    Every mutating reply (``PUT /api/sandboxes/setting``, ``POST /api/sandboxes``, ``POST
    /api/sandboxes/{name}/stop``, ``DELETE /api/sandboxes/{name}``) is this view.
    """

    mode: Literal["new_each_run", "reuse"]
    sandbox_name: str | None = Field(description="The reusable Sandbox runs go to; null: new")
    sandboxes: list[ReusableSandboxView]
    can_create: bool = Field(description="POST /api/sandboxes accepts it now")
    create_blocked_reason: str | None = Field(description="Why not, in plain words")


class AgentView(View):
    agent: AgentReadiness
    skills: list[SkillView]
    builtin: BuiltinSkills
    skills_location: SkillsLocation
    pending_skills: list[SkillAdditionView]
    worker: WorkerView
    preferences: list[PreferenceView]
    pending_total: int | None = Field(
        description="Every pending addition; pending_skills shows the newest 10 (#233)"
    )
    max_upload_bytes: int | None = Field(
        description=(
            "The largest file an upload may send (a .zip; a lone SKILL.md is also held to"
            " 64 KiB) (#233)"
        )
    )
    install: InstallReadout | None = Field(
        description=(
            "Sandboxes and the injection judge (#278); null when this build has neither"
        )
    )
    sandboxes: SandboxSettingsView | None = Field(
        description="The Sandbox setting and the owner's reusable Sandboxes (#290)"
    )


# --- Launch replies (#246) -------------------------------------------------------------------
# The bodies `api/attention.py` already returned, now typed: the Floor's bay spawn reads
# `tickets[].run_id` and `run_id`. `launch_status` and `run_state` stay plain strings: a reply
# that failed validation would turn an approval that already committed into a 500, and a Literal
# here would make the worker's `LaunchStatus` contract surface outside the contract lane. A new
# key in either handler's reply needs its field here in the same PR (`extra="forbid"`).


class LaunchedTicket(View):
    issue_number: int
    launch_status: str  # worker.launch.LaunchStatus, kept a string like run_state (see above)
    run_id: str | None
    run_state: str | None
    already_active: bool


class ProposalApprovedReply(View):
    """``POST /api/proposals/{intake_id}/approve``: every ticket's run, in issue order."""

    intake_id: int
    state: Literal["approved"]
    factory_id: str
    tickets: list[LaunchedTicket]


class RetryReply(View):
    """``POST /api/runs/{run_id}/retry``: the new attempt's run."""

    run_id: str
    parent_run_id: str
    attempt: int


class RunArchiveReply(View):
    """``POST /api/runs/{run_id}/archive`` and ``/restore`` (#266): the attempt chain moved."""

    run_ids: list[str] = Field(description="The whole chain, oldest attempt first")
    archived_at: str | None = Field(description="This run's archived_at now; null once restored")


class CloseRunReply(View):
    """``POST /api/runs/{run_id}/close`` (#312): the run's chat after the close."""

    run_id: str
    chat: ChatView


class RunDeleteReply(View):
    """``DELETE /api/runs/{run_id}`` (#266): the chain deleted for good, the same on a repeat."""

    run_ids: list[str] = Field(description="The whole chain, oldest attempt first")
    deleted_at: str


# --- Validations (#374) ----------------------------------------------------------------------
# A status, a stage and a score are always computed by the server from stored evidence; nothing
# a client or a model sends sets one. The score is a guide to completeness, never a verdict.

ValidationStage = Literal["describe", "show", "prove", "review", "send"]
ValidationStatus = Literal[
    "not_applicable", "databricks", "conflict", "failed", "verified", "partly", "shown",
    "claimed", "unclear", "open",
]
# Only track_not_confirmed, expectations_not_confirmed, no_demo, no_diagram, still_checking and
# already_sent are still used (#567). The others stay, because a name is never taken away
ValidationStop = Literal[
    "track_not_confirmed", "expectations_not_confirmed", "no_demo", "no_diagram",
    "must_pass_failed", "must_pass_conflict", "score_too_low", "already_sent",
    "question_unanswered", "points_not_confirmed", "still_checking",
]
ValidationFileKind = Literal["demo", "diagram", "repo_bundle", "other"]
EvidenceSource = Literal["repo", "log", "demo", "diagram", "document", "partner"]
EvidenceAnswer = Literal["supports", "contradicts", "not_found"]


class ValidationErrorDetail(View):
    code: str = Field(description="Stable; switch on this")
    message: str = Field(description="What went wrong and what to do next, in plain words")
    stops: list[ValidationStop] = Field(
        default=[], description="Only with cannot_send: everything that keeps can_send false."
        " No checklist item, answer or score ever does"
    )
    outbox_leftover: str | None = Field(
        default=None, description="Only with package_left_in_outbox (#605): the path of the"
        " package that a send that did not finish left in the outbox, and that the app was not"
        " allowed to remove. It can be deleted by hand"
    )


class ValidationErrorView(View):
    """The body of every refusal by a ``/api/validations`` route."""

    detail: ValidationErrorDetail


class ValidationSettingsView(View):
    """Where uploads and packages go. Each is ``/Volumes/<catalog>/<schema>/<volume>``."""

    private_volume: str | None = Field(description="Uploads land here and stay here")
    outbox_volume: str | None = Field(description="Only an approved package is written here")
    warehouse_id: str | None = Field(description="Runs the log checks; null: not chosen")
    set_by_deploy: list[Literal["private_volume", "outbox_volume"]] = Field(
        description="Set by the deployment, so they cannot be changed on the screen"
    )
    ready: bool = Field(description="Both volumes are set; until then nothing can be uploaded")


# The models that read the partner's files and check what was found (#615). Only models that
# PartyFact recommends for a job, measured on its own made-up files, can be chosen, and of those
# only one that this workspace serves. What a model can read is PartyFact's measurement: the
# workspace's list of models names them and says nothing else.
ValidationModelJob = Literal["clip_reader", "file_reader", "check", "double_check"]
ValidationModelReads = Literal["pictures", "pdf", "video"]


class ValidationModelOptionView(View):
    """One model that PartyFact recommends for a job."""

    model: str = Field(
        description="The name the workspace serves it by, such as system.ai.gemini-4-argon. For"
        " Technical details only"
    )
    label: str = Field(description="Its name on the screen, such as Gemini 4 Argon")
    reads: list[ValidationModelReads] = Field(
        description="What of a partner's files it can read, as PartyFact measured it"
    )
    available: bool | None = Field(
        description="This workspace served it when it was last asked. Only an available one can"
        " be chosen. Null: the workspace was not asked yet"
    )


class ValidationModelJobView(View):
    """One job that a model does for every validation of this app."""

    job: ValidationModelJob = Field(
        description="clip_reader: watches the partner's demo clips, so each of its options reads"
        " video; file_reader: reads their pictures and pdfs; check: checks what was found against"
        " the checklist; double_check: looks at those findings again, so it is never the check's"
        " model"
    )
    chosen_model: str | None = Field(description="The owner's choice. Null: the default")
    default_model: str | None = Field(
        description="Used while chosen_model is null. Null: this server has no default for it yet"
    )
    options: list[ValidationModelOptionView] = Field(
        description="Every model PartyFact recommends for this job, in the order to show them,"
        " with those this workspace does not serve. Only the available ones are offered"
    )
    set_by_deploy: bool = Field(
        description="The deployment sets this job's model, so it cannot be changed on the screen"
    )
    ready: bool | None = Field(
        description="The model it uses (chosen_model, else default_model) is one of options and"
        " was available at the last check. False: the job waits until another is chosen, and"
        " never switches to another model by itself. Null: the workspace was not asked yet"
    )


class ValidationModelsView(View):
    """The models in settings (#615): what each job uses, and what it could use instead."""

    jobs: list[ValidationModelJobView] = Field(
        description="Each job once: clip_reader, file_reader, check, double_check, in the order"
        " to show them"
    )
    checked_at: str | None = Field(
        description="When the workspace was last asked which models it serves. Null: not yet"
    )


class RefusedFileView(View):
    """The file that the partner sent for this step, and that could not be used."""

    file_id: str
    name: str = Field(description="Untrusted")
    reject_code: str | None
    demo_limit_s: int | None = Field(description="As in ValidationView, for demos_too_long")


class NextStepView(View):
    """The one thing to do now, computed together with the stage."""

    code: Literal[
        "describe_expectations", "upload_demo", "upload_diagram", "wait_for_files",
        "wait_for_demo", "confirm_points", "confirm_track", "fix_item", "prove_item",
        "wait_for_checks", "check_again", "review_facts", "review_package", "send_package",
        "wait_for_databricks", "answer_question", "answer_databricks",
    ] = Field(
        description="check_again: a file could not be checked, and only the owner's Check starts it"
        " again. No step asks for an item, an answer, code or logs, so fix_item, prove_item,"
        " answer_question, answer_databricks and review_facts are not used any more"
    )
    text: str
    who: Literal["you", "app", "databricks"] = Field(
        description="Who acts next. databricks: nobody here does, by the partner's own word that"
        " they told Databricks. Not that Databricks has the package"
    )
    item_id: str | None = Field(
        description="The checklist item, for fix_item, prove_item and answer_question. For"
        " answer_databricks too, unless the question is about no item, or one that is gone"
    )
    fact_id: str | None = Field(
        description="The question to answer, for answer_question. item_id applies only if it is yes"
    )
    question_id: str | None = Field(
        description="For answer_databricks: which of the validation's questions"
    )
    refused_file: RefusedFileView | None = Field(
        description="For upload_demo and upload_diagram: the newest file sent for it, if it was"
        " refused and there is no other. text never has its name"
    )


class ValidationProgress(View):
    """What a task card and the page itself both show."""

    validation_id: str
    partner_name: str
    product_name: str
    created_at: str
    track: Track | None = Field(description="null until the owner confirms it")
    stage: ValidationStage
    next_step: NextStepView
    score: int = Field(
        description="0 to 100: how complete the evidence is, not a verdict and no gate. It is"
        " score_shown and score_by_word together"
    )
    score_shown: int | None = Field(description="The part that is shown. Never null")
    score_by_word: int | None = Field(
        description="What the partner's word adds to it, half for each item. Never null"
    )
    can_send: bool
    items_verified: int = Field(description="Of items_total")
    items_total: int = Field(description="Items that count toward the score")
    cycle_number: int
    sent_at: str | None = Field(description="When the newest cycle's package was sent")
    can_delete: bool | None = Field(
        description="Whether the owner may delete it (#605): never once any check of it was"
        " sent. Null: this server cannot delete one yet"
    )


class ValidationSummaryView(ValidationProgress):
    """One card of the task list."""

    open_alerts: int


class ValidationsView(View):
    validations: list[ValidationSummaryView] = Field(description="Newest first")


class AttemptView(View):
    """One validation the owner started, also one that was deleted from the list (#605). The
    names are all that it holds of what the partner typed."""

    validation_id: str
    product_name: str
    partner_name: str
    track: Track | None = Field(description="null until the owner confirms it")
    started_at: str = Field(description="When it was started")
    stage: ValidationStage = Field(description="As the list works it out, from what is stored")
    sent_at: str | None = Field(
        description="When its newest package was sent, over all its checks. Null: never"
    )
    deleted_at: str | None = Field(description="Null while it is on the list")


class AttemptsView(View):
    attempts: list[AttemptView] = Field(
        description="Every validation the owner started, deleted ones too. Newest first, then by"
        " id"
    )


class ValidationCycleView(View):
    """One round of checking, from the first demo to the package that was sent."""

    cycle_id: str
    number: int
    origin: Literal["first", "repeated"] = Field(
        description="repeated: every check after the first, whatever started it"
    )
    is_open: bool = Field(description="false: it was sent, so a change needs a new cycle")
    started_at: str
    checklist: str | None = Field(description="<track>@<version>; null until a track is set")
    checklist_status: Literal["draft", "approved"] | None
    checklist_changed: bool = Field(
        description="The checklist file is no longer the one this cycle started with"
    )
    repo: str | None = Field(description="owner/name of the public repo that is reviewed")
    source_file_id: str | None = Field(description="Or the uploaded git bundle")
    commit_sha: str | None = Field(
        description="The commit under review; null until a review has looked it up"
    )


class CitationView(View):
    """Untrusted: a line of the partner's code."""

    path: str
    line: int
    text: str


class MomentView(View):
    """Untrusted: what a model saw in the demo."""

    start_s: float
    end_s: float | None
    what: str
    on_screen: str | None


class EvidenceView(View):
    """One answer an item's status rests on. An answer about a removed file, an older commit or
    another User-Agent does not count, so it is not listed. Every text in it is untrusted."""

    source: EvidenceSource
    answer: EvidenceAnswer
    observed_at: str
    file_id: str | None = Field(description="demo, diagram, document: the file")
    commit_sha: str | None = Field(description="repo: the commit")
    words: str | None = Field(description="partner: the claim. Databricks will check it")
    from_check: int | None = Field(
        description="The check that first gave this answer, when it was brought along from there"
    )
    reasoning: str | None = Field(description="repo")
    citations: list[CitationView] = Field(description="repo")
    not_read: list[str] = Field(description="repo: paths the review could not read")
    moments: list[MomentView] = Field(description="demo: open the video at start_s")
    sound_read: bool | None = Field(
        description="demo: whether the sound was read too; null: it has none, or not known"
    )
    labels: list[str] = Field(description="diagram, document: the words it was found by")
    page: int | None = Field(description="diagram, document")
    log_window: str | None = Field(description="log: <from>/<to>, ISO dates")
    log_rows: int | None = Field(description="log: how many rows matched")


class ChecklistItemView(View):
    item_id: str
    title: str
    why: str
    ask: str = Field(description="What to show or upload")
    source_url: str = Field(description="The public page the requirement comes from")
    must_pass: bool
    who: Literal["app", "partner_proof", "partner_confirms", "databricks"] = Field(
        description="Who proves it"
    )
    status: ValidationStatus = Field(description="What the app saw, whatever the partner says")
    by_word: bool | None = Field(
        description="The partner says that the product does this. It earns half the points, also"
        " with something against it. False where the item does not count. Never null"
    )
    applies_when: list[str] = Field(description="fact_id values that must all be true")
    unmet: list[list[Literal["repo", "log", "demo", "diagram", "document"]]] = Field(
        description="What is still missing: one source from each group"
    )
    evidence: list[EvidenceView]


class UnseenItemView(View):
    """One line of "We did not see these in your demo"."""

    item_id: str
    words: str = Field(
        description="What the partner says yes to, in plain words. It is quoted in their answer, so"
        " show it as it is"
    )
    group: str | None = Field(
        description="The heading it stands under. The lines of one are together. Null: the list is"
        " short, so it has no headings"
    )
    left_out: bool = Field(
        description="The partner saw this line and took it out, so do not ask again. False again"
        " once there is a demo that was not there then"
    )


class FactView(View):
    """A yes/no question that decides which items apply. Unanswered counts as yes."""

    fact_id: str
    question: str
    value: bool | None = Field(description="null: not answered")
    reason: str | None = Field(description="Needed for a no; it goes to the partner engineer")
    answered_at: str | None


class InterviewLineView(View):
    """One line of the card of the interview. The words are the app's own."""

    fact_ids: list[str] = Field(
        description="The questions that it answers. More than one: a no is a no to each, and a yes"
        " is one to the first only"
    )
    words: str
    group: str = Field(description="The heading for it in a long list. Those of one are together")
    source: Literal["said", "description", "demo", "card", "stored", "list"] | None = Field(
        description="Where the answer is from. list: nobody mentioned it, so the partner confirms"
        " it here. stored: they confirmed it before. Null: it is open"
    )
    quote: str | None = Field(
        description="The partner's words, or the reason that is stored. With source demo: untrusted"
    )
    file_id: str | None = Field(description="The clip that shows it")
    at_s: float | None = Field(
        description="The second in that clip. On a line of does_not: the demo seems to show it all"
        " the same, and the partner's answer stands"
    )


class InterviewView(View):
    """The card of the interview: what the partner accepts with one press (#568). Until then it
    counts for nothing. It is worked out on each read, so it is there without a talk."""

    state: Literal["none", "talking", "ready", "confirmed"] = Field(
        description="none: there was no talk and no card yet. ready: the talk is over, or the"
        " partner saved the card"
    )
    digest: str = Field(description="Of all that is on the card. A save and a press name it")
    partner_name: str
    product_name: str
    description: str | None = Field(
        description="The agent may have written it, until it is confirmed"
    )
    track: Track | None
    user_agent: str | None = Field(description="The product in it, such as Acme_Sync")
    does: list[InterviewLineView]
    does_not: list[InterviewLineView] = Field(
        description="Every no that a press stores. Show all of them"
    )
    not_clear: list[InterviewLineView] = Field(description="They stay open. Must-haves first")
    missing: list[Literal["description", "track"]] = Field(
        description="What the press still needs"
    )
    changes: list[str] = Field(
        description="What a press would change: names of the fields here, and fact ids"
    )
    confirmed_at: str | None = Field(description="The last press. Null: there was none")


class RecordingLineView(View):
    """One thing to show. The words are the app's own."""

    item_id: str
    text: str
    page: str = Field(description="Its page in the public partner framework")
    must: bool = Field(description="A must-have. False: good to have")
    proof: list[Literal["repo", "log", "demo", "diagram", "document"]] = Field(
        description="On a line of elsewhere: what can show it. Empty on all others"
    )


class RecordingPartView(View):
    """One clip of the demo script."""

    title: str
    seconds: int = Field(description="About how long it takes")
    lines: list[RecordingLineView]


class RecordingOpenView(View):
    """A question without an answer, and what to film if it is a yes."""

    fact_id: str
    when: str = Field(description="How its lines begin, such as: If it uses Lakebase")
    lines: list[RecordingLineView]


class RecordingScriptView(View):
    number: int | None = Field(
        description="Goes up with each changed answer or partner type. Null: the answers are from"
        " before plans had numbers"
    )
    made_on: str = Field(description="The day of the newest changed answer, as 2026-12-29")
    seconds: int = Field(description="Of all parts. Never more than 15 minutes")
    whole: RecordingLineView | None = Field(description="What all clips together show")
    parts: list[RecordingPartView] = Field(description="In the order to record them")
    elsewhere: list[RecordingLineView] = Field(description="What no video shows")
    not_clear: list[RecordingOpenView] = Field(description="At most three, must-haves first")
    more_open: int = Field(
        description="How many more questions about the demo are open and not in not_clear"
    )
    more_must: int = Field(
        description="How many must-haves wait for an answer and are in no line of not_clear"
    )
    tip: str | None = Field(description="Untrusted: a line of advice that the agent wrote")


class RecordingPlanView(View):
    """The partner's demo script (#568). It is made on each read, from accepted answers only."""

    plan: RecordingScriptView | None = Field(
        description="Null with full_checklist false: the partner type is not confirmed yet"
    )
    full_checklist: bool = Field(
        description="True: a script was made that cannot be trusted, or none could be made. Show"
        " the full checklist in its place"
    )
    changed: str | None = Field(
        description="One sentence on what made this plan another one than the plan before it"
    )


class PointView(View):
    """An integration point: something the product does with Databricks."""

    point_id: str
    title: str = Field(description="Untrusted when source is demo")
    detail: str | None = Field(description="Untrusted when source is demo")
    source: Literal["demo", "partner"]
    state: Literal["proposed", "confirmed", "dismissed"]
    file_id: str | None
    start_s: float | None = Field(description="Where the demo shows it")
    evidence_text: str | None = Field(description="Untrusted: what was seen or said")
    edited: bool | None = Field(
        description="demo: the partner replaced the reader's words. Null: it was answered before"
        " the app kept the reader's text, so it is not known whose words these are"
    )
    read_as: str | None = Field(
        description="Untrusted: all that the demo's reader wrote, once the point is answered."
        " Null: there is none, or it was not kept"
    )
    answered: bool | None = Field(
        description="False while it is proposed, and for one whose clip was removed first. Null:"
        " it is not known which of the two"
    )
    clip_withdrawn: bool | None = Field(
        description="Its clip was removed, in this check or an earlier one. Null: not known"
    )
    own_look: bool | None = Field(
        description="Still to be answered, and what looks like a password or a token was seen"
        " there, so it is not confirmed together with others"
    )


class FileView(View):
    file_id: str
    kind: ValidationFileKind
    name: str
    media_type: str | None
    size_bytes: int
    duration_s: float | None
    state: Literal["received", "checked", "rejected", "removed"]
    reject_code: str | None
    received_at: str
    seen_secrets: list[SeenSecretView] | None = Field(
        description="Each place where a reader saw what looks like a password or a token, from the"
        " moment the file was read. Never what it was. Null: none"
    )


class WorkItemErrorView(View):
    item_id: str
    error_code: str


class ValidationWorkView(View):
    """One piece of background work of this cycle."""

    work_id: str
    kind: Literal[
        "check_file", "read_demo", "propose_track", "match_evidence", "read_diagram",
        "repo_review", "log_check",
    ]
    state: Literal["waiting", "ready", "running", "done", "failed", "cancelled"]
    waiting_for: Literal["owner", "time"] | None = Field(
        description="owner: it goes on once the owner is back in the app"
    )
    file_id: str | None
    error_code: str | None
    needs: str | None = Field(
        description="What to ask an admin for, when access is missing: a sentence, or the exact"
        " SQL to run. It can name the owner, so show it only to them"
    )
    failed_items: list[WorkItemErrorView] | None = Field(
        description="log_check: items that could not be checked, also while it waits for others."
        " Null when there are none"
    )
    tries_again_at: str | None = Field(
        description="When a paused row goes on by itself. With an error_code it hit a temporary"
        " problem; without one there was nothing to read yet"
    )
    updated_at: str


class ComparisonView(View):
    """How far the comparison of the evidence with the checklist is."""

    items_compared: int
    items_to_compare: int = Field(description="All of them, the compared ones included")


class NotComparedView(View):
    """Evidence that could prove these items or speak against them, but was not compared with
    them. They can be verified by something else all the same."""

    source: EvidenceSource
    file_id: str | None = Field(description="Null for the code and the logs")
    why: str = Field(description="In plain words, for the partner and for Databricks")
    item_ids: list[str]


class AlertView(View):
    alert_id: int
    kind: Literal[
        "new_check_started", "no_longer_compliant", "needs_new_evidence", "time_to_check_again"
    ]
    item_id: str | None
    created_at: str


class CopiedQuestionView(View):
    """What the partner pasted as a question from Databricks. The app has no link to Databricks, so
    it cannot know if it is one."""

    question_id: str
    item_id: str | None = Field(description="Null: not about one item")
    title: str | None = Field(
        description="Of the item, as its own checklist has it: the partner type may be another now"
    )
    words: str = Field(description="Untrusted: pasted")
    answer: str | None = Field(description="The partner's own words. Null: not answered yet")
    after_check: int = Field(description="The last check that was sent before it was copied in")


class ValidationView(ValidationProgress):
    """One validation, with its newest cycle. The reply of every write to it."""

    track_confirmed_at: str | None
    proposed_track: Track | None = Field(description="A suggestion; the owner confirms a track")
    proposed_track_reason: str | None = Field(description="Untrusted: model-written")
    expectations: str | None = Field(description="The partner's own words")
    expectations_confirmed_at: str | None
    user_agent_product: str | None = Field(description="What the logs are searched for")
    stops: list[ValidationStop] = Field(
        description="Everything that keeps can_send false: what is missing of the description, the"
        " type, the demo and the diagram, or still_checking while something is read"
    )
    comparison: ComparisonView | None = Field(
        description="Null when nothing is being compared. It changes with every answer"
    )
    not_compared: list[NotComparedView] | None = Field(
        description="What was not compared yet, or could not be. The package says it too"
    )
    check_note: str | None = Field(
        description="Why Check would bring nothing new now. Null: it would, or work goes on"
    )
    cycle: ValidationCycleView
    items: list[ChecklistItemView] = Field(description="Empty until a track is confirmed")
    unseen: list[UnseenItemView] | None = Field(
        description="What the app did not see and the partner did not say yes to, in the order to"
        " show it, for one yes to all. POST .../claims takes every line, left_out or not. Nothing"
        " waits for it. Empty while a file is read and before a demo was compared. Never null"
    )
    unseen_digest: str | None = Field(
        description="What the lines of unseen say. POST .../claims sends it back, and is refused if"
        " a line or its words are others by then. Never null"
    )
    facts: list[FactView]
    points: list[PointView]
    questions: list[CopiedQuestionView] | None = Field(
        description="What the partner copied in for this check to answer, oldest first"
    )
    last_sent_check: int | None = Field(
        description="The number of the last check that was sent. Null: none was, so there is"
        " nothing for Databricks to ask about yet"
    )
    files: list[FileView]
    demo_limit_s: int | None = Field(
        description="How long all recordings of one validation may be together, whatever each was"
        " uploaded as"
    )
    demo_left_s: float | None = Field(
        description="What is left of it. A recording that is still being checked is not in it"
    )
    package_path: str | None = Field(
        description="The full path of the package that was sent, in the partner's own outbox."
        " Databricks is not told of it. Null: not sent"
    )
    package_sha256: str | None = Field(
        description="The fingerprint (SHA-256) of the file at package_path, as it was written. The"
        " download of it is refused unless the file still has it. Null: not sent"
    )
    told_databricks_at: str | None = Field(
        description="When the partner said that they told Databricks of it. Their own word, which"
        " they can take back; the app cannot see if it is so. Null: they did not say it"
    )
    outbox_leftover: str | None = Field(
        description="A failed send may have left this package in the outbox, and it is no longer"
        " what was approved. The app tries to remove it after every change and send, and shows it"
        " here until it is sure that it is gone for good; it can be deleted by hand too. Null:"
        " nothing is left"
    )
    work: list[ValidationWorkView]
    alerts: list[AlertView] = Field(description="Raised and not marked as seen")


class PackageFileView(View):
    file_id: str
    kind: ValidationFileKind
    name: str
    size_bytes: int
    sha256: str
    entry: str | None = Field(
        description="Its name inside the zip; null for a removed file, which is not in it"
    )
    contradicted: list[str] | None = Field(
        description="Only for a removed file: the items it spoke against"
    )


class PackagePointView(View):
    title: str
    detail: str | None
    source: Literal["demo", "partner"] | None = Field(
        description="demo: read from the recording; partner: added by hand"
    )
    edited: bool | None = Field(
        description="The partner replaced the words of the demo's reader. Null: not known, the"
        " reader's text was not kept"
    )
    read_as: str | None = Field(
        description="Untrusted: what the reader had written. Only when edited"
    )
    file_id: str | None
    clip_withdrawn: bool | None = Field(
        description="Its clip was withdrawn, so it is not in this package. Null: not said"
    )
    start_s: float | None


class PackageLeftOutPointView(View):
    """What the reader saw in a demo and is not among the points. Of a demo in this package, or of a
    withdrawn one that a point is from. It stops nothing."""

    read_as: str | None = Field(
        description="Untrusted: what the reader wrote. Null: it was not kept, see title"
    )
    title: str | None = Field(
        description="Untrusted: only without read_as. The words as they were when it was left out,"
        " by the reader or by the partner"
    )
    answered: bool | None = Field(
        description="False: the partner withdrew the clip before answering this. Null: not known"
    )
    file_id: str | None
    clip_withdrawn: bool | None = Field(
        description="Its clip was withdrawn, so it is not in this package. Null: not said"
    )
    start_s: float | None


class PackageNotAnsweredPointView(View):
    """What the reader saw in a demo of this package, and the partner said nothing about. It stops
    nothing, and is never the partner's word."""

    read_as: str = Field(description="Untrusted: what the reader wrote")
    file_id: str
    start_s: float | None


class PackageFactView(View):
    fact_id: str
    value: bool
    reason: str | None


class PackageMomentView(View):
    start_s: float
    end_s: float | None


class PackageEvidenceView(View):
    """Only where an answer came from: no code, repo path or reasoning leaves the install."""

    source: EvidenceSource
    answer: EvidenceAnswer
    file_id: str | None
    moments: list[PackageMomentView]
    from_check: int | None = Field(
        description="The earlier check that found it, if this one did not look again. Null: it did"
    )
    found_before_rewording: bool | None = Field(
        description="True: the description was changed after this was found, and it was not"
        " compared again. Null: not so, or not known"
    )


class PackageItemView(View):
    item_id: str
    title: str
    must_pass: bool | None
    status: ValidationStatus
    claim: str | None = Field(description="The partner's words. Databricks will check it")
    claim_from_check: int | None = Field(
        description="The earlier check in which they said it. Null: in this one"
    )
    evidence: list[PackageEvidenceView]
    unanswered: list[str] | None = Field(
        description="The questions (fact ids) that nobody answered and that decide whether this"
        " item applies: it is here by assumption. Null: a package from before it said so"
    )


class PackageEarlierItemView(View):
    item_id: str
    title: str | None = Field(
        description="As the checklist of that check had it. Null: this app no longer has that one"
    )
    must_pass: bool | None
    moments: list[PackageMomentView] = Field(description="demo: when it was seen in the clip")


class PackageEarlierView(View):
    """Evidence that spoke against these items and no longer does. It stops nothing."""

    check_number: int = Field(description="The check that found it")
    source: EvidenceSource
    file_id: str | None = Field(description="Null for the code and the logs")
    name: str | None = Field(description="Of the file, which need not be in this package")
    sha256: str | None = Field(description="Of the file")
    commit_sha: str | None = Field(description="Only for the code")
    why: str = Field(description="What replaced it, in plain words, for the partner and Databricks")
    items: list[PackageEarlierItemView]


class PackageQuestionView(View):
    """The partner's own copy of a question from Databricks, which this check answers."""

    after_check: int = Field(description="The last check that was sent before it was copied in")
    item_id: str | None = Field(description="Null: not about one item")
    title: str | None
    words: str = Field(description="Untrusted: pasted by the partner")
    answer: str | None = Field(description="The partner's own words. Null: they gave none")


class PackageNotRealView(View):
    """Where a reader saw what looks like a password or a token, and the partner says that it is
    not a real one. Never what it was."""

    file_id: str
    start_s: int | None = Field(description="The second of a clip")
    page: int | None = Field(description="On or near this page of a pdf")
    kinds: list[str] = Field(description="What it looks like, by the app's names for it")


class SeenSecretView(PackageNotRealView):
    """The same for each place that a reader wrote down, also one the partner did not answer yet.
    Without the partner's word it stops the approval and the send."""

    name: str = Field(description="Untrusted: the file's name")
    looks_like: str = Field(description="The kinds in plain words, such as: a Databricks token")
    not_real: bool = Field(description="The partner looked, and says that it is not a real one")


class PackagePageHashView(View):
    entry: str = Field(description="Its name inside the zip")
    sha256: str


class PackagePagesView(View):
    """What the manifest says about the pages that a person reads."""

    layout: int = Field(description="Which layout of the app they were made with")
    files: list[PackagePageHashView]


class PackageManifestView(View):
    """Exactly what is sent. A test puts the manifest together again from this view alone, so a
    field that is sent and not shown fails there."""

    format_version: str | None = Field(description="How the package is laid out, for its reader")
    validation_id: str | None
    cycle_id: str | None
    origin: Literal["first", "repeated"] | None = Field(
        description="repeated: every check after the first, whatever started it"
    )
    partner_name: str
    product_name: str
    track: Track
    cycle_number: int
    checklist: str
    checklist_sha256: str
    score: int
    expectations: str
    files: list[PackageFileView]
    removed_files: list[PackageFileView] = Field(
        description="Withdrawn files that had contradicted an item. Listed, not included"
    )
    not_compared: list[NotComparedView] | None = Field(
        description="What the package says was not compared. Null: a package from before it did"
    )
    earlier_contradictions: list[PackageEarlierView] | None = Field(
        description="Everything in this and earlier checks that spoke against an item and no longer"
        " counts. Null: a package from before it did"
    )
    points: list[PackagePointView]
    left_out_points: list[PackageLeftOutPointView] | None = Field(
        description="Null: a package from before it said so"
    )
    points_not_answered: list[PackageNotAnsweredPointView] | None = Field(
        description="Seen by the app, and the partner did not say anything about them. Null: there"
        " are none, or a package from before it said so"
    )
    questions: list[PackageQuestionView] | None = Field(
        description="Questions from Databricks, as the partner copied them in. Null: there are none"
    )
    not_real: list[PackageNotRealView] | None = Field(
        description="partner_says_not_real in the manifest. Null: the partner said it of nothing"
    )
    facts: list[PackageFactView]
    items: list[PackageItemView]
    pages: PackagePagesView | None = Field(description="Null: a package from before it had any")
    commit_sha: str | None
    app_version: str = Field(
        description="Of the app that built it. Once approved, of the one that ran then: an update"
        " changes nothing that was approved"
    )


class PackageChangeView(View):
    field: str = Field(description="A field at the top of manifest.json, by its name there")
    by_update: bool = Field(
        description="An update of the app added or dropped something in it, and no value is"
        " different, or only what hides_secret says. False: a value is different, whoever"
        " changed it"
    )
    hides_secret: bool | None = Field(
        description="All that is different: the app now hides what looks like a token in its"
        " reader's words"
    )


class PackageApprovalEndedView(View):
    """Why an approval no longer counts: the contents are others, or the outbox is. A new version
    of the app alone never ends one."""

    app_version: str = Field(description="Of the app that ran when the owner approved")
    outbox_changed: bool = Field(
        description="A send that failed may have left it in the outbox used before"
    )
    changes: list[PackageChangeView] = Field(
        description="Empty if only the outbox is another one"
    )


class PackagePageView(View):
    entry: str = Field(description="Its name inside the zip, as in the manifest")
    html: str = Field(
        description="Exactly what is in the zip: a whole page with untrusted text in it, escaped."
        " Show it only in a frame with an empty sandbox attribute"
    )


class PackageSummaryPartView(View):
    text: str
    kind: Literal["text", "name", "said", "strong"] = Field(
        description="said: untrusted, the partner's words or the name of a file. Show it so that it"
        " cannot read as the app's words. name: from the checklist or the record"
    )


class PackageSummaryLineView(View):
    parts: list[PackageSummaryPartView] = Field(description="A sentence. Empty: only the list")
    under: list[list[PackageSummaryPartView]] = Field(description="The list under it")
    fold: str | None = Field(description="The words on the fold that has the list. Null: no fold")


class PackageSummaryRowView(View):
    """One row of the summary that is on top of the first page, word for word (#508)."""

    title: str
    lines: list[PackageSummaryLineView]


class PackageView(View):
    """The package as it would be sent now."""

    state: Literal["draft", "approved", "written"]
    manifest: PackageManifestView
    manifest_sha256: str = Field(description="Approve sends this back, to approve what was shown")
    can_send: bool
    stops: list[ValidationStop]
    approval_ended: PackageApprovalEndedView | None = Field(
        description="Only for a draft that the owner approved before it changed"
    )
    seen_secrets: list[SeenSecretView] | None = Field(
        description="Places in the files that look like a password or a token. Null once sent"
    )
    pages: list[PackagePageView] | None = Field(
        description="The pages a Databricks engineer reads, in the order to read them. Null: a"
        " package from before it had any, or one whose pages this version cannot make again"
    )
    summary: list[PackageSummaryRowView] | None = Field(
        description="What a Databricks engineer reads first: the summary on the first page, from"
        " the same manifest. Null: a package whose first page has none"
    )
    approved_at: str | None
    written_at: str | None
    package_path: str | None = Field(description="As in ValidationView; null unless written")
    package_sha256: str | None = Field(description="As in ValidationView; null unless written")


class ValidationChangedView(View):
    """This validation changed, or the stream has just (re)connected: read it again."""

    validation_id: str


# --- Live event frames (shared/events.schema.json) -------------------------------------------
# Server-sent events: `event: <event>` then `data: <JSON of data>`; the `id:` line carries the
# resume cursor (Last-Event-ID). These are the Floorplan streams' frames (#220): `run_event` and
# `run_end` on GET /api/floor/runs/{run_id}/stream, `turn` on GET /api/a2ui/stream/{turn_id}.
# The run stream also declares the open-chat frames (#312: `pr_updated`, `chat_closed`,
# `worker_message`, `worker_reply`), each a codaf.events row (SSE id `<event_id>`). While a
# run's chat is open or closing its stream stays open, and `run_end` follows `chat_closed`
# (`api/floor_stream.py`). Nothing sends them until the backend keeps a chat open.


class RunEndView(View):
    """The run stream's last frame: the run will not change any more. A run whose chat is open
    or closing (#312) gets it only after ``chat_closed``."""

    run_id: str
    state: RunState | None = Field(description="null when the run no longer exists")


class PrUpdatedView(View):
    """The app pushed the chat's changes to the run's PR (#312; live frame ``pr_updated``)."""

    run_id: str
    at: str
    pr: PullRequestLink = Field(description="The PR it pushed to: pr, or a follow-up PR")
    update: UpdateSummary | None = Field(description="That update's summary")


class ChatClosedView(View):
    """The run's chat closed (#312; live frame ``chat_closed``)."""

    run_id: str
    at: str
    reason: str = Field(description="Why, in plain words: ChatView.closed_reason")


class TerminalTicketReply(View):
    """Take control (#350): a ticket for one terminal socket. Send it on that socket as
    ``{"type": "take_control", "ticket": ...}``; it works once, for that socket only."""

    ticket: str = Field(description="Secret: never put it in a URL, never log it")
    expires_at: str = Field(description="ISO 8601: unused, it is refused after this (30 s)")


# --- Open terminal (#348): the JSON text frames of WS /ws/runs/{run_id}/terminal ------------
# They arrive on the terminal's WebSocket, never on an SSE stream: pane bytes are binary frames,
# and these are its control frames (the browser sends none that reach the pane in view-only).

TerminalCloseKind = Literal[
    "closed",  # 1000: the viewer closed it
    "too_big",  # 1009: the browser sent a frame over 64 KiB
    "error",  # 1011: PartyFact failed; open it again
    "expired",  # 4401: the browser's sign-in reached its exp; reconnect
    "signed_out",  # 4403: the secure-code sign-in is missing or Omni refused it; sign in
    "not_found",  # 4404: not the owner's run
    "lagging",  # 4408: the browser fell more than 1 MiB behind; reconnect to repaint
    "no_terminal",  # 4409: the run's worker is not an Omni session PartyFact can address
    "gone",  # 4410: the run is closed or its Sandbox is gone; see its results
    "exited",  # 4411: Claude exited in the pane; a message to the worker starts it again
    "starting",  # 4425: the worker is starting or relaunching; reconnect shortly
    "busy",  # 4429: the run already has 3 viewers
    "unreachable",  # 4502: Omni did not answer; try again
]


TerminalSourceName = Literal["omni_attach", "sandbox_bridge"]


class TerminalOpenView(View):
    """The relay is attached (#348): the pane's screen follows as binary frames, then its live
    output. View-only: nothing the browser sends reaches the pane, and it never resizes it."""

    run_id: str
    mode: Literal["view"]
    source: TerminalSourceName = Field(
        description="omni_attach: Omnigent's own attach for the session; sandbox_bridge: the"
        " direct path in the Sandbox (#351), when Omni is down or the secure-code sign-in is"
        " missing (label it: pane resolved inside the Sandbox)"
    )
    closes_at: str = Field(
        description="ISO 8601: the socket closes then (4401, expired) unless closed before"
    )
    shared_sandbox: bool = Field(
        description="The run's worker shares its Sandbox with other runs' workers, who can see"
        " and type into its session"
    )


class TerminalPingView(View):
    """Sent every 25 s: no frame for a minute means the socket is dead."""

    at: str


class TerminalClosedView(View):
    """Why the terminal closed, sent just before the close frame that carries ``code``."""

    kind: TerminalCloseKind
    code: int
    reason: str = Field(description="Plain words with one next step; also the close reason")


class TerminalStateView(View):
    """Sent when what ``terminal_open`` said changes mid-stream (the re-check every 15 s): for
    now, other runs became active in the Sandbox, or stopped being. Only in view: a socket in
    control (#350) says it in ``terminal_control``."""

    mode: Literal["view"]
    source: TerminalSourceName
    shared_sandbox: bool


TerminalControlReason = Literal[
    "opened",  # the socket's first control state, right after terminal_open
    "granted",  # this socket took control (its ticket was good)
    "refused",  # take_control was refused: message says why; the socket stays in view
    "handed_back",  # the owner handed back
    "idle",  # no input for idle_drop_seconds: control dropped to view
    "shared_sandbox",  # other runs' activity changed: the notice (omni), or view (direct)
    "taken_elsewhere",  # another socket of this run took control
    "released_elsewhere",  # the other socket handed back or closed: control is free
    "turn",  # the worker's turn changed (Omnigent's reading, unconfirmed)
    "held",  # input held while the worker is mid-turn (or the held buffer is full)
    "held_sent",  # the held input was sent once the turn ended
    "held_dropped",  # the owner discarded the held input
    "confirm_interrupt",  # Ctrl-C waits for the owner's OK (the Ctrl-C guard)
    "interrupt_sent",  # the owner confirmed: one Ctrl-C was sent
    "interrupt_cancelled",  # the owner cancelled, or the confirm timed out
    "unguarded_command",  # a line typed in control starts with ! (show the warning)
    "not_sent",  # input could not reach the pane (the Sandbox is not taking input)
]


class TerminalControlView(View):
    """Take control (#350): this socket's control state, sent right after ``terminal_open`` and
    whenever it changes. The newest one is the truth (``terminal_state`` is only sent in view).

    To take control: ``POST /api/runs/{run_id}/terminal/control`` with ``socket_id`` (CSRF
    checked) mints a 30 s single-use ticket for this socket; send it on this socket as the text
    frame ``{"type": "take_control", "ticket": ...}`` (never in a URL). Other browser frames:
    ``{"type": "hand_back"}``, ``{"type": "confirm"|"cancel", "action": "interrupt"}``,
    ``{"type": "discard_held"}``; input is binary frames, one per xterm ``onData``, sent only
    in control (dropped in view). Resize is never sent to the pane: render it at its size."""

    socket_id: str = Field(description="This socket's id: the ticket POST names it")
    mode: Literal["view", "control"]
    can_take_control: bool = Field(description="A ticket for this socket would be granted now")
    blocked_reason: str | None = Field(
        description="Why not, in plain words with one next step; null when it can (or has it)"
    )
    writer: Literal["this", "other"] | None = Field(
        description="Which socket holds the run's one writer lease; null: nobody"
    )
    idle_drop_seconds: int | None = Field(
        description="In control: it drops to view after this long without input (count from"
        " the last keystroke); null in view"
    )
    shared_sandbox: bool = Field(
        description="Other runs' workers in this Sandbox could see this screen: show the notice"
        " (Don't type secrets)"
    )
    turn: Literal["busy", "idle", "asking", "unknown"] = Field(
        description="The worker's turn as Omnigent reports it, read while in control on the omni"
        " path (unconfirmed: Esc and Ctrl-C leave it idle); asking: it waits on a question or"
        " permission, so input goes through; unknown: not read (view, or the direct path)"
    )
    held_bytes: int = Field(
        description="Input held while the worker is mid-turn, sent when the turn ends; 0: none"
    )
    held_preview: str | None = Field(
        description="The held input as text (the owner's own typing, edits applied), for the"
        " banner; null when nothing is held"
    )
    pending_confirm: Literal["interrupt"] | None = Field(
        description="interrupt: a Ctrl-C waits for the owner's OK (confirm or cancel frame)"
    )
    reason: TerminalControlReason = Field(description="Why this frame was sent")
    message: str | None = Field(description="Plain words for reason, when it needs saying")


class TerminalOpenFrame(View):
    event: Literal["terminal_open"]
    data: TerminalOpenView


class TerminalPingFrame(View):
    event: Literal["terminal_ping"]
    data: TerminalPingView


class TerminalClosedFrame(View):
    event: Literal["terminal_closed"]
    data: TerminalClosedView


class TerminalStateFrame(View):
    event: Literal["terminal_state"]
    data: TerminalStateView


class TerminalControlFrame(View):
    event: Literal["terminal_control"]
    data: TerminalControlView


class RunEventFrame(View):
    event: Literal["run_event"]
    data: RunEventView


class RunEndFrame(View):
    event: Literal["run_end"]
    data: RunEndView


class TurnFrame(View):
    event: Literal["turn"]
    data: TurnView


class ApprovalFrame(View):
    event: Literal["approval"]
    data: ApprovalView


class PrUpdatedFrame(View):
    event: Literal["pr_updated"]
    data: PrUpdatedView


class ChatClosedFrame(View):
    event: Literal["chat_closed"]
    data: ChatClosedView


class WorkerMessageFrame(View):
    """A message to the worker changed state (sent, delivered, failed)."""

    event: Literal["worker_message"]
    data: WorkerMessageView


class WorkerReplyFrame(View):
    event: Literal["worker_reply"]
    data: WorkerReplyView


class ValidationChangedFrame(View):
    event: Literal["changed"]
    data: ValidationChangedView


# New frames go at the end: the compat check takes a union that gains a member at its end as
# additive (#312), and anything else as breaking
EventFrame = Annotated[
    RunEventFrame
    | RunEndFrame
    | TurnFrame
    | ApprovalFrame
    | PrUpdatedFrame
    | ChatClosedFrame
    | WorkerMessageFrame
    | WorkerReplyFrame
    | TerminalOpenFrame
    | TerminalPingFrame
    | TerminalClosedFrame
    | TerminalStateFrame
    | TerminalControlFrame
    | ValidationChangedFrame,
    Field(discriminator="event"),
]

EVENTS_SCHEMA_ID = "https://github.com/datasciencemonkey/codaf/shared/events.schema.json"


def events_json_schema() -> dict[str, Any]:
    """The JSON Schema of every live frame, as committed in ``shared/events.schema.json``."""
    schema = TypeAdapter(EventFrame).json_schema(mode="serialization")
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": EVENTS_SCHEMA_ID,
        "title": "PartyFact live event frames",
        "description": (
            "Generated from backend/codaf/api/views.py by scripts/export_openapi.py; do not edit."
            " Each frame is one server-sent event: `event: <event>`, then `data: <JSON>`;"
            " the `terminal_*` frames are JSON text frames on WS /ws/runs/{run_id}/terminal."
        ),
        **schema,
    }
