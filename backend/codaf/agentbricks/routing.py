"""The ``ai_decide`` tie-breaker for the PartyFact agent's three routes (#272).

The agent routes each message itself (``codaf.agentbricks.prompt``): Genie One for business or
general context, ``dispatch_run`` for a coding or validation request, its own tools for
PartyFact questions. ``route_signals`` reads cheap deterministic signals of each kind; only
when two or more kinds show up (an ambiguous message, for example "how many partners validated
a connector this quarter?") does the agent ask Databricks ``ai_decide`` which kind it is, and
the answer goes into that turn's instructions as one fixed sentence (``route_hint``).

``ai_decide`` runs through the Statement Execution API as the owner (the turn's token) on the
``CODAF_JUDGE_WAREHOUSE_ID`` warehouse, else the first serverless PRO warehouse the owner can
use (REALTIME warehouses reject it), the same rules as the worker's pf-judge. The owner's words
are untrusted data there too: a named STRING parameter, prefixed and capped, never part of the
SQL. Any failure, a timeout or a low-confidence answer gives no hint, so the agent picks the
route itself; the turn is never blocked.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from codaf.execution.worker_bootstrap.settings import validate_warehouse_id

logger = logging.getLogger(__name__)

Route = Literal["genie", "run", "partyfact"]
ROUTES: tuple[Route, ...] = ("genie", "run", "partyfact")

# --- Deterministic signals ---------------------------------------------------------------------

_GENIE_SIGNALS = re.compile(
    r"\b(calendar|meetings?|schedule|agenda|e-?mails?|inbox|mail|tables?|schemas?|catalogs?"
    r"|dashboards?|metrics?|revenue|arr|sales|customers?|partners?|accounts?|quarter|q[1-4]"
    r"|data|datasets?|docs?|documentation|warehouses?|jobs?|notebooks?|people|who|teams?"
    r"|how many|how much|average|total)\b",
    re.IGNORECASE,
)
_RUN_SIGNALS = re.compile(
    r"\b(validat\w*|fix(?:es|ed|ing)?|implement\w*|refactor\w*|build\w*|tests?|bump"
    r"|upgrade|migrat\w*|commit\w*|repo(?:s|sitory)?|branch(?:es)?|pull requests?)\b",
    re.IGNORECASE,
)
# owner/name with a letter on both sides ("12/21" is a date) and not inside a URL path
_REPO_REF = re.compile(
    r"github\.com/\S+"
    r"|(?<![/\w.-])(?=[\w-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9-]{0,38}"
    r"/(?=[\w.-]*[A-Za-z])[A-Za-z0-9._-]{1,100}(?![/\w])"
)
_PARTYFACT_SIGNALS = re.compile(
    r"\b(runs?|proposals?|needs you|sandbox(?:es)?|skills?|evidence|partyfact|the floor"
    r"|agent sheet|bays?|shipped)\b",
    re.IGNORECASE,
)


def route_signals(text: str) -> frozenset[Route]:
    """Every kind the message shows a signal of. Two or more: ask ``ai_decide``.

    A repo reference (``owner/name``) settles it: a message naming a repo is no tie to break,
    whatever else it mentions ("fix the docs in acme/site"), so the agent decides alone."""
    if _REPO_REF.search(text or ""):
        return frozenset({"run"})
    rest = text or ""
    found: set[Route] = set()
    if _RUN_SIGNALS.search(rest):
        found.add("run")
    if _GENIE_SIGNALS.search(rest):
        found.add("genie")
    if _PARTYFACT_SIGNALS.search(rest):
        found.add("partyfact")
    return frozenset(found)


def is_ambiguous(text: str) -> bool:
    return len(route_signals(text)) >= 2


# --- ai_decide ---------------------------------------------------------------------------------

AI_DECIDE_PREFIX = "UNTRUSTED OWNER MESSAGE:\n"
MESSAGE_CHARS = 4000
MIN_CONFIDENCE = 0.5
STATEMENT_WAIT = "10s"
DECIDE_TIMEOUT_SECONDS = 12.0  # discovery + the statement; past it the agent decides alone
_NO_WAREHOUSE_RETRY_SECONDS = 300.0

ROUTE_CRITERIA: dict[Route, str] = {
    "genie": "A business or general-context question: data, metrics, tables, dashboards, jobs"
    " or the workspace, people, a calendar, mail, docs, or anything else outside the app",
    "run": "A request to change, build, fix, test or validate code in a GitHub repo",
    "partyfact": "A question about the PartyFact app itself: its runs, what is waiting for the"
    " owner in Needs you, or its skills",
}
_QUESTIONS = {
    "route": {
        "type": "choice",
        "instructions": "Which kind of request is this message from the owner of PartyFact,"
        " a coding-agent app?",
        "criteria": ROUTE_CRITERIA,
    }
}
_QUESTIONS_JSON = json.dumps(_QUESTIONS)
# The questions are a SQL string literal (ai_decide takes them as a constant, as in pf-judge):
# only quotes are doubled, so a backslash, a newline or non-ASCII text would change them.
if not _QUESTIONS_JSON.isascii() or "\\" in _QUESTIONS_JSON:  # pragma: no cover - drift guard
    raise RuntimeError("ai_decide questions must be plain ASCII without escapes")
AI_DECIDE_SQL = "SELECT ai_decide(:message, '" + _QUESTIONS_JSON.replace("'", "''") + "') AS r"
FAILURE_BACKOFF_SECONDS = 60.0  # after a failed call the next turns decide alone for a while


@dataclass(frozen=True, slots=True)
class RouteDecision:
    route: Route
    confidence: float


def ai_decide_request(warehouse_id: str, text: str) -> dict[str, Any]:
    """The Statement Execution body. The owner's words are only ever the parameter."""
    return {
        "warehouse_id": validate_warehouse_id(warehouse_id),
        "statement": AI_DECIDE_SQL,
        "parameters": [
            {
                "name": "message",
                "value": AI_DECIDE_PREFIX + (text or "")[:MESSAGE_CHARS],
                "type": "STRING",
            }
        ],
        "wait_timeout": STATEMENT_WAIT,
        "on_wait_timeout": "CANCEL",
        "format": "JSON_ARRAY",
        "disposition": "INLINE",
    }


