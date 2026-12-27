---
description: Verified Postgres versioned migrations, CAS run-control constraints, worker supervision, Path A long-poll & live SSE/202 A2UI patterns
---

# Backend Durability, Supervision & Live SSE Know-How

Verified lessons captured during Cycle 5B (`#56`, `#58`, `#60`, `#61`) against real embedded PostgreSQL 16.2 (`pgserver==0.1.4`) and real headless Google Chrome Playwright CUJ.

## Versioned Migrations & `codaf.runs` Uniqueness Constraints (`#61`)
- Run each unapplied migration version in `codaf.schema_migrations` inside its own transaction with `SET LOCAL lock_timeout = '5s'` under `MIGRATION_ADVISORY_LOCK_KEY`.
- Enforcing `uq_codaf_runs_one_active_per_ticket` (`WHERE state IN ('queued', 'dispatched', 'running', 'publishing', 'awaiting_input')`) requires `FactoryWorker.resume_answered_runs()` to transition the old `awaiting_input` run to `'done'` **before** inserting the new `'queued'` `attempt + 1` row inside `fenced_tx`.
- To prevent duplicate answers to `/api/runs/{id}/input` without breaking `resume_answered_runs()` (which queries `state = 'awaiting_input'`), enforce `uq_codaf_messages_one_owner_answer ON codaf.messages (run_id) WHERE direction = 'owner_to_run'` and use `INSERT ... ON CONFLICT DO NOTHING RETURNING msg_id` inside `SELECT ... FOR UPDATE`.
- Use a single-statement `INSERT INTO codaf.runs ... SELECT ... FROM codaf.runs WHERE run_id = %s AND state IN ('needs_human', 'failed') ON CONFLICT DO NOTHING RETURNING ...` for `/api/runs/{id}/retry` so 20 concurrent clicks produce strictly 1 child and 19 `409 Conflict` responses.

## Worker Supervision & Lease Recovery (`#56`)
- `FactoryWorker.stop()` MUST reset `self._epoch = 0`; otherwise `worker.is_leader` (`self._epoch > 0`) remains `True` after a `lease_lost` stop and the supervised loop never re-acquires the advisory lock.
- Isolate the background work (`background`, each part's `run`) from the `asyncio.wait([tcp_task, uds_task], return_when=FIRST_COMPLETED)` lifecycle in `DualListenerServer.serve()` so transient worker crashes or `LeaderAcquisitionError` standby retries never bring down the ASGI listeners.
- Set `timeout_graceful_shutdown=8` on both `uvicorn.Config` instances and terminate active PTYs, Omnigent host, and tracked A2UI tasks within 10s so Databricks Apps' 15s `SIGTERM` budget is always honored.

## Live Durable SSE & Async `202` A2UI Turns (`#60`)
- Never call `str.splitlines()` on JSONL streams — Python splits on Unicode U+2028/U+2029 inside JSON strings and corrupts SSE framing. Split raw bytes strictly on `b"\n"` and serialize SSE `data:` payloads with `ensure_ascii=True`.
- Release the pooled Postgres connection (`async with request_db_connection(request)`) **before** yielding SSE chunks or sleeping between polls so long-lived streams never pin pool slots.
- When `POST /api/a2ui/turn` returns `202 Accepted` `{surface_id, stream_url}`, track the background task in `app.state.a2ui_turn_tasks`, bound `A2UIEngine._surfaces` via an `OrderedDict` LRU (evicting completed surfaces first while retaining Postgres `codaf.a2ui_surfaces` fallback), and close `GET /api/a2ui/stream/{surface_id}` with `event: end` once `surf.completed` flips.
