"""Checks the partner product's traffic in the Databricks system tables (#376).

``run_log_check`` runs one fixed, read-only query per checklist item, with the owner's token on a
warehouse that is already running, and says whether the logs support or contradict the item. The
SQL is only the constants in ``CHECKS``: nothing here takes SQL from a model or a caller, and the
partner's User-Agent is always a bound parameter.

Every query returns one row of three counts: rows that bear on the item, rows that support it and
rows that contradict it. So no row content ever reaches the app. Errors carry a safe code and never
the workspace's message, which can name a person.

Logs show what the product did, not what it never does. So an item is only checked when its rows
can show what the checklist asks to see; ``NOT_DECIDED`` lists the others with the reason.

The error names and codes match ``validation/gateway.py`` (#383), so a caller can treat both alike.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Coroutine, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

logger = logging.getLogger(__name__)

WINDOW = timedelta(days=14)
MAX_ROWS = 1000
# Then the statement is cancelled. A 14-day scan of a very busy account's audit log took 67 seconds.
QUERY_SECONDS = 120.0
CANCEL_GRACE_SECONDS = 5.0  # how long a cancelled task waits for a request it must not drop
POLL_SECONDS = 1.0
HTTP_TIMEOUT_SECONDS = 15.0

Evidence = dict[str, Any]
Found = dict[str, tuple[str, Evidence]]


class LogCheckError(RuntimeError):
    """A check that did not finish. ``code`` is safe to store and show.

    ``found`` holds the answers of the items that did finish, ``waiting`` the evidence of those
    with no rows yet, and ``failed`` the code of each one that could not be checked.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
        self.found: Found = {}
        self.waiting: dict[str, Evidence] = {}
        self.failed: dict[str, str] = {}


class AuthExpired(LogCheckError):
    """The owner's token was refused (401)."""


class TemporaryFailure(LogCheckError):
    """Rate limit, server error, timeout or no running warehouse: it may work later."""


class PermanentFailure(LogCheckError):
    """The same call will fail again."""


class NeedsGrant(LogCheckError):
    """The owner lacks a permission. ``statement`` is what to ask an admin for.

    ``needs_grant``: the exact GRANT statements for the system tables. It names the owner, so show
    it to them and never log it. ``needs_warehouse_access``: a sentence, because that permission is
    not granted with SQL.
    """

    def __init__(self, statement: str, code: str = "needs_grant") -> None:
        super().__init__(code)
        self.statement = statement


class NoRowsYet(LogCheckError):
    """The items in ``waiting`` have no rows yet. Logs arrive late, so check again later.

    Store their evidence with ``not_found`` if you stop waiting.
    """


class _Denied(Exception):
    """The statement failed for a missing privilege."""


@dataclass(frozen=True, slots=True)
class Check:
    """One item's query, and the system tables it needs a grant for.

    A check with no tables reads only ``information_schema``, which needs no grant, shows what
    exists now, and does not look for the User-Agent.
    """

    sql: str
    tables: tuple[str, ...] = ()


# --- The SQL -------------------------------------------------------------------------------------
# Each query returns (rows, supports, contradicts). ``rows`` counts only rows that bear on the item,
# so 0 means "wait for the logs". Columns were checked against the public system table reference and
# a live DESCRIBE on 2026-12-27.


def _labelled(column: str) -> str:
    """Rows whose ``column`` names the product: LIKE finds it, the pattern makes it a whole word."""
    return f"lower({column}) LIKE :ua_like ESCAPE '!' AND lower({column}) RLIKE :ua_word"


# client_application holds the product part of the User-Agent, which Query History shows as Source.
_QUERIES = (
    "FROM system.query.history q WHERE q.start_time >= :since AND q.start_time < :until AND "
    + _labelled("q.client_application")
)
_EVENTS = (
    "FROM system.access.audit WHERE event_date >= :since_date AND event_time >= :since "
    "AND event_time < :until AND " + _labelled("user_agent")
)
_LINEAGE = (
    "FROM system.access.table_lineage l JOIN (SELECT q.workspace_id, q.statement_id "
    f"{_QUERIES}) h ON h.statement_id = l.statement_id AND h.workspace_id = l.workspace_id "
    "WHERE l.event_date >= :since_date"
)


def _seen(rows: str) -> str:
    """Supported as soon as ``rows`` has any."""
    # S608 here and below: every part is a constant of this module; values are bound parameters.
    return f"SELECT count(*), count(*), 0 FROM (SELECT 1 {rows} LIMIT {MAX_ROWS})"  # noqa: S608


