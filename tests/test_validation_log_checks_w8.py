"""Log checks (#376): fixed SQL, the owner's access, and one typed outcome for every ending."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime

import anyio
import httpx
import pytest

from codaf.validation import log_checks
from codaf.validation.checklist import TRACKS, current_version, load_checklist
from codaf.validation.log_checks import (
    CHECKS,
    NOT_DECIDED,
    USER_AGENT_HELP,
    AuthExpired,
    NeedsGrant,
    NoRowsYet,
    PermanentFailure,
    TemporaryFailure,
    parse_user_agent,
    run_log_check,
)

HOST = "https://workspace.example.com"
WAREHOUSE = "0123456789abcdef"
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
SQL_ITEM = "connected.telemetry.sql"
API_ITEM = "connected.telemetry.api"
WINDOW = "2026-12-13/2026-12-27"


class Workspace:
    """A fake workspace. ``answers`` maps SQL to its counts, a status dict or an HTTP response."""

    def __init__(self, answers=None, warehouses=None, user="owner@example.com"):
        self.answers = answers or {}
        self.warehouses = (
            [{"id": WAREHOUSE, "state": "RUNNING"}] if warehouses is None else warehouses
        )
        self.user = user
        self.requests: list[httpx.Request] = []
        self.polls: list = []  # what each GET of a statement answers; the last one repeats
        self.stops_after: int | None = None  # statements the warehouse answers before it stops

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/2.0/sql/warehouses":
            return httpx.Response(200, json={"warehouses": self.warehouses})
        if path.startswith("/api/2.0/sql/warehouses/"):
            found = [w for w in self.warehouses if w["id"] == path.rsplit("/", 1)[1]]
            if not found:
                return httpx.Response(404)
            stopped = self.stops_after is not None and len(self.statements()) >= self.stops_after
            return httpx.Response(200, json=found[0] | ({"state": "STOPPED"} if stopped else {}))
        if path.endswith("/cancel"):
            return httpx.Response(200, json={})
        if request.method == "GET":
            answer = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
            if isinstance(answer, BaseException):
                raise answer
            return answer if isinstance(answer, httpx.Response) else _statement(answer)
        sql = json.loads(request.content)["statement"]
        if sql == log_checks.WHO_AM_I:
            return _statement([self.user])
        answer = self.answers.get(sql, [0, 0, 0])
        return answer if isinstance(answer, httpx.Response) else _statement(answer)

    def statements(self) -> list[dict]:
        return [
            json.loads(r.content)
            for r in self.requests
            if r.method == "POST" and r.url.path == "/api/2.0/sql/statements"
        ]

    async def check(self, *items, **options):
        options = {
            "user_agent": "Acme_Sync",
            "warehouse_id": WAREHOUSE,
            "host": HOST,
            "token": "owner-token",
            "now": NOW,
            **options,
        }
        return await run_log_check(
            [{"id": i} for i in items], transport=httpx.MockTransport(self), **options
        )


def _statement(answer) -> httpx.Response:
    if isinstance(answer, dict):
        return httpx.Response(200, json={"statement_id": "q-1", "status": answer})
    return httpx.Response(
        200,
        json={
            "statement_id": "q-1",
            "status": {"state": "SUCCEEDED"},
            "result": {"data_array": [[str(value) for value in answer]]},
        },
    )


def _failed(message: str, sql_state: str = "42000", code: str = "BAD_REQUEST") -> dict:
    return {
        "state": "FAILED",
        "error": {"error_code": code, "message": message},
        "sql_state": sql_state,
    }


DENIED = _failed(
    "[INSUFFICIENT_PERMISSIONS] Insufficient privileges:\n"
    "Principal 'owner@example.com' does not have USE SCHEMA on Schema 'system.access'.",
    "42501",
)


def test_every_log_item_has_a_check_or_a_reason_it_cannot_have_one():
    log_items = {
        item.id
        for track in TRACKS
        for item in load_checklist(track, current_version(track))[0].items
        if any("log" in group for group in item.proof)
    }
    assert set(CHECKS) | set(NOT_DECIDED) == log_items
    assert not set(CHECKS) & set(NOT_DECIDED)


def test_a_partner_without_code_can_meet_every_must_pass_item():
    stuck = [
        item.id
        for track in TRACKS
        for item in load_checklist(track, current_version(track))[0].items
        for group in item.proof
        if item.must_pass and set(group) <= {"repo", "log"} and item.id not in CHECKS
    ]
    assert stuck == []


def test_every_sql_only_reads_the_system_tables_it_names_inside_the_window():
    for check in CHECKS.values():
        sql = check.sql
        assert re.match(r"(SELECT|WITH)\b", sql) and ";" not in sql
        assert not re.search(r"\b(INSERT INTO|UPDATE|DELETE|MERGE INTO|DROP|ALTER|GRANT)\b", sql)
        sources = set(re.findall(r"\b(?:FROM|JOIN)\s+([a-z_]+\.[a-z_.]+)", sql))
        assert sources and all(source.startswith("system.") for source in sources)
        assert set(check.tables) == {s for s in sources if "information_schema" not in s}
        for name in (":since", ":ua_like", ":ua_word"):
            assert (name in sql) == bool(check.tables)


@pytest.mark.parametrize(
    ("counts", "observation"),
    [([3, 3, 0], "supports"), ([3, 2, 1], "contradicts"), ([3, 0, 0], "not_found")],
)
async def test_counts_become_an_observation_with_no_row_content(counts, observation):
    found = await Workspace({CHECKS[SQL_ITEM].sql: counts}).check(SQL_ITEM)
    assert found == {
        SQL_ITEM: (
            observation,
            {"query_id": "q-1", "row_count": 3, "window": WINDOW, "user_agent": "Acme_Sync"},
        )
    }


async def test_the_query_is_bound_bounded_and_sent_with_the_owners_token():
    workspace = Workspace({CHECKS[SQL_ITEM].sql: [1, 1, 0]})
    await workspace.check(SQL_ITEM)
    (body,) = workspace.statements()
    assert body["statement"] == CHECKS[SQL_ITEM].sql
    assert (body["warehouse_id"], body["row_limit"]) == (WAREHOUSE, 1000)
    # The id comes back at once, so a statement can be cancelled as soon as it runs
    assert body["wait_timeout"] == "0s"
    values = {p["name"]: p["value"] for p in body["parameters"]}
    assert values["since"] == "2026-12-13T12:00:00+00:00"
    assert values["until"] == "2026-12-27T12:00:00+00:00"
    assert values["since_date"] == "2026-12-13"
    assert {r.headers["authorization"] for r in workspace.requests} == {"Bearer owner-token"}


async def test_a_user_agent_is_matched_literally_as_a_whole_word():
    workspace = Workspace({CHECKS[SQL_ITEM].sql: [1, 1, 0]})
    await workspace.check(SQL_ITEM, user_agent="Acme_Sync.io")
    (body,) = workspace.statements()
    values = {p["name"]: p["value"] for p in body["parameters"]}
    assert values["ua_like"] == "%acme!_sync.io%"
    assert "sync" not in body["statement"].lower()
    for sent, matches in {
        "acme_sync.io": True,
        "python/3 (acme_sync.io/1.2)": True,
        "acme_syncxio/1.2": False,
        "acme_sync.iot/1.2": False,
        "databricks-sdk-py/1 cmd/acme_sync.io": False,  # a value, not a product
        "databricks-sdk-py/1 upstream/acme_sync.io upstream-version/1.2": True,
        "databricks-sdk-py/1 not-upstream/acme_sync.io": False,
    }.items():
        assert bool(re.search(values["ua_word"], sent)) == matches, sent


@pytest.mark.parametrize("user_agent", [None, "  "])
async def test_no_user_agent_is_asked_for_and_never_guessed(user_agent):
    workspace = Workspace()
    with pytest.raises(PermanentFailure) as raised:
        await workspace.check(SQL_ITEM, user_agent=user_agent)
    assert raised.value.code == "needs_user_agent" and not workspace.statements()


async def test_items_logs_cannot_decide_are_left_out_without_a_query():
    workspace = Workspace()
    assert await workspace.check(*NOT_DECIDED) == {} and not workspace.requests


async def test_no_rows_waits_and_keeps_what_was_found():
    workspace = Workspace({CHECKS[SQL_ITEM].sql: [2, 2, 0]})
    with pytest.raises(NoRowsYet) as raised:
        await workspace.check(API_ITEM, SQL_ITEM)
    assert raised.value.code == "no_rows_yet"
    assert raised.value.found[SQL_ITEM][0] == "supports"
    assert raised.value.waiting == {
        API_ITEM: {"query_id": "q-1", "row_count": 0, "window": WINDOW, "user_agent": "Acme_Sync"}
    }


async def test_a_missing_permission_gives_the_exact_grant_and_keeps_what_was_found():
    workspace = Workspace(
        {CHECKS[SQL_ITEM].sql: [2, 2, 0], CHECKS[API_ITEM].sql: DENIED}, user="o`wner@example.com"
    )
    with pytest.raises(NeedsGrant) as raised:
        await workspace.check(API_ITEM, SQL_ITEM)
    assert raised.value.code == "needs_grant"
    assert raised.value.statement == (
        "GRANT USE CATALOG ON CATALOG system TO `o``wner@example.com`;\n"
        "GRANT USE SCHEMA ON SCHEMA system.access TO `o``wner@example.com`;\n"
        "GRANT SELECT ON TABLE system.access.audit TO `o``wner@example.com`;"
    )
    assert list(raised.value.found) == [SQL_ITEM]
    assert "example.com" not in str(raised.value)


async def test_the_grant_names_only_tables_the_refused_query_reads():
    item = "connected.genie_mcp"  # its SQL also holds system.ai.genie_one_mcp, which is a value
    with pytest.raises(NeedsGrant) as raised:
        await Workspace({CHECKS[item].sql: DENIED}).check(item)
    assert raised.value.statement == (
        "GRANT USE CATALOG ON CATALOG system TO `owner@example.com`;\n"
        "GRANT USE SCHEMA ON SCHEMA system.access TO `owner@example.com`;\n"
        "GRANT SELECT ON TABLE system.access.audit TO `owner@example.com`;"
    )


@pytest.mark.parametrize(
    ("answer", "error", "code"),
    [
        (httpx.Response(400), PermanentFailure, "http_400"),
        (httpx.Response(503), TemporaryFailure, "http_503"),
        (httpx.Response(200, text="<html>"), TemporaryFailure, "unreadable_reply"),
        (_failed("[PARSE_SYNTAX_ERROR] secret"), PermanentFailure, "statement_failed"),
        (_failed("[TABLE_OR_VIEW_NOT_FOUND] x", "42P01"), PermanentFailure, "table_not_found"),
        (_failed("later", "", "TEMPORARILY_UNAVAILABLE"), TemporaryFailure, "statement_retry"),
        ({"state": "CANCELED"}, TemporaryFailure, "statement_canceled"),
    ],
)
async def test_one_failing_item_does_not_stop_the_others(answer, error, code):
    workspace = Workspace({CHECKS[API_ITEM].sql: answer, CHECKS[SQL_ITEM].sql: [2, 2, 0]})
    with pytest.raises(error) as raised:
        await workspace.check(API_ITEM, SQL_ITEM, "connected.genie_mcp")
    assert (raised.value.code, str(raised.value)) == (code, code)
    assert raised.value.failed == {API_ITEM: code}
    assert list(raised.value.found) == [SQL_ITEM]
    assert list(raised.value.waiting) == ["connected.genie_mcp"]


async def test_a_refused_token_stops_at_once():
    workspace = Workspace({CHECKS[API_ITEM].sql: httpx.Response(401)})
    with pytest.raises(AuthExpired) as raised:
        await workspace.check(API_ITEM, SQL_ITEM)
    assert raised.value.code == "http_401" and len(workspace.statements()) == 1


async def test_a_grant_wins_then_a_retry_then_a_failure_then_the_wait():
    order = ["connected.genie_mcp", "connected.catalog.metadata", API_ITEM, SQL_ITEM]
    answers = {
        CHECKS[order[1]].sql: _failed("broken"),
        CHECKS[API_ITEM].sql: httpx.Response(503),
        CHECKS[SQL_ITEM].sql: DENIED,
    }
    for expected in (NeedsGrant, TemporaryFailure, PermanentFailure, NoRowsYet):
        with pytest.raises(expected):
            await Workspace(answers).check(*order)
        order.pop()


@pytest.mark.parametrize(
    ("problem", "code"),
    [(httpx.ReadTimeout("t"), "timeout"), (httpx.ConnectError("c"), "connection")],
)
async def test_a_cut_connection_may_work_later(problem, code, monkeypatch):
    def cut(self, request):
        raise problem

    monkeypatch.setattr(Workspace, "__call__", cut)
    with pytest.raises(TemporaryFailure) as raised:
        await Workspace().check(SQL_ITEM)
    assert raised.value.code == code


async def test_a_slow_query_is_polled_then_cancelled(monkeypatch):
    monkeypatch.setattr(log_checks, "POLL_SECONDS", 0)
    workspace = Workspace({CHECKS[SQL_ITEM].sql: {"state": "PENDING"}})
    workspace.polls = [{"state": "RUNNING"}, [1, 1, 0]]
    assert (await workspace.check(SQL_ITEM))[SQL_ITEM][0] == "supports"

    monkeypatch.setattr(log_checks, "QUERY_SECONDS", 0)
    workspace.polls = [{"state": "RUNNING"}]
    with pytest.raises(TemporaryFailure) as raised:
        await workspace.check(SQL_ITEM)
    assert raised.value.code == "statement_timeout"
    assert workspace.requests[-1].url.path == "/api/2.0/sql/statements/q-1/cancel"


async def test_a_query_nobody_waits_for_is_cancelled(monkeypatch):
    monkeypatch.setattr(log_checks, "POLL_SECONDS", 0)
    for lost in (httpx.ReadTimeout("t"), httpx.Response(401), asyncio.CancelledError()):
        workspace = Workspace({CHECKS[SQL_ITEM].sql: {"state": "RUNNING"}})
        workspace.polls = [lost]
        with pytest.raises((TemporaryFailure, AuthExpired, asyncio.CancelledError)):
            await workspace.check(SQL_ITEM)
        assert workspace.requests[-1].url.path == "/api/2.0/sql/statements/q-1/cancel"


async def _cancel_while(answer, reached: asyncio.Event, how: str) -> None:
    """Start a check, cancel it once ``reached`` is set, and expect the cancellation to surface."""

    async def check():
        await run_log_check(
            [{"id": SQL_ITEM}], user_agent="Acme_Sync", warehouse_id=WAREHOUSE, host=HOST,
            token="owner-token", transport=httpx.MockTransport(answer),  # noqa: S106
        )

    if how == "scope":
        async with anyio.create_task_group() as group:
            group.start_soon(check)
            await reached.wait()
            group.cancel_scope.cancel()
        return
    task = asyncio.create_task(check())
    await reached.wait()
    task.cancel()
    await asyncio.sleep(0.005)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("how", ["task", "scope"])
async def test_the_cancel_request_survives_the_cancellation(how, monkeypatch):
    monkeypatch.setattr(log_checks, "POLL_SECONDS", 0)
    workspace = Workspace({CHECKS[SQL_ITEM].sql: {"state": "RUNNING"}})
    workspace.polls = [{"state": "RUNNING"}]
    polling, cancelled = asyncio.Event(), asyncio.Event()

    async def answer(request):
        if request.url.path.endswith("/cancel"):
            await asyncio.sleep(0.02)  # a cancellation that got through would end it here
            cancelled.set()
        elif request.method == "GET" and "/statements/" in request.url.path:
            polling.set()
        return workspace(request)

    await _cancel_while(answer, polling, how)
    assert cancelled.is_set()


@pytest.mark.parametrize("how", ["task", "scope"])
async def test_a_statement_accepted_after_the_cancellation_is_cancelled(how):
    workspace = Workspace({CHECKS[SQL_ITEM].sql: {"state": "PENDING"}})
    submitted, cancelled = asyncio.Event(), asyncio.Event()

    async def answer(request):
        if request.url.path.endswith("/cancel"):
            cancelled.set()
        elif request.method == "POST":
            submitted.set()
            await asyncio.sleep(0.02)  # the workspace has it, the id is on its way
        return workspace(request)

    await _cancel_while(answer, submitted, how)
    assert cancelled.is_set()


async def test_a_submit_that_never_answers_does_not_hold_up_the_cancellation(monkeypatch):
    monkeypatch.setattr(log_checks, "CANCEL_GRACE_SECONDS", 0.01)
    submitted = asyncio.Event()

    async def answer(request):
        if request.method == "POST":
            submitted.set()
            await asyncio.sleep(60)
        return Workspace()(request)

    async with asyncio.timeout(5):
        await _cancel_while(answer, submitted, "task")


async def test_a_cancellation_during_the_cancel_request_is_not_lost(monkeypatch):
    monkeypatch.setattr(log_checks, "POLL_SECONDS", 0)
    monkeypatch.setattr(log_checks, "QUERY_SECONDS", 0)  # the check itself gives up first
    workspace = Workspace({CHECKS[SQL_ITEM].sql: {"state": "RUNNING"}})
    workspace.polls = [{"state": "RUNNING"}]
    cancelling = asyncio.Event()

    async def answer(request):
        if request.url.path.endswith("/cancel"):
            cancelling.set()
            await asyncio.sleep(0.01)
        return workspace(request)

    await _cancel_while(answer, cancelling, "task")


async def test_a_refused_sharing_view_offers_no_grant():
    item = "delta_sharing.recipient"
    workspace = Workspace({CHECKS[item].sql: DENIED})
    with pytest.raises(PermanentFailure) as raised:
        await workspace.check(item)
    assert raised.value.code == "permission_denied"
    workspace.answers[CHECKS[SQL_ITEM].sql] = DENIED
    with pytest.raises(NeedsGrant) as raised:
        await workspace.check(item, SQL_ITEM)
    assert raised.value.failed == {item: "permission_denied", SQL_ITEM: "needs_grant"}
    assert "information_schema" not in raised.value.statement


async def test_a_warehouse_that_stops_midway_is_not_started_again():
    workspace = Workspace({CHECKS[SQL_ITEM].sql: [1, 1, 0]})
    workspace.stops_after = 1
    with pytest.raises(TemporaryFailure) as raised:
        await workspace.check(SQL_ITEM, API_ITEM)
    assert raised.value.failed == {API_ITEM: "warehouse_not_running"}
    assert len(workspace.statements()) == 1 and list(raised.value.found) == [SQL_ITEM]


async def test_a_search_says_once_that_a_warehouse_took_its_query():
    """#502: from then on nothing is sent until the search is over."""
    told = []

    async def has_warehouse():
        told.append(len(workspace.statements()))

    workspace = Workspace(warehouses=[{"id": WAREHOUSE, "state": "STOPPED"}])
    with pytest.raises(TemporaryFailure):
        await workspace.check(SQL_ITEM, has_warehouse=has_warehouse)
    assert told == []
    workspace = Workspace({CHECKS[SQL_ITEM].sql: [1, 1, 0], CHECKS[API_ITEM].sql: [1, 1, 0]})
    await workspace.check(SQL_ITEM, API_ITEM, has_warehouse=has_warehouse)
    assert told == [1]