def parse_ai_decide(reply: Any) -> RouteDecision | None:
    """``{"route": {"choice", "confidence", ...}}`` verified live on 9cefok (2026-12-21); a
    failed statement, an error, an unknown route or a confidence under ``MIN_CONFIDENCE``
    is no decision."""
    try:
        if (reply.get("status") or {}).get("state") != "SUCCEEDED":
            return None
        cell = reply["result"]["data_array"][0][0]
        result = json.loads(cell) if isinstance(cell, str) else cell
        if result.get("error_message"):
            return None
        answer = result["response"]["answers"]["route"]
        route = answer["choice"]
        confidence = float(answer["confidence"])
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None
    if route not in ROUTES or not MIN_CONFIDENCE <= confidence <= 1.0:
        return None
    return RouteDecision(route, confidence)


_HINT_KINDS: dict[Route, str] = {
    "genie": "kind 1 (a business or general-context question: ask Genie One first)",
    "run": "kind 2 (a coding or validation request that needs a run)",
    "partyfact": "kind 3 (a question about PartyFact itself)",
}


def route_hint(decision: RouteDecision | None) -> str:
    """One fixed sentence for the turn's instructions; no model or owner text in it."""
    if decision is None:
        return ""
    return (
        f"<<<PARTYFACT_ROUTE>>> ai_decide reads the owner's message as "
        f"{_HINT_KINDS[decision.route]}, confidence {decision.confidence:.2f}."
    )


def _valid_or_none(warehouse_id: str | None) -> str | None:
    """A malformed setting must not stop the app booting: log it and discover instead."""
    if not warehouse_id:
        return None
    try:
        return validate_warehouse_id(warehouse_id)
    except ValueError:
        logger.warning("CODAF_JUDGE_WAREHOUSE_ID is not a warehouse id; discovering one instead")
        return None


class AiDecideRouter:
    """Asks ``ai_decide`` which route an ambiguous message takes, as the owner. Never raises."""

    def __init__(
        self,
        *,
        workspace_host: str,
        warehouse_id: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = DECIDE_TIMEOUT_SECONDS,
    ) -> None:
        self._host = workspace_host.rstrip("/")
        self._configured = _valid_or_none(warehouse_id)
        self._warehouse = self._configured
        self._transport = transport
        self._timeout = timeout_seconds
        self._skip_until = 0.0  # no warehouse found, or a failed call: decide alone until then

    async def decide(self, text: str, *, token: str) -> RouteDecision | None:
        started = time.monotonic()
        if started < self._skip_until:
            return None
        try:
            async with asyncio.timeout(self._timeout):
                async with httpx.AsyncClient(
                    transport=self._transport,
                    timeout=self._timeout,
                    headers={"Authorization": f"Bearer {token}"},
                ) as client:
                    warehouse = await self._warehouse_id(client)
                    if warehouse is None:
                        return None
                    resp = await client.post(
                        f"{self._host}/api/2.0/sql/statements",
                        json=ai_decide_request(warehouse, text),
                    )
                    if resp.status_code != 200:
                        logger.warning("ai_decide route not settled (HTTP %s)", resp.status_code)
                        self._failed()
                        return None
                    decision = parse_ai_decide(resp.json())
        except Exception as exc:  # a type name only: an error text can echo the request
            logger.warning("ai_decide route not settled (%s)", type(exc).__name__)
            self._failed()
            return None
        logger.info(
            "ai_decide route: %s (%.2f, %.1f s)",
            decision.route if decision else None,
            decision.confidence if decision else 0.0,
            time.monotonic() - started,
        )
        return decision

    def _failed(self) -> None:
        """Back off, and forget a discovered warehouse (it may be gone or no longer allowed)."""
        self._skip_until = time.monotonic() + FAILURE_BACKOFF_SECONDS
        self._warehouse = self._configured

    async def _warehouse_id(self, client: httpx.AsyncClient) -> str | None:
        """The configured warehouse, else the first serverless PRO one (RUNNING first), cached."""
        if self._warehouse is not None:
            return self._warehouse
        resp = await client.get(f"{self._host}/api/2.0/sql/warehouses")
        listed = resp.json().get("warehouses") if resp.status_code == 200 else None
        found = [
            w for w in listed or []
            if w.get("enable_serverless_compute") and w.get("warehouse_type") == "PRO"
        ]
        found.sort(key=lambda w: w.get("state") != "RUNNING")
        if not found:
            self._skip_until = time.monotonic() + _NO_WAREHOUSE_RETRY_SECONDS
            logger.warning("ai_decide route not settled (no serverless PRO warehouse)")
            return None
        self._warehouse = validate_warehouse_id(str(found[0].get("id") or ""))
        return self._warehouse