# Signing in is left out: a SQL driver does that too, so it does not show an API call.
_API_CALLS = _seen(f"{_EVENTS} AND service_name <> 'accounts'")

# Lineage only records Unity Catalog objects, by their three-part name.
_UNITY_CATALOG = _seen(
    f"{_LINEAGE} AND coalesce(l.target_table_catalog, l.source_table_catalog) <> 'system'"
)

# An external table alone is no contradiction: the customer may have chosen it.
_MANAGED_TABLES = (
    "SELECT count(*), count_if(t.table_type = 'MANAGED'), 0 FROM "  # noqa: S608
    "(SELECT DISTINCT l.target_table_catalog AS c, l.target_table_schema AS s, "
    f"l.target_table_name AS n {_LINEAGE} AND l.target_type = 'TABLE' LIMIT {MAX_ROWS}) w "
    "JOIN system.information_schema.tables t "
    "ON t.table_catalog = w.c AND t.table_schema = w.s AND t.table_name = w.n "
    "WHERE t.table_type IN ('MANAGED', 'EXTERNAL')"
)

# The full string: query history drops the version. A value without one is not in the required form.
_USER_AGENT_FORM = (
    "SELECT count(*), count_if(formed), 0 FROM (SELECT "  # noqa: S608
    f"lower(user_agent) RLIKE :ua_form AS formed {_EVENTS} ORDER BY formed DESC LIMIT {MAX_ROWS})"
)

# A few one-row INSERTs can be bookkeeping. This many in one hour is loading row by row.
ROW_BY_ROW_PER_HOUR = 100
_BULK_LOADS = (
    "WITH loads AS (SELECT date_trunc('HOUR', q.start_time) AS hour, "  # noqa: S608
    r"count_if(q.statement_type = 'COPY' OR lower(q.statement_text) RLIKE r'^\s*copy\s+into\s' "
    r"OR lower(q.statement_text) RLIKE r'\b(read_files|cloud_files|read_kafka|read_kinesis)\s*\(') "
    "AS bulk, count_if(q.statement_type = 'INSERT' AND q.written_rows = 1 "
    r"AND lower(q.statement_text) RLIKE r'\bvalues\b') AS single "
    f"{_QUERIES} AND q.execution_status = 'FINISHED' "
    "AND q.statement_type IN ('COPY', 'INSERT', 'MERGE', 'CREATE', 'REPLACE', 'OTHER') "
    "GROUP BY 1) SELECT coalesce(sum(bulk + single), 0), coalesce(sum(bulk), 0), "
    f"coalesce(sum(CASE WHEN single >= {ROW_BY_ROW_PER_HOUR} THEN single END), 0) FROM loads"
)

# The Genie One MCP goes through Unity Gateway; one Genie Agent's MCP is a managed MCP server.
_GENIE_MCP = _seen(
    f"{_EVENTS} AND response.status_code = 200 AND ("
    "(service_name = 'mcpService' AND action_name = 'mcpCall' "
    "AND request_params['json_rpc_method'] = 'tools/call' "
    "AND request_params['fully_qualified_name'] = 'system.ai.genie_one_mcp') OR "
    "(service_name = 'managedMcp' AND action_name = 'mcpRequest' "
    "AND request_params['mcp_method'] = 'TOOLS_CALL' AND request_params['server_type'] = 'GENIE'))"
)

_TRANSFORMS = _seen(
    f"{_LINEAGE} AND l.source_table_full_name IS NOT NULL AND l.target_table_full_name IS NOT NULL "
    "AND l.source_table_full_name <> l.target_table_full_name"
)

# Starting a job and reading its output must both be seen.
_JOB_RUNS = (
    "SELECT if(started > 0 AND followed > 0, started + followed, 0), "  # noqa: S608
    "if(started > 0 AND followed > 0, started + followed, 0), 0 FROM (SELECT "
    "count_if(action_name IN ('runNow', 'submitRun')) AS started, "
    f"count_if(action_name = 'getRunOutput') AS followed {_EVENTS} "
    "AND service_name = 'jobs' AND response.status_code = 200)"
)

_METADATA = _seen(
    f"{_QUERIES} AND (q.statement_type IN ('SHOW', 'DESCRIBE') "
    "OR lower(q.statement_text) LIKE '%information_schema%')"
)