async def test_no_access_to_the_warehouse_says_what_to_ask_for():
    workspace = Workspace({CHECKS[SQL_ITEM].sql: httpx.Response(403)})
    with pytest.raises(NeedsGrant) as raised:
        await workspace.check(SQL_ITEM)
    assert raised.value.code == "needs_warehouse_access"
    assert "CAN USE" in raised.value.statement and WAREHOUSE in raised.value.statement


def test_only_a_partner_product_name_is_credited():
    generic, form = "generic_user_agent", "user_agent_not_partner_product"
    for text, code in {
        "": "needs_user_agent", "python-requests/2.32": generic, "Mozilla/5.0": generic,
        "Databricks Dbt": generic, "databricks_sql": generic, "x86_64": generic,
        "sql_endpoint": generic, "bundle_deploy": generic, "SPARK_CONNECT": generic,
        "Editor": form, "SQL": form, "537.36": form, "10_15_7": form, "pat": form,
        "AcmeSync/1.2": form, "Acme_/1": form, "_Sync": form, "Acme_Sync/": form,
        "Acme_Sync.": form, "Acme_Sync-/1": form, "Acme_Sync_": form,
        "Ac%me_O'Sync": form, "Acme_O'Sync": form, "Acme_" + "x" * 124: form,
        "sql_query": generic, "instance_pool": generic, "service_principal": generic,
        "x86_64-linux-gnu": generic, "linux_amd64": generic,
        "OpenJDK_64-Bit_Server_VM/17.0.9": generic, "Windows_NT": generic,
        "os_Windows_NT_10.0": generic, "Java_HotSpot(TM)": generic, "en_US": generic,
        "pt_BR.UTF-8": generic,
        "Acme_Sync/1.2 " + "x" * 2048: form,  # more than anyone sends as a User-Agent
        "Acme_Sync/1.2 Acme_Load/2.0": "user_agent_several_products",
    }.items():
        with pytest.raises(PermanentFailure) as raised:
            parse_user_agent(text)
        assert raised.value.code == code, text
        assert USER_AGENT_HELP[code]
    for text, parsed in {
        " Acme_Sync/1.2 ": ("Acme_Sync", "1.2"), "Acme_Sync": ("Acme_Sync", None),
        "Go_Daddy/v3": ("Go_Daddy", "v3"), "Python_Tools": ("Python_Tools", None),
        "Acme-Data_Sync_Pro/1.0.0-rc1": ("Acme-Data_Sync_Pro", "1.0.0-rc1"),
        "1Password_Connect": ("1Password_Connect", None),
        "HP_UX/2": ("HP_UX", "2"),  # short, but no locale
    }.items():
        assert parse_user_agent(text) == parsed


