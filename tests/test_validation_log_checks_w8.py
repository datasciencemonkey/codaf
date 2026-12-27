"""Log checks (#376): fixed SQL, the owner's access, and one typed outcome for every ending."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import httpx
import pytest

from codaf.validation import log_checks
from codaf.validation.checklist import TRACKS, current_version, load_checklist
from codaf.validation.log_checks import (
    CHECKS,
    NOT_DECIDED,
    AuthExpired,
    NeedsGrant,
    NoRowsYet,
    PermanentFailure,
    TemporaryFailure,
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

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/2.0/sql/warehouses":
            return httpx.Response(200, json={"warehouses": self.warehouses})
        if path.startswith("/api/2.0/sql/warehouses/"):
            found = [w for w in self.warehouses if w["id"] == path.rsplit("/", 1)[1]]
            return httpx.Response(200, json=found[0]) if found else httpx.Response(404)
        if path.endswith("/cancel"):
            return httpx.Response(200, json={})
        if request.method == "GET":
            return _statement(self.polls.pop(0) if len(self.polls) > 1 else self.polls[0])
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


def test_every_sql_only_reads_system_tables_inside_the_window():
    for sql in CHECKS.values():
        assert re.match(r"(SELECT|WITH)\b", sql) and ";" not in sql
        assert not re.search(r"\b(INSERT INTO|UPDATE|DELETE|MERGE INTO|DROP|ALTER|GRANT)\b", sql)
        sources = re.findall(r"\b(?:FROM|JOIN)\s+([a-z_]+\.[a-z_.]+)", sql)
        assert sources and all(source.startswith("system.") for source in sources)
        if any("information_schema" not in source for source in sources):
            assert ":since" in sql and ":ua_like" in sql and ":ua_word" in sql


@pytest.mark.parametrize(
    ("counts", "observation"),
    [([3, 3, 0], "supports"), ([3, 2, 1], "contradicts"), ([3, 0, 0], "not_found")],
)
async def test_counts_become_an_observation_with_no_row_content(counts, observation):
    found = await Workspace({CHECKS[SQL_ITEM]: counts}).check(SQL_ITEM)
    assert found == {
        SQL_ITEM: (
            observation,
            {"query_id": "q-1", "row_count": 3, "window": WINDOW, "user_agent": "Acme_Sync"},
        )
    }


async def test_the_query_is_bound_bounded_and_sent_with_the_owners_token():
    workspace = Workspace({CHECKS[SQL_ITEM]: [1, 1, 0]})
    await workspace.check(SQL_ITEM)
    (body,) = workspace.statements()
    assert body["statement"] == CHECKS[SQL_ITEM]
    assert (body["warehouse_id"], body["row_limit"]) == (WAREHOUSE, 1000)
    values = {p["name"]: p["value"] for p in body["parameters"]}
    assert values["since"] == "2026-12-13T12:00:00+00:00"
    assert values["until"] == "2026-12-27T12:00:00+00:00"
    assert values["since_date"] == "2026-12-13"
    assert {r.headers["authorization"] for r in workspace.requests} == {"Bearer owner-token"}


async def test_a_user_agent_is_matched_literally_as_a_whole_word():
    workspace = Workspace({CHECKS[SQL_ITEM]: [1, 1, 0]})
    await workspace.check(SQL_ITEM, user_agent="Ac%me_O'Sync!")
    (body,) = workspace.statements()
    values = {p["name"]: p["value"] for p in body["parameters"]}
    assert values["ua_like"] == "%ac!%me!_o'sync!!%"
    assert "sync" not in body["statement"].lower()
    word = values["ua_word"]
    assert re.search(word, "python/3 (ac%me_o'sync!/1.2)")
    assert not re.search(word, "ac%me_o'sync!pro/1.2")


@pytest.mark.parametrize("user_agent", [None, "  "])
async def test_no_user_agent_is_asked_for_and_never_guessed(user_agent):
    workspace = Workspace()
    with pytest.raises(PermanentFailure) as raised:
        await workspace.check(SQL_ITEM, user_agent=user_agent)
    assert raised.value.code == "needs_user_agent" and not workspace.requests


async def test_items_logs_cannot_decide_are_left_out_without_a_query():
    workspace = Workspace()
    assert await workspace.check(*NOT_DECIDED) == {} and not workspace.requests


async def test_no_rows_waits_and_keeps_what_was_found():
    workspace = Workspace({CHECKS[SQL_ITEM]: [2, 2, 0]})
    with pytest.raises(NoRowsYet) as raised:
        await workspace.check(API_ITEM, SQL_ITEM)
    assert raised.value.code == "no_rows_yet"
    assert raised.value.found[SQL_ITEM][0] == "supports"
    assert raised.value.waiting == {
        API_ITEM: {"query_id": "q-1", "row_count": 0, "window": WINDOW, "user_agent": "Acme_Sync"}
    }


async def test_a_missing_permission_gives_the_exact_grant_and_keeps_what_was_found():
    workspace = Workspace(
        {CHECKS[SQL_ITEM]: [2, 2, 0], CHECKS[API_ITEM]: DENIED}, user="o`wner@example.com"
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


@pytest.mark.parametrize(
    ("answer", "error", "code"),
    [
        (httpx.Response(401), AuthExpired, "http_401"),
        (httpx.Response(403), PermanentFailure, "http_403"),
        (httpx.Response(503), TemporaryFailure, "http_503"),
        (httpx.Response(200, text="<html>"), TemporaryFailure, "unreadable_reply"),
        (_failed("[PARSE_SYNTAX_ERROR] secret"), PermanentFailure, "statement_failed"),
        (_failed("[TABLE_OR_VIEW_NOT_FOUND] x", "42P01"), PermanentFailure, "table_not_found"),
        (_failed("later", "", "TEMPORARILY_UNAVAILABLE"), TemporaryFailure, "statement_retry"),
        ({"state": "CANCELED"}, TemporaryFailure, "statement_canceled"),
    ],
)
async def test_every_other_ending_is_typed_and_keeps_what_was_found(answer, error, code):
    workspace = Workspace({CHECKS[SQL_ITEM]: [2, 2, 0], CHECKS[API_ITEM]: answer})
    with pytest.raises(error) as raised:
        await workspace.check(SQL_ITEM, API_ITEM)
    assert (raised.value.code, str(raised.value)) == (code, code)
    assert list(raised.value.found) == [SQL_ITEM]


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
    workspace = Workspace({CHECKS[SQL_ITEM]: {"state": "PENDING"}})
    workspace.polls = [{"state": "RUNNING"}, [1, 1, 0]]
    assert (await workspace.check(SQL_ITEM))[SQL_ITEM][0] == "supports"

    workspace.polls = [{"state": "RUNNING"}]
    with pytest.raises(TemporaryFailure) as raised:
        await workspace.check(SQL_ITEM)
    assert raised.value.code == "statement_timeout"
    assert workspace.requests[-1].url.path == "/api/2.0/sql/statements/q-1/cancel"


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
        {CHECKS[SQL_ITEM]: [1, 1, 0]}, [{"id": k * 16, "state": v} for k, v in states.items()]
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
    workspace = Workspace({CHECKS[SQL_ITEM]: DENIED})
    with pytest.raises(NeedsGrant):
        await workspace.check(SQL_ITEM)
    assert caplog.records
    for private in ("owner@example.com", "owner-token", "Acme_Sync"):
        assert private not in caplog.text
