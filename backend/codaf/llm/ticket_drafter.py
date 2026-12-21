"""Grounded, schema-validated ticket drafting (#29, moved out of the retired orchestrator, #257).

One Unity Gateway call (Anthropic ``/ai-gateway/anthropic`` messages with
``output_config.format`` JSON schema) drafts ``TicketDraft[]`` for one factory, grounded in its
``allowed_paths``, open tickets and the owner's active preferences. Every draft is validated
here: a denied path (``BundleChecker.DENIED_PATH_PATTERNS``), a path outside ``allowed_paths`` or
an unknown ``depends_on`` raises ``ValueError``. Drafting never writes to GitHub.

Used by the main agent's ``draft_tickets`` tool, ``POST /api/tickets/draft`` and the Path A
``/path-a/tickets/draft`` route.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx2
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient

from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import FactoryRepo
from codaf.github.parser import TicketDraft, compute_ticket_hash, render_ticket_body
from codaf.interfaces.main_agent import DEFAULT_MAIN_AGENT_MODEL
from codaf.llm.pricing import build_gateway_request_tags, llm_trace_span, record_llm_call
from codaf.memory.preferences import PreferenceStore
from codaf.protocols import CredentialBroker
from codaf.publisher.bundle_checker import DENIED_PATH_PATTERNS, _path_matches_any

TICKET_DRAFT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["tickets"],
    "properties": {
        "tickets": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "title",
                    "goal",
                    "acceptance_criteria",
                    "declared_paths",
                    "depends_on",
                ],
                "properties": {
                    "title": {"type": "string"},
                    "goal": {"type": "string"},
                    "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
                    "declared_paths": {"type": "array", "items": {"type": "string"}},
                    "depends_on": {"type": "array", "items": {"type": "integer"}},
                },
            },
        }
    },
}


async def resolve_token(obo_token: str | None, broker: CredentialBroker | None) -> str:
    """The request's OBO token, else the broker's (secure-code) token; never neither."""
    tok = (obo_token or "").strip()
    if tok:
        return tok
    if broker is not None:
        return await broker.get_access_token()
    raise RuntimeError("No OBO token or CredentialBroker available")


class TicketDrafter:
    """Drafts grounded tickets for one factory through Unity Gateway (see module docstring)."""

    def __init__(
        self,
        *,
        conn: DbTarget,
        workspace_host: str,
        broker: CredentialBroker | None = None,
        model: str = DEFAULT_MAIN_AGENT_MODEL,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._conn = conn
        self._broker = broker
        self._base_url = f"{workspace_host.rstrip('/')}/ai-gateway/anthropic"
        self._model = model
        self._transport = transport
        self._base_client: AsyncAnthropic | None = None

    @property
    def model(self) -> str:
        """The pinned Unity Gateway model name (``CODAF_ORCHESTRATOR_MODEL``)."""
        return self._model

    def _client(self, token: str) -> AsyncAnthropic:
        """One shared httpx2 connection pool per process; the per-call api_key is the token."""
        if self._base_client is None:
            http_client = (
                DefaultAsyncHttpxClient(transport=self._transport)
                if self._transport is not None
                else DefaultAsyncHttpxClient()
            )
            self._base_client = AsyncAnthropic(
                api_key=token, base_url=self._base_url, http_client=http_client, max_retries=2
            )
        return self._base_client.with_options(api_key=token)

    async def aclose(self) -> None:
        if self._base_client is not None:
            await self._base_client.close()
            self._base_client = None

    async def draft(
        self,
        *,
        owner_user: str,
        factory_id: str,
        user_request: str,
        obo_token: str | None = None,
        repo_tree: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Draft grounded, schema-validated TicketDraft[] via Anthropic output_config.format."""
        token = await resolve_token(obo_token, self._broker)
        async with acquire_connection(self._conn) as db:
            factory = await FactoryRepo(db).get_factory(factory_id)
            pref_ctx = await PreferenceStore(db).format_prompt_context(
                owner=owner_user, factory_id=factory_id
            )
            cur = await db.execute(
                """
                SELECT issue_number, title
                FROM codaf.tickets
                WHERE factory_id = %s
                ORDER BY issue_number ASC
                """,
                (factory_id,),
            )
            open_tickets = [(int(r[0]), str(r[1])) for r in await cur.fetchall()]

        allowed_paths = (
            list(factory["config"].get("allowed_paths") or ["**"]) if factory else ["**"]
        )
        factory_intent = str(factory["config"].get("intent") or "") if factory else ""
        known_issue_nums = {n for n, _ in open_tickets}

        system_lines = [
            "You are CoDAF's structured ticket planner.",
            "Draft concrete, narrow GitHub tickets grounded strictly in the factory's "
            "allowed_paths and existing open tickets.",
            f"Allowed paths: {json.dumps(allowed_paths)}",
            "NEVER touch denied paths (.github/**, CODEOWNERS, .gitmodules, .devcontainer/**).",
        ]
        if open_tickets:
            system_lines.append(
                "Existing open tickets: "
                + ", ".join(f"#{n} ({t})" for n, t in open_tickets[:25])
            )
        if repo_tree:
            system_lines.append("Repository paths sample: " + ", ".join(repo_tree[:60]))
        if pref_ctx:
            system_lines.extend(["", pref_ctx])

        client = self._client(token)
        tags_hdr = build_gateway_request_tags(factory_id=factory_id, mode="draft_tickets")
        t0 = time.monotonic()
        with llm_trace_span(
            "codaf.draft_tickets", {"factory_id": factory_id, "model": self._model}
        ):
            msg = await client.messages.create(
                model=self._model,
                max_tokens=4096,
                thinking={"type": "adaptive"},
                output_config={
                    "effort": "high",
                    "format": {"type": "json_schema", "schema": TICKET_DRAFT_JSON_SCHEMA},
                },
                system="\n".join(system_lines),
                messages=[
                    {
                        "role": "user",
                        "content": f"Factory intent: {factory_intent}\nRequest: {user_request}",
                    }
                ],
                extra_headers={"Databricks-Ai-Gateway-Request-Tags": tags_hdr},
            )
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        usage = msg.usage
        await record_llm_call(
            self._conn,
            team_id=str(factory["team_id"]) if factory else "default",
            launched_by=owner_user,
            factory_id=factory_id,
            run_id=None,
            conversation_id=None,
            mode="draft_tickets",
            model=self._model,
            iteration=1,
            request_id=getattr(msg, "_request_id", None),
            latency_ms=elapsed_ms,
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            cache_read_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
            cache_write_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
            tool_calls=0,
            stop_reason=str(getattr(msg, "stop_reason", "") or ""),
        )

        raw_text = "\n".join(
            b.text for b in msg.content if getattr(b, "type", None) == "text"
        ).strip()
        parsed = json.loads(raw_text or '{"tickets": []}')
        raw_items = parsed.get("tickets") if isinstance(parsed, dict) else parsed

        validated: list[dict[str, Any]] = []
        for item in raw_items or []:
            declared = [
                str(p).strip() for p in (item.get("declared_paths") or []) if str(p).strip()
            ]
            for p in declared:
                if _path_matches_any(p, DENIED_PATH_PATTERNS, ci=True):
                    raise ValueError(f"Drafted ticket touches denied path: {p}")
                if not _path_matches_any(p, allowed_paths, ci=False):
                    raise ValueError(
                        f"Drafted ticket path {p!r} is outside factory allowed_paths "
                        f"{allowed_paths}"
                    )
            deps = [int(d) for d in (item.get("depends_on") or [])]
            for d in deps:
                if d <= 0 or (known_issue_nums and d not in known_issue_nums):
                    raise ValueError(
                        f"Drafted ticket references unknown depends_on issue #{d}"
                    )

            draft = TicketDraft(
                title=str(item["title"]),
                goal=str(item.get("goal") or ""),
                acceptance_criteria=[str(x) for x in item.get("acceptance_criteria") or []],
                declared_paths=declared,
                depends_on=deps,
            )
            body = render_ticket_body(draft)
            validated.append(
                {
                    "title": draft.title,
                    "body": body,
                    "body_hash": compute_ticket_hash(draft.title, body),
                    "declared_paths": draft.declared_paths,
                    "depends_on": draft.depends_on,
                }
            )
        return validated