def test_a_user_agent_pasted_as_sent_gives_the_partners_product():
    sdk = "databricks-sdk-py/0.38.0 python/3.11.9 os/linux auth/oauth-m2m cmd/bundle_deploy"
    for text in (
        f"Acme_Sync/1.2 {sdk}",
        "PyDatabricksSqlConnector/3.1.0 (Acme_Sync/1.2)",
        "DatabricksJDBCDriverOSS/2.6.40 Acme_Sync/1.2",
        "Acme_Sync/1.2 (Linux; x86_64)",
        "User-Agent: Acme_Sync/1.2",
        "User-Agent:Acme_Sync/1.2",
        "Acme_Sync/1.2 (Windows_NT 10.0; en_US) OpenJDK_64-Bit_Server_VM/17 Java_HotSpot/17",
        '"Acme_Sync/1.2"',
        f"'user-agent': '{sdk} Acme_Sync/1.2',",
        f"acme_sync/1.1 Acme_Sync/1.2 {sdk}",
    ):
        product, version = parse_user_agent(text)
        assert (product.lower(), version[:2]) == ("acme_sync", "1."), text
    # The SDK sends its own upstream setting without the version
    assert parse_user_agent(f"{sdk} upstream/Acme_Sync upstream-version/1.2")[0] == "Acme_Sync"