# The guide's own tag: on the product's queries, or on the bill of a warehouse they ran on.
_TENANT = "['databricks_partner_tenant_id'] <> ''"
_COST_TAGS = (
    "WITH used AS (SELECT q.compute.warehouse_id AS warehouse_id, q.query_tags "  # noqa: S608
    f"{_QUERIES}) SELECT count(*), count(*), 0 FROM ("
    f"SELECT 1 FROM used WHERE query_tags{_TENANT} UNION ALL "
    "SELECT 1 FROM system.billing.usage u WHERE u.usage_date >= :since_date "
    f"AND u.custom_tags{_TENANT} "
    f"AND u.usage_metadata.warehouse_id IN (SELECT warehouse_id FROM used) LIMIT {MAX_ROWS})"
)

# OpenSharing is set up by a person, not by the product, so these four look for the names and the
# recipient that the validation page prescribes, not for the User-Agent. They read what exists now.
# https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation
_SHARE = r"lower(share_name) LIKE '%!_databricks!_validation!_share' ESCAPE '!'"
_RECIPIENT = (
    "data_recipient_global_metastore_id = 'aws:us-west-2:63ebf222-f5ee-4748-a349-9880b2aa3518'"
)
_SHARE_PRIVILEGES = (
    "WITH held AS (SELECT privilege_type FROM system.information_schema.metastore_privileges "  # noqa: S608
    "WHERE privilege_type IN ('CREATE_SHARE', 'CREATE_RECIPIENT') "
    "AND (grantee = current_user() OR is_account_group_member(grantee)) "
    "UNION SELECT 'CREATE_SHARE' FROM system.information_schema.shares "
    "WHERE created_by = current_user() "
    "UNION SELECT 'CREATE_RECIPIENT' FROM system.information_schema.recipients "
    "WHERE created_by = current_user()) SELECT count(*), if(count(*) = 2, 2, 0), 0 FROM held"
)
_SHARED_TABLES = _seen(f"FROM system.information_schema.table_share_usage WHERE {_SHARE}")
_VALIDATION_RECIPIENT = _seen(f"FROM system.information_schema.recipients WHERE {_RECIPIENT}")
_SHARE_GRANT = (
    "SELECT count(*), count_if(p.privilege_type = 'SELECT'), "  # noqa: S608
    "count_if(p.privilege_type <> 'SELECT') "
    "FROM system.information_schema.share_recipient_privileges p "
    "JOIN system.information_schema.recipients r ON r.recipient_name = p.recipient_name "
    f"WHERE {_SHARE} AND r.{_RECIPIENT}"
)

_AUDIT = "system.access.audit"
_LINEAGE_TABLE = "system.access.table_lineage"
_HISTORY = "system.query.history"

CHECKS: Mapping[str, Check] = {
    "connected.telemetry.sql": Check(_seen(_QUERIES), (_HISTORY,)),
    "connected.telemetry.api": Check(_API_CALLS, (_AUDIT,)),
    "connected.telemetry.format": Check(_USER_AGENT_FORM, (_AUDIT,)),
    "connected.uc.namespace": Check(_UNITY_CATALOG, (_LINEAGE_TABLE, _HISTORY)),
    "connected.uc.managed_tables": Check(_MANAGED_TABLES, (_LINEAGE_TABLE, _HISTORY)),
    "connected.ingest.bulk": Check(_BULK_LOADS, (_HISTORY,)),
    "connected.genie_mcp": Check(_GENIE_MCP, (_AUDIT,)),
    "connected.transform.in_place": Check(_TRANSFORMS, (_LINEAGE_TABLE, _HISTORY)),
    "connected.orchestrate.api": Check(_JOB_RUNS, (_AUDIT,)),
    "connected.catalog.metadata": Check(_METADATA, (_HISTORY,)),
    "built_on.cost_tags": Check(_COST_TAGS, (_HISTORY, "system.billing.usage")),
    "built_on.genie_mcp": Check(_GENIE_MCP, (_AUDIT,)),
    "delta_sharing.privileges": Check(_SHARE_PRIVILEGES),
    "delta_sharing.test_share": Check(_SHARED_TABLES),
    "delta_sharing.recipient": Check(_VALIDATION_RECIPIENT),
    "delta_sharing.grant": Check(_SHARE_GRANT),
}

