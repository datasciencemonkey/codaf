"""In-app CoDAF Orchestrator using official Anthropic Python SDK Tool Runner (Issue #29).

Uses AsyncAnthropic + @beta_async_tool + client.beta.messages.tool_runner targeting Databricks
Unity Gateway's native `anthropic/v1/messages` endpoint with `claude-opus-5-5`, adaptive thinking,
automatic prompt caching, and strictly bounded read-only/drafting tools (ZERO Bash/Edit/FS tools).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import anthropic
import httpx2
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient, beta_async_tool

from codaf.a2ui.engine import A2UIEngine
from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import FactoryRepo
from codaf.genie.client import GenieOneClient
from codaf.memory.preferences import PreferenceStore
from codaf.protocols import CredentialBroker

DEFAULT_ORCHESTRATOR_MODEL = "claude-opus-5-5"
BOUNDED_TOOL_NAMES: frozenset[str] = frozenset(
    {"list_factories", "query_runs", "genie_ask", "emit_a2ui_surface"}
)


@dataclass(frozen=True, slots=True)
class OrchestratorTurnResult:
    text: str
    stop_reason: str
    refused: bool
    envelope: dict[str, Any]
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int


class AnthropicOrchestrator:
    """Stateless-per-turn in-app orchestrator built on Anthropic SDK Tool Runner."""

    def __init__(
        self,
        *,
        conn: DbTarget,
        workspace_host: str,
        a2ui_engine: A2UIEngine,
        broker: CredentialBroker | None = None,
        genie: GenieOneClient | None = None,
        model: str = DEFAULT_ORCHESTRATOR_MODEL,
        max_iterations: int = 6,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._conn = conn
        self._base_url = f"{workspace_host.rstrip('/')}/ai-gateway/anthropic"
        self._a2ui = a2ui_engine
        self._broker = broker
        self._genie = genie
        self._model = model
        self._max_iterations = max_iterations
        self._transport = transport

    def _build_bounded_tools(
        self,
        *,
        owner_user: str,
        team_id: str,
        factory_id: str | None,
        obo_token: str | None,
        emitted_envelopes: list[dict[str, Any]],
    ) -> list[Any]:
        """Register ONLY strictly bounded read-only/drafting tools (never Bash/FS/write tools)."""
        conn = self._conn
        genie = self._genie
        a2ui = self._a2ui

        @beta_async_tool
        async def list_factories() -> str:
            """List all CoDAF factories owned by the current developer."""
            async with acquire_connection(conn) as db:
                items = await FactoryRepo(db).list_factories(owner=owner_user)
            return json.dumps(items, default=str)

        @beta_async_tool
        async def query_runs(limit: int = 10) -> str:
            """List recent CoDAF runs across factories (read-only).

            Args:
                limit: Maximum number of recent runs to return (1 to 25).
            """
            capped = max(1, min(int(limit), 25))
            async with acquire_connection(conn) as db:
                cur = await db.execute(
                    """
                    SELECT run_id, factory_id, issue_number, target, state, pr_url
                    FROM codaf.runs
                    ORDER BY started_at DESC
                    LIMIT %s
                    """,
                    (capped,),
                )
                rows = [
                    {
                        "run_id": r[0],
                        "factory_id": r[1],
                        "issue_number": int(r[2]),
                        "target": r[3],
                        "state": r[4],
                        "pr_url": r[5],
                    }
                    for r in await cur.fetchall()
                ]
            return json.dumps(rows)

        @beta_async_tool
        async def genie_ask(question: str) -> str:
            """Ask Databricks Genie One MCP a read-only data or workspace question.

            Args:
                question: Natural-language question for Genie One.
            """
            if genie is None:
                return json.dumps({"status": "unavailable", "reason": "GenieOneClient not wired"})
            res = await genie.invoke_tool(
                tool_name="genie_ask",
                arguments={"question": question},
                team_id=team_id,
                owner_user=owner_user,
                factory_id=factory_id,
                obo_token=obo_token,
            )
            return json.dumps(res, default=str)

        @beta_async_tool
        async def emit_a2ui_surface(
            title: str, markdown_summary: str, mode: str = "ask_genie"
        ) -> str:
            """Render a validated custom-catalog A2UI v1.0 card to the user's Control Plane canvas.

            Args:
                title: Short card heading.
                markdown_summary: Safe plain Markdown summary (no HTML or images).
                mode: Explicit workspace mode (`ask_genie` or `plan_coding`).
            """
            safe_md = markdown_summary.replace("<", "").replace(">", "")
            env = a2ui.create_turn_surface(mode=mode, prompt=title, answer_text=safe_md)
            emitted_envelopes.append(env)
            return json.dumps(
                {"surface_id": env["surface_id"], "envelope_seq": env["envelope_seq"]}
            )

        return [list_factories, query_runs, genie_ask, emit_a2ui_surface]

    async def _resolve_token(self, obo_token: str | None) -> str:
        tok = (obo_token or "").strip()
        if tok:
            return tok
        if self._broker is not None:
            return await self._broker.get_access_token()
        raise RuntimeError("No OBO token or CredentialBroker available for AnthropicOrchestrator")

    async def run_turn(
        self,
        *,
        owner_user: str,
        mode: str,
        prompt: str,
        factory_id: str | None = None,
        team_id: str = "default",
        obo_token: str | None = None,
    ) -> OrchestratorTurnResult:
        """Execute one stateless orchestrator turn via Anthropic SDK Tool Runner."""
        token = await self._resolve_token(obo_token)
        async with acquire_connection(self._conn) as db:
            pref_ctx = await PreferenceStore(db).format_prompt_context(
                owner=owner_user,
                factory_id=factory_id,
            )
        system_prompt = (
            "You are the CoDAF Control Plane Orchestrator. You NEVER execute shell commands, "
            "write code directly, or push to GitHub. In `ask_genie` mode answer with read-only "
            "tools; in `plan_coding` mode draft crisp GitHub tickets for human approval."
        )
        if pref_ctx:
            system_prompt = f"{system_prompt}\n\n{pref_ctx}"

        emitted: list[dict[str, Any]] = []
        tools = self._build_bounded_tools(
            owner_user=owner_user,
            team_id=team_id,
            factory_id=factory_id,
            obo_token=obo_token,
            emitted_envelopes=emitted,
        )

        http_client = (
            DefaultAsyncHttpxClient(transport=self._transport)
            if self._transport is not None
            else None
        )
        client = AsyncAnthropic(
            api_key=token,
            base_url=self._base_url,
            http_client=http_client,
            max_retries=2,
        )
        try:
            runner = client.beta.messages.tool_runner(
                model=self._model,
                max_tokens=16000,
                thinking={"type": "adaptive"},
                output_config={"effort": "high"},
                cache_control={"type": "ephemeral"},
                system=system_prompt,
                tools=tools,
                messages=[{"role": "user", "content": f"[mode={mode}] {prompt}"}],
                max_iterations=self._max_iterations,
            )
            final_msg = await runner.until_done()
        except anthropic.RateLimitError as exc:
            raise RuntimeError(f"Unity Gateway rate limited orchestrator turn: {exc}") from exc
        except anthropic.APIStatusError as exc:
            raise RuntimeError(f"Unity Gateway orchestrator API error ({exc.status_code})") from exc
        finally:
            await client.close()

        usage = final_msg.usage
        in_toks = int(getattr(usage, "input_tokens", 0) or 0)
        out_toks = int(getattr(usage, "output_tokens", 0) or 0)
        cache_read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        stop_reason = str(final_msg.stop_reason or "end_turn")

        if stop_reason == "refusal":
            refusal_text = "Request declined by model safety classifier."
            if final_msg.stop_details is not None:
                cat = getattr(final_msg.stop_details, "category", None)
                if cat:
                    refusal_text = f"Request declined by model safety classifier ({cat})."
            env = self._a2ui.create_turn_surface(
                mode=mode,
                prompt=prompt,
                answer_text=refusal_text,
            )
            return OrchestratorTurnResult(
                text=refusal_text,
                stop_reason=stop_reason,
                refused=True,
                envelope=env,
                input_tokens=in_toks,
                output_tokens=out_toks,
                cache_read_input_tokens=cache_read,
            )

        text_parts = [b.text for b in final_msg.content if getattr(b, "type", None) == "text"]
        final_text = "\n".join(text_parts).strip() or "Completed orchestrator turn."
        safe_text = final_text.replace("<", "").replace(">", "")
        envelope = (
            emitted[-1]
            if emitted
            else self._a2ui.create_turn_surface(mode=mode, prompt=prompt, answer_text=safe_text)
        )
        return OrchestratorTurnResult(
            text=final_text,
            stop_reason=stop_reason,
            refused=False,
            envelope=envelope,
            input_tokens=in_toks,
            output_tokens=out_toks,
            cache_read_input_tokens=cache_read,
        )