async def test_a_refused_user_agent_runs_no_query():
    workspace = Workspace()
    with pytest.raises(PermanentFailure) as raised:
        await workspace.check(SQL_ITEM, user_agent="Editor")
    assert raised.value.failed == {SQL_ITEM: "user_agent_not_partner_product"}
    assert not workspace.statements()


async def test_a_pasted_version_finds_the_product_and_only_the_product_is_stored():
    item = "connected.telemetry.format"
    workspace = Workspace({CHECKS[item].sql: [1, 1, 0]})
    found = await workspace.check(item, user_agent="python/3 (Acme_Sync/1.2)")
    assert (found[item][0], found[item][1]["user_agent"]) == ("supports", "Acme_Sync")
    values = {p["name"]: p["value"] for p in workspace.statements()[0]["parameters"]}
    assert values["ua_like"] == "%acme!_sync%"
    assert "RLIKE :ua_form" in CHECKS[item].sql
    for sent, right in {
        "python/3 (acme_sync/1.3)": True, "acme_sync/v2": True, "acme_sync": False,
        "acme_sync/": False, "acme_syncpro/1.2": False,
    }.items():
        assert bool(re.search(values["ua_form"], sent)) == right, sent


async def test_sharing_evidence_claims_no_window_or_user_agent_and_needs_none():
    item = "delta_sharing.recipient"
    workspace = Workspace({CHECKS[item].sql: [1, 1, 0]})
    assert await workspace.check(item, user_agent=None) == {
        item: ("supports", {"query_id": "q-1", "row_count": 1})
    }