# Items whose proof names logs although no system table can answer them.
NOT_DECIDED: Mapping[str, str] = {
    "connected.telemetry.lakebase": "Postgres connections and their application name are not in "
    "any system table.",
    "connected.telemetry.embedded": "A log does not show which requests came through a host "
    "platform.",
    "connected.public_apis": "Calls to APIs that are not documented are not marked, or not logged.",
    "connected.iceberg.catalog": "The Iceberg REST Catalog events do not carry the caller's "
    "User-Agent.",
    "connected.bi.python": "No event tells the Command Execution API from a notebook command.",
    "connected.reverse_etl.warehouse": "A log cannot show that the product recommends serverless.",
    "connected.observability.system_tables": "A log cannot tell a data quality check from any "
    "other query.",
    "built_on.unity_catalog": "A log does not show which data is production data, or data kept "
    "outside Unity Catalog.",
    "built_on.auth.no_pat": "The sign-in types that would show a personal access token are not "
    "documented, and no sign-in seen is no proof.",
    "built_on.consumption_split": "A log does not show which use is the partner's own.",
    "mcpm.connection": "A log does not show which connection is the partner's server.",
}

WHO_AM_I = "SELECT current_user()"

# --- Running it ----------------------------------------------------------------------------------

_STATEMENTS = "/api/2.0/sql/statements"
_WAREHOUSE_ID = re.compile(r"[A-Za-z0-9]{1,64}")
# partner_product: a letter on each side of an underscore. Anything else can be a word that other
# traffic carries too, such as "Editor" or "10_15_7", and would credit the product with it.
_PRODUCT = (
    r"(?=[A-Za-z0-9])[A-Za-z0-9.-]*[A-Za-z][A-Za-z0-9.-]*_"
    r"[A-Za-z0-9._-]*[A-Za-z](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
)
_USER_AGENT = re.compile(rf"({_PRODUCT})(?:/([A-Za-z0-9][A-Za-z0-9.+_-]*))?")
MAX_PRODUCT_CHARS = 128
MAX_PASTED_CHARS = 2048
_HEADER_NAME = re.compile(r"[\"'`]?user-agent[\"'`]?\s*[:=]", re.IGNORECASE)
_UPSTREAM = "upstream/"  # how the Databricks SDKs send a product set through their environment
# Second layer: what browsers, languages, drivers and Databricks tools send on their own.
_GENERIC_USER_AGENT = re.compile(
    r"(databricks|pydatabricks|mozilla|applewebkit|khtml|gecko|chrome|chromium|safari|firefox|"
    r"python|pip|urllib3?|aiohttp|httpx|requests|curl|wget|java|jdbc|odbc|okhttp|"
    r"apache-httpclient|armeria|go|go-http-client|node|node-fetch|nodejs|axios|undici|ruby|php|"
    r"dotnet|postman|postmanruntime|simba|spark|pyspark|dbt|terraform|mlflow)([^a-z0-9_][^_]*)?|"
    r"(py)?databricks.*|python_(requests|httpx|urllib3?)|(local_)?spark_connect|"
    r"x86_64(-.*)?|[a-z0-9_]+_(x86_64|amd64|arm64|aarch64)|bundle_[a-z_]+|"
    r"sql_(endpoint|warehouse|connector|editor|query)|instance_pool|service_principal|"
    r"openjdk_.*|java_hotspot.*|.*windows_nt.*|"
    # A locale, such as en_US. By language, because a partner's two names can be this short too
    r"(ar|cs|da|de|el|en|es|fi|fr|he|hi|hu|id|it|ja|ko|nb|nl|no|pl|pt|ro|ru|sv|th|tr|uk|vi|zh)"
    r"_[a-z]{2}([.@].*)?"
)
_RETRY_CODES = {
    "ABORTED",
    "DEADLINE_EXCEEDED",
    "INTERNAL_ERROR",
    "IO_ERROR",
    "RESOURCE_EXHAUSTED",
    "SERVICE_UNDER_MAINTENANCE",
    "TEMPORARILY_UNAVAILABLE",
    "WORKSPACE_TEMPORARILY_UNAVAILABLE",
}


# What to tell the partner for each code of ``parse_user_agent``.
USER_AGENT_HELP: Mapping[str, str] = {
    "needs_user_agent": "Paste the User-Agent your product sends to Databricks.",
    "generic_user_agent": "This is what a driver or tool sends for everyone. Paste the one that "
    "names your product, such as Acme_Sync/1.2.",
    "user_agent_not_partner_product": "The User-Agent must name your company and your product with "
    "an underscore between them, then the version, such as Acme_Sync/1.2.",
    "user_agent_several_products": "This names more than one product. Paste only yours, such as "
    "Acme_Sync/1.2.",
}


