"""Model pricing table, Unity Gateway request tags, codaf.llm_calls telemetry & OTel spans (#70)."""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator
from typing import Any

from codaf.db.pool import DbTarget, acquire_connection

# Published Claude 5 list prices (USD per 1M tokens: input, output, cache_read, cache_write)
MODEL_PRICING_PER_MTOK: dict[str, tuple[float, float, float, float]] = {
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}
_FALLBACK_PRICING: tuple[float, float, float, float] = (4.0, 20.0, 0.20, 5.0)


def compute_usd_cost(
    *,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    """Compute estimated USD spend from token counts and per-model pricing."""
    key = model.strip().lower()
    if key.startswith("system.ai."):
        key = key.removeprefix("system.ai.")
    if key.startswith("databricks-"):
        key = key.removeprefix("databricks-")
    in_p, out_p, cr_p, cw_p = MODEL_PRICING_PER_MTOK.get(key, _FALLBACK_PRICING)
    total = (
        (max(0, input_tokens) / 1_000_000.0) * in_p
        + (max(0, output_tokens) / 1_000_000.0) * out_p
        + (max(0, cache_read_tokens) / 1_000_000.0) * cr_p
        + (max(0, cache_write_tokens) / 1_000_000.0) * cw_p
    )
    return round(total, 6)


def build_gateway_request_tags(
    *,
    factory_id: str | None = None,
    mode: str | None = None,
    run_id: str | None = None,
    team_id: str | None = None,
) -> str:
    """Serialize clean JSON tags for the `Databricks-Ai-Gateway-Request-Tags` HTTP header."""
    tags: dict[str, str] = {"app": "codaf"}
    if factory_id:
        tags["factory_id"] = str(factory_id)[:128]
    if mode:
        tags["mode"] = str(mode)[:64]
    if run_id:
        tags["run_id"] = str(run_id)[:128]
    if team_id:
        tags["team_id"] = str(team_id)[:128]
    return json.dumps(tags, separators=(",", ":"), sort_keys=True)


@contextlib.contextmanager
def llm_trace_span(name: str, attributes: dict[str, Any] | None = None) -> Iterator[Any]:
    """Emit an OpenTelemetry span when CODAF_ENABLE_OTEL_TRACING=true (never swallows body excs)."""
    enabled = (os.environ.get("CODAF_ENABLE_OTEL_TRACING") or "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    if not enabled:
        yield None
        return
    span_cm: Any = None
    try:
        from opentelemetry import trace

        tracer = trace.get_tracer("codaf.llm")
        span_cm = tracer.start_as_current_span(name)
    except Exception:
        span_cm = None

    if span_cm is None:
        yield None
        return

    with span_cm as span:
        for k, v in (attributes or {}).items():
            if v is not None:
                with contextlib.suppress(Exception):
                    span.set_attribute(
                        k, str(v) if not isinstance(v, int | float | bool) else v
                    )
        yield span


async def record_llm_call(
    conn: DbTarget,
    *,
    team_id: str,
    launched_by: str,
    factory_id: str | None,
    run_id: str | None,
    conversation_id: str | None,
    mode: str,
    model: str,
    iteration: int,
    request_id: str | None,
    latency_ms: int,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    tool_calls: int,
    stop_reason: str | None,
) -> float:
    """Persist one iteration row to codaf.llm_calls and roll up usd_cost into codaf.runs."""
    usd = compute_usd_cost(
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
    )
    async with acquire_connection(conn) as db:
        await db.execute(
            """
            INSERT INTO codaf.llm_calls
              (team_id, launched_by, factory_id, run_id, conversation_id, mode, model,
               iteration, request_id, latency_ms, input_tokens, output_tokens,
               cache_read_tokens, cache_write_tokens, tool_calls, stop_reason, usd_cost)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                team_id,
                launched_by,
                factory_id,
                run_id,
                conversation_id,
                mode,
                model,
                iteration,
                request_id,
                max(0, latency_ms),
                max(0, input_tokens),
                max(0, output_tokens),
                max(0, cache_read_tokens),
                max(0, cache_write_tokens),
                max(0, tool_calls),
                stop_reason,
                usd,
            ),
        )
        if run_id and usd > 0:
            await db.execute(
                """
                UPDATE codaf.runs
                SET usd_spent = usd_spent + %s
                WHERE run_id = %s
                """,
                (usd, run_id),
            )
    return usd


async def query_daily_llm_spend(
    conn: DbTarget,
    *,
    factory_id: str,
) -> tuple[float, float]:
    """Return `(factory_today_usd, industry_today_usd)` from today's codaf.llm_calls."""
    async with acquire_connection(conn) as db:
        cur = await db.execute(
            """
            SELECT
              COALESCE(SUM(usd_cost) FILTER (WHERE factory_id = %s), 0),
              COALESCE(SUM(usd_cost), 0)
            FROM codaf.llm_calls
            WHERE at >= date_trunc('day', NOW())
            """,
            (factory_id,),
        )
        row = await cur.fetchone()
    if row is None:
        return 0.0, 0.0
    return float(row[0] or 0.0), float(row[1] or 0.0)