@pytest.mark.parametrize(
    ("configured", "warehouses", "error", "code"),
    [
        (None, [{"id": "b" * 16, "state": "STOPPED"}], TemporaryFailure, "no_running_warehouse"),
        (
            WAREHOUSE,
            [{"id": WAREHOUSE, "state": "STOPPED"}, {"id": "b" * 16, "state": "RUNNING"}],
            TemporaryFailure,
            "warehouse_not_running",
        ),
        (WAREHOUSE, [], PermanentFailure, "http_404"),
        ("../clusters", [], PermanentFailure, "invalid_warehouse"),
    ],
)
async def test_a_stopped_warehouse_is_never_started(configured, warehouses, error, code):
    workspace = Workspace(warehouses=warehouses)
    with pytest.raises(error) as raised:
        await workspace.check(SQL_ITEM, warehouse_id=configured)
    assert raised.value.code == code
    assert {r.method for r in workspace.requests} <= {"GET"}  # a statement would start it


async def test_without_a_configured_warehouse_the_first_running_one_is_used():
    states = {"a": "STOPPED", "b": "RUNNING", "c": "RUNNING"}
    workspace = Workspace(
        {CHECKS[SQL_ITEM].sql: [1, 1, 0]}, [{"id": k * 16, "state": v} for k, v in states.items()]
    )
    await workspace.check(SQL_ITEM, warehouse_id=None)
    assert workspace.statements()[0]["warehouse_id"] == "b" * 16