def parse_user_agent(text: str | None) -> tuple[str, str | None]:
    """The partner's product and version in a User-Agent pasted as the product sends it.

    ``Acme_Sync/1.2`` and ``PyDatabricksSqlConnector/3.1.0 (Acme_Sync/1.2)`` both give
    ``("Acme_Sync", "1.2")``. Store the product only: query history drops the version, and a new
    release changes it. Raises ``PermanentFailure`` with a code of ``USER_AGENT_HELP``.
    """
    text = (text or "")[: MAX_PASTED_CHARS + 1].strip(" \t\r\n\"'`,;")
    if header := _HEADER_NAME.match(text):
        text = text[header.end() :].strip(" \t\r\n\"'`,;")
    if not text:
        raise PermanentFailure("needs_user_agent")
    if len(text) > MAX_PASTED_CHARS:
        raise PermanentFailure("user_agent_not_partner_product")
    words = [word.removeprefix(_UPSTREAM) for word in re.split(r"[\s();,]+", text) if word]
    named = [
        match
        for word in words
        if len(word) <= 2 * MAX_PRODUCT_CHARS
        and not _GENERIC_USER_AGENT.fullmatch(word.lower())
        and (match := _USER_AGENT.fullmatch(word))
        and len(match[1]) <= MAX_PRODUCT_CHARS
    ]
    if not named:
        if words and _GENERIC_USER_AGENT.fullmatch(words[0].lower()):
            raise PermanentFailure("generic_user_agent")
        raise PermanentFailure("user_agent_not_partner_product")
    if len({match[1].lower() for match in named}) > 1:
        raise PermanentFailure("user_agent_several_products")
    return named[0][1], named[0][2]


async def run_log_check(
    items: Iterable[Mapping[str, Any]],
    *,
    user_agent: str | None,
    warehouse_id: str | None,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
    now: datetime | None = None,
) -> Found:
    """``{item id: (observation, evidence)}`` for every item in ``items`` that logs can decide.

    Every item is tried, and only a refused token stops the rest. If any item could not be answered
    one ``LogCheckError`` is raised at the end, carrying what every item came to. When several
    things went wrong the first of these wins: ``NeedsGrant`` (a person has to act),
    ``TemporaryFailure`` (a retry may settle more), ``PermanentFailure``, ``NoRowsYet``.

    ``now`` must carry a time zone.
    """
    checks = {item["id"]: CHECKS[item["id"]] for item in items if item["id"] in CHECKS}
    if not checks:
        return {}
    _check_access(host, token)
    until = (now or datetime.now(UTC)).astimezone(UTC)
    since = until - WINDOW

    found: Found = {}
    waiting: dict[str, Evidence] = {}
    errors: dict[str, LogCheckError] = {}
    denied: set[str] = set()
    async with httpx.AsyncClient(
        transport=transport,
        timeout=HTTP_TIMEOUT_SECONDS,
        base_url=host.rstrip("/"),
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        try:
            warehouse = await _warehouse(client, warehouse_id)
            for item_id, check in checks.items():
                try:
                    product, parameters = "", []
                    if check.tables:
                        product, _ = parse_user_agent(user_agent)
                        parameters = _parameters(product, since, until)
                    query_id, row = await _run(client, warehouse, check.sql, parameters)
                    rows, supports, contradicts = _counts(row)
                except _Denied:
                    # No GRANT covers information_schema, which everyone may read
                    denied.update(check.tables)
                    errors[item_id] = (
                        NeedsGrant("") if check.tables else PermanentFailure("permission_denied")
                    )
                    continue
                except AuthExpired:
                    raise
                except LogCheckError as error:
                    errors[item_id] = error
                    continue
                evidence: Evidence = {"query_id": query_id, "row_count": rows}
                if check.tables:
                    evidence["window"] = f"{since.date()}/{until.date()}"
                    evidence["user_agent"] = product
                if not rows:
                    waiting[item_id] = evidence
                elif contradicts:
                    found[item_id] = ("contradicts", evidence)
                else:
                    found[item_id] = ("supports" if supports else "not_found", evidence)
            for kind in (NeedsGrant, TemporaryFailure, PermanentFailure):
                for error in errors.values():
                    if isinstance(error, NeedsGrant) and not error.statement:
                        error = NeedsGrant(await _grant(client, warehouse, denied))
                    if isinstance(error, kind):
                        raise error
            if waiting:
                raise NoRowsYet("no_rows_yet")
        except LogCheckError as error:
            error.found, error.waiting = found, waiting
            error.failed = {item_id: e.code for item_id, e in errors.items()}
            raise
    return found


def _check_access(host: str, token: str) -> None:
    try:
        url = httpx.URL(host)
    except (httpx.InvalidURL, TypeError):
        raise PermanentFailure("invalid_host") from None
    if url.scheme != "https" or not url.host:
        raise PermanentFailure("invalid_host")
    if not token or not token.isascii() or not token.isprintable() or " " in token:
        raise AuthExpired("invalid_token")


def _parameters(product: str, since: datetime, until: datetime) -> list[dict[str, str]]:
    name = product.lower()
    like = re.sub(r"([!%_])", r"!\1", name)
    # Whole word, so Acme_Sync does not take credit for Acme_SyncPro. A version follows a "/", but
    # a word after one is a value, as in "cmd/bundle_deploy". Only "upstream/" names a product.
    start = f"(^|[^a-z0-9._/-])({_UPSTREAM})?{re.escape(name)}"
    word = f"{start}($|[^a-z0-9._-])"
    form = f"{start}/v?[0-9]"
    return [
        {"name": "ua_like", "value": f"%{like}%", "type": "STRING"},
        {"name": "ua_word", "value": word, "type": "STRING"},
        {"name": "ua_form", "value": form, "type": "STRING"},
        {"name": "since", "value": since.isoformat(), "type": "TIMESTAMP"},
        {"name": "until", "value": until.isoformat(), "type": "TIMESTAMP"},
        {"name": "since_date", "value": since.date().isoformat(), "type": "DATE"},
    ]


async def _warehouse(client: httpx.AsyncClient, configured: str | None) -> str:
    """The configured warehouse, else the first running one the owner can use."""
    if configured:
        if not _WAREHOUSE_ID.fullmatch(configured):
            raise PermanentFailure("invalid_warehouse")
        return configured
    listed = (await _request(client, "GET", "/api/2.0/sql/warehouses")).get("warehouses")
    for warehouse in listed or []:
        if warehouse.get("state") == "RUNNING":
            return str(warehouse["id"])
    raise TemporaryFailure("no_running_warehouse")


async def _run(
    client: httpx.AsyncClient, warehouse: str, sql: str, parameters: list[dict[str, str]]
) -> tuple[str, list[Any]]:
    """The statement's id and its first row."""
    try:
        # A statement sent to a stopped warehouse starts it, so its state is read every time.
        found = await _request(client, "GET", f"/api/2.0/sql/warehouses/{warehouse}")
        if found.get("state") != "RUNNING":
            raise TemporaryFailure("warehouse_not_running")
        reply = await _submit(
            client,
            {
                "warehouse_id": warehouse,
                "statement": sql,
                "parameters": parameters,
                "row_limit": MAX_ROWS,
                "wait_timeout": "0s",  # answers with the id at once, so it can be cancelled
                "format": "JSON_ARRAY",
                "disposition": "INLINE",
            },
        )
    except PermanentFailure as error:
        if error.code != "http_403":
            raise
        raise NeedsGrant(
            f"Ask a workspace admin for the CAN USE permission on SQL warehouse {warehouse}.",
            "needs_warehouse_access",
        ) from None
    query_id = str(reply.get("statement_id"))
    path = f"{_STATEMENTS}/{query_id}"
    try:
        deadline = time.monotonic() + QUERY_SECONDS
        while _state(reply) in ("PENDING", "RUNNING"):
            await asyncio.sleep(POLL_SECONDS)
            reply = await _request(client, "GET", path)
            if time.monotonic() >= deadline and _state(reply) in ("PENDING", "RUNNING"):
                raise TemporaryFailure("statement_timeout")
    except BaseException:  # the task being cancelled included: nobody will read the answer
        await _cancel(client, path)
        raise
    state = _state(reply)
    logger.info("log check statement: state=%s", state)
    if state == "FAILED":
        _raise_failed(reply["status"])
    if state != "SUCCEEDED":
        raise TemporaryFailure("statement_canceled")
    try:
        return query_id, reply["result"]["data_array"][0]
    except (LookupError, TypeError):
        raise TemporaryFailure("unreadable_reply") from None


async def _outlive(
    request: Coroutine[Any, Any, dict[str, Any]],
) -> tuple[asyncio.Task[dict[str, Any]], asyncio.CancelledError | None]:
    """Let ``request`` finish even if this task is cancelled, and return that cancellation.

    It runs in its own task, which neither ``Task.cancel`` nor an anyio scope reaches. Once this
    task is cancelled it gets ``CANCEL_GRACE_SECONDS`` more.
    """
    task = asyncio.create_task(request)
    cancelled: asyncio.CancelledError | None = None
    deadline = 0.0
    while not task.done():
        left = max(0.0, deadline - time.monotonic()) if cancelled else None
        if left == 0:
            task.cancel()
            break
        try:
            await asyncio.wait({task}, timeout=left)
        except asyncio.CancelledError as error:
            if cancelled is None:
                deadline = time.monotonic() + CANCEL_GRACE_SECONDS
            cancelled = error
    return task, cancelled


async def _submit(client: httpx.AsyncClient, body: dict[str, Any]) -> dict[str, Any]:
    """Start the statement. If this task is cancelled meanwhile, stop what was accepted."""
    task, cancelled = await _outlive(_request(client, "POST", _STATEMENTS, body))
    if cancelled is None:
        return task.result()
    if task.done() and task.exception() is None:
        await _cancel(client, f"{_STATEMENTS}/{task.result().get('statement_id')}")
    raise cancelled


async def _cancel(client: httpx.AsyncClient, path: str) -> None:
    """Stop the statement, best effort, even while this task is itself being cancelled."""
    task, cancelled = await _outlive(_request(client, "POST", f"{path}/cancel"))
    if task.done():
        task.exception()  # read it, so asyncio does not report it
    if cancelled:
        raise cancelled


def _state(reply: dict[str, Any]) -> str:
    status = reply.get("status")
    return str(status.get("state")) if isinstance(status, dict) else ""


def _raise_failed(status: dict[str, Any]) -> None:
    error = status.get("error") or {}
    message, sql_state = str(error.get("message")), status.get("sql_state")
    if sql_state == "42501" or re.search("INSUFFICIENT_PERMISSIONS|PERMISSION_DENIED", message):
        raise _Denied
    if sql_state == "42P01" or "TABLE_OR_VIEW_NOT_FOUND" in message:
        raise PermanentFailure("table_not_found")
    if error.get("error_code") in _RETRY_CODES:
        raise TemporaryFailure("statement_retry")
    raise PermanentFailure("statement_failed")


def _counts(row: list[Any]) -> tuple[int, int, int]:
    try:
        rows, supports, contradicts = (int(value) for value in row)
    except (TypeError, ValueError):
        raise TemporaryFailure("unreadable_reply") from None
    return rows, supports, contradicts


async def _grant(client: httpx.AsyncClient, warehouse: str, denied: set[str]) -> str:
    """Everything the refused queries need, so the owner has to ask an admin only once."""
    tables = sorted(denied)
    try:
        _, row = await _run(client, warehouse, WHO_AM_I, [])
    except _Denied:
        raise PermanentFailure("permission_denied") from None
    who = "`" + str(row[0]).replace("`", "``") + "`"
    schemas = sorted({table.rpartition(".")[0] for table in tables})
    return "\n".join(
        [
            f"GRANT USE CATALOG ON CATALOG system TO {who};",
            *(f"GRANT USE SCHEMA ON SCHEMA {schema} TO {who};" for schema in schemas),
            *(f"GRANT SELECT ON TABLE {table} TO {who};" for table in tables),
        ]
    )


async def _request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The JSON object a call returns. Raised ``from None``: httpx errors can quote a header."""
    try:
        response = await client.request(method, path, json=body)
    except httpx.TimeoutException:
        raise TemporaryFailure("timeout") from None
    except httpx.TransportError:
        raise TemporaryFailure("connection") from None
    except httpx.HTTPError:
        raise TemporaryFailure("unreadable_reply") from None
    status = response.status_code
    if status != 200:
        code = f"http_{status}"
        if status == 401:
            raise AuthExpired(code)
        if status in (408, 429) or status >= 500:
            raise TemporaryFailure(code)
        raise PermanentFailure(code)
    try:
        data = response.json()
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise TemporaryFailure("unreadable_reply")
    return data