@pytest.mark.parametrize(
    ("option", "error", "code"),
    [
        ({"host": "http://workspace.example.com"}, PermanentFailure, "invalid_host"),
        ({"token": ""}, AuthExpired, "invalid_token"),
    ],
)
async def test_a_bad_host_or_token_is_refused_before_any_request(option, error, code):
    workspace = Workspace()
    with pytest.raises(error) as raised:
        await workspace.check(SQL_ITEM, **option)
    assert raised.value.code == code and not workspace.requests


async def test_nothing_about_the_owner_the_token_or_the_traffic_is_logged(caplog):
    caplog.set_level("DEBUG", logger="codaf")
    workspace = Workspace({CHECKS[SQL_ITEM].sql: DENIED})
    with pytest.raises(NeedsGrant):
        await workspace.check(SQL_ITEM)
    assert caplog.records
    for private in ("owner@example.com", "owner-token", "Acme_Sync"):
        assert private not in caplog.text


async def test_the_user_agent_is_read_once_for_the_whole_run(monkeypatch):
    read = []
    monkeypatch.setattr(
        log_checks, "parse_user_agent", lambda text: read.append(text) or ("Acme_Sync", None)
    )
    await Workspace({CHECKS[i].sql: [1, 1, 0] for i in (SQL_ITEM, API_ITEM)}).check(
        SQL_ITEM, API_ITEM
    )
    assert read == ["Acme_Sync"]
