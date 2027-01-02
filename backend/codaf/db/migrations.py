"""Idempotent single-schema `codaf` Postgres migrations (executed under advisory lock)."""

from __future__ import annotations

import re

import psycopg

MIGRATION_ADVISORY_LOCK_KEY = 0x434F44410099

EXPECTED_TABLES: frozenset[str] = frozenset(
    {
        "schema_migrations",
        "idempotency_keys",
        "leader",
        "factories",
        "intake",
        "tickets",
        "runs",
        "events",
        "messages",
        "credentials",
        "heartbeat",
        "preferences",
        "webauthn_credentials",
        "mcp_write_approvals",
        "conversations",
        "turns",
        "a2ui_surfaces",
        "llm_calls",
        "terminal_auth_mode",
        "install_owner",
        "cred_key_checks",
        "validations",
        "validation_cycles",
        "validation_files",
        "validation_points",
        "validation_work",
        "validation_observations",
        "validation_packages",
        "validation_alerts",
        "validation_facts",
        "validation_settings",
        "validation_leader",
        "validation_volume_roles",
        "validation_questions",
        "validation_not_real",
        "validation_wordings",
        "validation_interviews",
    }
)

_ROLE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")

SCHEMA_SQL: tuple[str, ...] = (
    "CREATE SCHEMA IF NOT EXISTS codaf",
    """
    CREATE TABLE IF NOT EXISTS codaf.leader (
        id INT PRIMARY KEY CHECK (id = 1),
        epoch BIGINT NOT NULL DEFAULT 0,
        holder TEXT,
        renewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    INSERT INTO codaf.leader (id, epoch, holder)
    VALUES (1, 0, NULL)
    ON CONFLICT (id) DO NOTHING
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.factories (
        factory_id TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        owner TEXT NOT NULL,
        name TEXT NOT NULL,
        config JSONB NOT NULL,
        config_version INT NOT NULL DEFAULT 1,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.intake (
        intake_id BIGSERIAL PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        source TEXT NOT NULL,
        body TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'queued',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        claimed_at TIMESTAMPTZ,
        resolved_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.tickets (
        factory_id TEXT NOT NULL,
        issue_number INT NOT NULL,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        title TEXT NOT NULL,
        body_hash TEXT NOT NULL,
        depends_on INT[] NOT NULL DEFAULT '{}',
        paths TEXT[] NOT NULL DEFAULT '{}',
        gate_state TEXT NOT NULL DEFAULT 'planned',
        approved_by TEXT,
        approved_at TIMESTAMPTZ,
        approved_body_hash TEXT,
        approved_paths TEXT[],
        approved_depends_on INT[],
        est_usd NUMERIC(10, 4) NOT NULL DEFAULT 5.0,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (factory_id, issue_number)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.runs (
        run_id TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        issue_number INT NOT NULL,
        attempt INT NOT NULL DEFAULT 1,
        parent_run_id TEXT,
        target TEXT NOT NULL,
        sandbox_id TEXT,
        sandbox_name TEXT,
        command_id TEXT,
        session_id TEXT,
        base_sha TEXT,
        bundle_sha256 TEXT,
        run_folder TEXT,
        harness TEXT NOT NULL DEFAULT 'claude',
        state TEXT NOT NULL DEFAULT 'queued',
        fencing_epoch BIGINT NOT NULL DEFAULT 0,
        exit_code INT,
        bundle_check JSONB,
        pr_url TEXT,
        pr_number INT,
        ci_state TEXT,
        usd_spent NUMERIC(10, 4) NOT NULL DEFAULT 0.0,
        summary TEXT,
        last_event_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        ended_at TIMESTAMPTZ,
        sandbox_deleted_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.events (
        event_id BIGSERIAL PRIMARY KEY,
        at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        run_id TEXT,
        source TEXT NOT NULL CHECK (
            source IN ('github', 'sandbox', 'run_folder', 'worker', 'human')
        ),
        type TEXT NOT NULL,
        data JSONB NOT NULL DEFAULT '{}'::jsonb
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.messages (
        msg_id BIGSERIAL PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        direction TEXT NOT NULL,
        body TEXT NOT NULL,
        at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        answered_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.credentials (
        key TEXT PRIMARY KEY,
        key_id TEXT NOT NULL,
        ciphertext BYTEA NOT NULL,
        version BIGINT NOT NULL DEFAULT 1,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.heartbeat (
        worker_id TEXT PRIMARY KEY,
        fencing_epoch BIGINT NOT NULL DEFAULT 0,
        at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        signin_expires_at TIMESTAMPTZ,
        auth_state TEXT NOT NULL DEFAULT 'UNAUTHENTICATED'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.preferences (
        pref_id TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        owner TEXT NOT NULL,
        scope TEXT NOT NULL CHECK (scope IN ('factory', 'global')),
        factory_id TEXT,
        pref_key TEXT NOT NULL,
        value_text VARCHAR(200) NOT NULL,
        raw_signal TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('quarantined', 'active', 'superseded')),
        source_type TEXT NOT NULL,
        source_ref TEXT,
        created_by TEXT NOT NULL,
        expires_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CHECK ((scope = 'global') = (factory_id IS NULL))
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_codaf_prefs_active
    ON codaf.preferences (scope, factory_id, pref_key)
    NULLS NOT DISTINCT
    WHERE status = 'active'
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.webauthn_credentials (
        cred_id TEXT PRIMARY KEY,
        owner_user TEXT NOT NULL,
        public_key BYTEA NOT NULL,
        sign_count BIGINT NOT NULL DEFAULT 0,
        row_hmac TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "ALTER TABLE codaf.webauthn_credentials ADD COLUMN IF NOT EXISTS row_hmac TEXT",
    """
    CREATE TABLE IF NOT EXISTS codaf.mcp_write_approvals (
        approval_id TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        tool_name TEXT NOT NULL,
        args_json JSONB NOT NULL,
        args_sha256 TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'executed')),
        approved_by TEXT,
        approved_at TIMESTAMPTZ,
        row_hmac TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "ALTER TABLE codaf.mcp_write_approvals ADD COLUMN IF NOT EXISTS row_hmac TEXT",
    """
    CREATE TABLE IF NOT EXISTS codaf.conversations (
        conversation_id TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        mode TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        genie_conversation_id TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "ALTER TABLE codaf.conversations ADD COLUMN IF NOT EXISTS genie_conversation_id TEXT",
    """
    CREATE TABLE IF NOT EXISTS codaf.turns (
        turn_id BIGSERIAL PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES codaf.conversations(conversation_id)
            ON DELETE CASCADE,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        seq INT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content_blocks JSONB NOT NULL,
        input_tokens INT NOT NULL DEFAULT 0,
        output_tokens INT NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE (conversation_id, seq)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.a2ui_surfaces (
        surface_id TEXT NOT NULL,
        envelope_seq INT NOT NULL,
        conversation_id TEXT,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        mode TEXT,
        prompt TEXT,
        envelope_json JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (surface_id, envelope_seq)
    )
    """,
    "ALTER TABLE codaf.a2ui_surfaces ADD COLUMN IF NOT EXISTS mode TEXT",
    "ALTER TABLE codaf.a2ui_surfaces ADD COLUMN IF NOT EXISTS prompt TEXT",
)


async def backfill_row_hmacs(
    conn: psycopg.AsyncConnection,
    *,
    active_key_id: str,
    hmac_key: bytes,
) -> dict[str, int]:
    """Backfill row_hmac on pre-upgrade NULL rows under the migration advisory lock (#41)."""
    from codaf.auth.cred_store import compute_row_hmac_ring
    from codaf.genie.client import MCP_APPROVAL_HMAC_DOMAIN, mcp_approval_hmac_fields

    # codaf.webauthn_credentials stays (#193: no destructive migration) but has no reader,
    # so its rows are no longer signed.
    mcp_cur = await conn.execute(
        """
        SELECT approval_id, tool_name, args_sha256, launched_by
        FROM codaf.mcp_write_approvals
        WHERE row_hmac IS NULL AND mcp_service IS NULL
        """
    )
    # Only pre-#184 rows (no service; never approvable). A service-bound row is always signed
    # when queued, so an unsigned one was edited: leave it unsigned to fail closed (#184 review).
    mcp_rows = await mcp_cur.fetchall()
    for aid, tool, sha, launcher in mcp_rows:
        mac = compute_row_hmac_ring(
            active_key_id,
            hmac_key,
            MCP_APPROVAL_HMAC_DOMAIN,
            mcp_approval_hmac_fields(str(aid), str(tool), str(sha), str(launcher), None),
        )
        await conn.execute(
            "UPDATE codaf.mcp_write_approvals SET row_hmac = %s "
            "WHERE approval_id = %s AND row_hmac IS NULL",
            (mac, str(aid)),
        )

    return {"mcp_approvals_backfilled": len(mcp_rows)}


MIGRATION_V2_SQL: tuple[str, ...] = (
    # B1: Upgrade-safe data normalization before adding CHECK and UNIQUE constraints
    """
    UPDATE codaf.runs
    SET state = 'failed'
    WHERE state NOT IN (
        'queued', 'dispatched', 'running', 'publishing',
        'awaiting_input', 'in_review', 'needs_human', 'paused_auth',
        'done', 'failed', 'cancelled', 'closed_unmerged'
    )
    """,
    """
    WITH ranked AS (
        SELECT run_id,
               ROW_NUMBER() OVER (
                   PARTITION BY factory_id, issue_number
                   ORDER BY started_at ASC, run_id ASC
               ) AS rn
        FROM codaf.runs
    )
    UPDATE codaf.runs r
    SET attempt = ranked.rn
    FROM ranked
    WHERE r.run_id = ranked.run_id AND r.attempt <> ranked.rn
    """,
    """
    WITH dup_active AS (
        SELECT run_id,
               ROW_NUMBER() OVER (
                   PARTITION BY factory_id, issue_number
                   ORDER BY started_at DESC, run_id DESC
               ) AS rn
        FROM codaf.runs
        WHERE state IN ('queued', 'dispatched', 'running', 'publishing', 'awaiting_input')
    )
    UPDATE codaf.runs r
    SET state = 'cancelled', ended_at = COALESCE(ended_at, NOW())
    FROM dup_active d
    WHERE r.run_id = d.run_id AND d.rn > 1
    """,
    """
    DELETE FROM codaf.messages m
    USING (
        SELECT msg_id,
               ROW_NUMBER() OVER (PARTITION BY run_id ORDER BY msg_id ASC) AS rn
        FROM codaf.messages
        WHERE direction = 'owner_to_run'
    ) dup
    WHERE m.msg_id = dup.msg_id AND dup.rn > 1
    """,
    """
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'codaf_runs_state_check'
        ) THEN
            ALTER TABLE codaf.runs
            ADD CONSTRAINT codaf_runs_state_check CHECK (
                state IN (
                    'queued', 'dispatched', 'running', 'publishing',
                    'awaiting_input', 'in_review', 'needs_human', 'paused_auth',
                    'done', 'failed', 'cancelled', 'closed_unmerged'
                )
            );
        END IF;
    END $$;
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_codaf_runs_ticket_attempt
    ON codaf.runs (factory_id, issue_number, attempt)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_codaf_runs_one_active_per_ticket
    ON codaf.runs (factory_id, issue_number)
    WHERE state IN ('queued', 'dispatched', 'running', 'publishing', 'awaiting_input')
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_codaf_messages_one_owner_answer
    ON codaf.messages (run_id)
    WHERE direction = 'owner_to_run'
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.idempotency_keys (
        idempotency_key TEXT PRIMARY KEY,
        owner_user TEXT NOT NULL,
        method TEXT NOT NULL,
        path TEXT NOT NULL,
        body_sha256 TEXT NOT NULL,
        status_code INT NOT NULL,
        response_json JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

MIGRATION_V3_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS codaf.llm_calls (
        call_id BIGSERIAL PRIMARY KEY,
        at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        run_id TEXT,
        conversation_id TEXT,
        mode TEXT NOT NULL,
        model TEXT NOT NULL,
        iteration INT NOT NULL DEFAULT 1,
        request_id TEXT,
        latency_ms INT NOT NULL DEFAULT 0,
        input_tokens INT NOT NULL DEFAULT 0,
        output_tokens INT NOT NULL DEFAULT 0,
        cache_read_tokens INT NOT NULL DEFAULT 0,
        cache_write_tokens INT NOT NULL DEFAULT 0,
        tool_calls INT NOT NULL DEFAULT 0,
        stop_reason TEXT,
        usd_cost NUMERIC(10, 6) NOT NULL DEFAULT 0.0
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_codaf_llm_calls_factory_at
    ON codaf.llm_calls (factory_id, at)
    """,
    "ALTER TABLE codaf.runs ADD COLUMN IF NOT EXISTS report_json JSONB",
    (
        "ALTER TABLE codaf.turns ADD COLUMN IF NOT EXISTS "
        "principal TEXT NOT NULL DEFAULT 'owner_browser'"
    ),
)

MIGRATION_V4_SQL: tuple[str, ...] = (
    # Upgrade databases created before PR #93 (which already recorded schema_migrations 1..3)
    "ALTER TABLE codaf.webauthn_credentials ADD COLUMN IF NOT EXISTS row_hmac TEXT",
    "ALTER TABLE codaf.mcp_write_approvals ADD COLUMN IF NOT EXISTS row_hmac TEXT",
    "ALTER TABLE codaf.conversations ADD COLUMN IF NOT EXISTS genie_conversation_id TEXT",
    "ALTER TABLE codaf.a2ui_surfaces ADD COLUMN IF NOT EXISTS mode TEXT",
    "ALTER TABLE codaf.a2ui_surfaces ADD COLUMN IF NOT EXISTS prompt TEXT",
)

MIGRATION_V5_SQL: tuple[str, ...] = (
    # #122: the owner's terminal bearer-mode choice (OBO or a plugin mode), row-HMAC'd.
    """
    CREATE TABLE IF NOT EXISTS codaf.terminal_auth_mode (
        owner_user TEXT PRIMARY KEY,
        mode_id TEXT NOT NULL,
        row_hmac TEXT NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

# --- PartyFact build-plan issue 5 (#139): versions 151–159 ----------------------------------
MIGRATION_V151_SQL: tuple[str, ...] = (
    # One row per Sandbox this install created, written right after create. The reaper deletes
    # only sandbox_ids found here (spec §7.1): a pf-run-* name alone is never enough.
    """
    CREATE TABLE IF NOT EXISTS codaf.sandbox_attempts (
        sandbox_id TEXT PRIMARY KEY,
        sandbox_name TEXT NOT NULL,
        run_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        created_with TEXT,
        state TEXT NOT NULL DEFAULT 'created'
            CHECK (state IN ('created', 'prepared', 'launched', 'result_ready',
                             'hardening_failed', 'failed', 'lost', 'timed_out', 'cancelled')),
        failure_reason TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        prepared_at TIMESTAMPTZ,
        launched_at TIMESTAMPTZ,
        result_at TIMESTAMPTZ,
        ended_at TIMESTAMPTZ,
        deleted_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS sandbox_attempts_run_idx ON codaf.sandbox_attempts (run_id)",
    """
    CREATE INDEX IF NOT EXISTS sandbox_attempts_live_idx
    ON codaf.sandbox_attempts (created_at) WHERE deleted_at IS NULL
    """,
)

# #217 (Omnigent-session workers) extends issue 5's table, so it takes the next version in that
# block. Ids only: the owner's session link is built from a template (codaf.execution.omni).
MIGRATION_V152_SQL: tuple[str, ...] = (
    """
    ALTER TABLE codaf.sandbox_attempts
        ADD COLUMN IF NOT EXISTS omni_host_id TEXT
            CHECK (omni_host_id ~ '^[0-9a-f]{32}$'),
        ADD COLUMN IF NOT EXISTS omni_session_id TEXT
            CHECK (omni_session_id ~ '^[0-9]{1,32}$')
    """,
)

# #290 (reusable Sandboxes) extends issue 5's Sandbox records, so it takes the next version in
# that block. A reusable Sandbox's id is chosen and recorded here before the Sandbox exists, so
# ownership always comes from this row, never from a name alone. The owner's setting picks one
# of them (or none: a new Sandbox for each run, the default when there is no row). One reusable
# Sandbox hosts many attempts, so an attempt row is keyed by (Sandbox, attempt) from now on.
MIGRATION_V153_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS codaf.reusable_sandboxes (
        sandbox_id TEXT PRIMARY KEY CHECK (sandbox_id ~ '^pf-box-[0-9a-f]{10}$'),
        owner_user TEXT NOT NULL,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        status TEXT NOT NULL DEFAULT 'creating'
            CHECK (status IN ('creating', 'ready', 'failed', 'retired', 'deleted')),
        status_reason TEXT CHECK (char_length(status_reason) <= 500),
        hardening JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        ready_at TIMESTAMPTZ,
        deleted_at TIMESTAMPTZ,
        deleted_by TEXT,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS reusable_sandboxes_owner_idx
    ON codaf.reusable_sandboxes (owner_user, created_at) WHERE status <> 'deleted'
    """,
    """
    CREATE TABLE IF NOT EXISTS codaf.sandbox_settings (
        owner_user TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        mode TEXT NOT NULL CHECK (mode IN ('new_each_run', 'reuse')),
        sandbox_id TEXT REFERENCES codaf.reusable_sandboxes (sandbox_id),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CHECK ((mode = 'reuse') = (sandbox_id IS NOT NULL))
    )
    """,
    """
    ALTER TABLE codaf.sandbox_attempts
        ADD COLUMN IF NOT EXISTS reusable BOOLEAN NOT NULL DEFAULT FALSE
    """,
    "ALTER TABLE codaf.sandbox_attempts DROP CONSTRAINT IF EXISTS sandbox_attempts_pkey",
    """
    ALTER TABLE codaf.sandbox_attempts
        ADD CONSTRAINT sandbox_attempts_pkey PRIMARY KEY (sandbox_id, attempt_id)
    """,
    # A run Sandbox still hosts exactly one attempt
    """
    CREATE UNIQUE INDEX IF NOT EXISTS sandbox_attempts_run_sandbox_uq
    ON codaf.sandbox_attempts (sandbox_id) WHERE NOT reusable
    """,
)

# --- PartyFact build-plan issue 1 (release packaging, #195): versions 111–119 ---------------
MIGRATION_V111_SQL: tuple[str, ...] = (
    # #195: per credential-key id, an HKDF check value of the key (never the key, which lives
    # only in a secret scope or the env, PartyFact §6.5). codaf.auth.cred_key.verify_key_checks
    # locks the install when the ring no longer holds a recorded key, so a replaced or unbound
    # key cannot silently orphan the rows it sealed. An install-level record, like
    # codaf.install_owner, so no team/factory columns.
    """
    CREATE TABLE IF NOT EXISTS codaf.cred_key_checks (
        key_id TEXT PRIMARY KEY CHECK (key_id <> ''),
        kcv TEXT NOT NULL CHECK (kcv ~ '^[0-9a-f]{64}$'),
        recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

# --- PartyFact build-plan issue 3 (runtime owner binding, #189): versions 131–139 ------------
MIGRATION_V131_SQL: tuple[str, ...] = (
    # #189: who claimed this install (PartyFact spec §4). One row, ever: the primary key plus
    # CHECK (id = 1) let the database pick exactly one winner among concurrent claims. Both
    # identities are stored trimmed and lowercased (the CHECKs refuse anything else):
    # `proxy_user` is what the Apps proxy sends in X-Forwarded-User (`<scim_id>@<ws_id>`) and
    # `user_name` is the JWT `sub` (the workspace userName, which the Apps API reports as the
    # app's `creator`). An install-level record like codaf.leader, so no team/factory columns.
    # Nothing in the app updates or deletes it (no unclaim or transfer route).
    """
    CREATE TABLE IF NOT EXISTS codaf.install_owner (
        id SMALLINT PRIMARY KEY CHECK (id = 1),
        proxy_user TEXT NOT NULL
            CHECK (proxy_user <> '' AND proxy_user = lower(btrim(proxy_user))),
        user_name TEXT NOT NULL
            CHECK (user_name <> '' AND user_name = lower(btrim(user_name))),
        creator TEXT NOT NULL,
        claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

# --- PartyFact build-plan issue 7 (Attention Queue, `api/attention.py`): versions 171–179 -----
MIGRATION_V171_SQL: tuple[str, ...] = (
    # #175: every per-run read of codaf.events (run list and run getters, the SSE tail,
    # Path A follow_run) filters on run_id; without it /api/runs seq-scans the table 50 times.
    "CREATE INDEX IF NOT EXISTS idx_codaf_events_run_event ON codaf.events (run_id, event_id)",
    # The newest worker-recorded results per run: the Attention Queue's injection cards and the
    # run card's results lateral. One row per finished run, so it stays tiny.
    """
    CREATE INDEX IF NOT EXISTS idx_codaf_events_run_results
    ON codaf.events (run_id, event_id DESC)
    WHERE type = 'run_results' AND source = 'run_folder'
    """,
)
MIGRATION_V172_SQL: tuple[str, ...] = (
    # #191 (spec §9.5): one row per distinct pf-guard denial of a run attempt, copied by the
    # worker from the agent-writable approval_requests.jsonl. Nothing the agent wrote grants an
    # approval: `command_sha256` is the database's own sha256 of `command` (the CHECK refuses
    # any other value, so a hash the agent supplied can never be stored), `approvable` is the
    # app's assessment (never the record's), and only an owner request sets `status`. An
    # approval reaches exactly one later attempt: the child run named in `consumed_by_run_id`.
    """
    CREATE TABLE IF NOT EXISTS codaf.run_approval_requests (
        request_id BIGSERIAL PRIMARY KEY,
        run_id TEXT NOT NULL,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        tool TEXT NOT NULL CHECK (tool ~ '^[A-Za-z0-9_.:-]{1,64}$'),
        command TEXT NOT NULL CHECK (length(command) BETWEEN 1 AND 32768),
        command_sha256 TEXT NOT NULL
            CHECK (command_sha256 = encode(sha256(convert_to(command, 'UTF8')), 'hex')),
        reason TEXT,
        approvable BOOLEAN NOT NULL,
        not_approvable_reason TEXT,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'approved', 'rejected')),
        decision_note TEXT,
        decided_by TEXT,
        decided_at TIMESTAMPTZ,
        consumed_by_run_id TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CHECK (status <> 'approved' OR approvable),
        UNIQUE (run_id, command_sha256)
    )
    """,
)

MIGRATION_V173_SQL: tuple[str, ...] = (
    # #220: the owner dismissed a run's flagged-content card. Bound to the results event it
    # showed, so a newer results event with flags waits again; the flags stay in the results.
    """
    CREATE TABLE IF NOT EXISTS codaf.judge_flag_dismissals (
        results_event_id BIGINT PRIMARY KEY
            REFERENCES codaf.events(event_id) ON DELETE CASCADE,
        run_id TEXT NOT NULL,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        dismissed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

MIGRATION_V174_SQL: tuple[str, ...] = (
    # #266, beside cancel and retry (api/attention.py): the owner archives a finished run's
    # attempt chain off the Floor (codaf.api.run_archive); restore sets it back to NULL.
    "ALTER TABLE codaf.runs ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ",
    # One audit row per run the owner deleted for good (its other rows are gone). It also keeps
    # what still counts after the delete: the bay numbers (started_at), Gate #5's daily spend
    # (usd_spent) and the tickets a done run satisfied (issue_number, state).
    """
    CREATE TABLE IF NOT EXISTS codaf.run_deletions (
        run_id TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        issue_number INT NOT NULL,
        attempt INT NOT NULL,
        state TEXT NOT NULL,
        usd_spent NUMERIC(10, 4) NOT NULL,
        started_at TIMESTAMPTZ NOT NULL,
        deleted_by TEXT NOT NULL,
        deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

# --- PartyFact build-plan issue 8 (embed the MainAgent, #182/#184): versions 181–189 ---------
MIGRATION_V181_SQL: tuple[str, ...] = (
    # #184: the MCP service a write was queued for. Approval executes on exactly this service
    # (bound into the row HMAC); rows queued before it stay NULL and can only be rejected.
    "ALTER TABLE codaf.mcp_write_approvals ADD COLUMN IF NOT EXISTS mcp_service TEXT",
)
MIGRATION_V182_SQL: tuple[str, ...] = (
    # #206: the rolling summary of the owner's one conversation (codaf.memory.conversation).
    # Model-written, so untrusted: capped here as well as in code (6000 bytes), and read back
    # only into the main agent's prompt, inside delimiters. through_seq = the last codaf.turns
    # seq it covers; older turns are not replayed to the model.
    """
    CREATE TABLE IF NOT EXISTS codaf.conversation_summaries (
        conversation_id TEXT PRIMARY KEY
            REFERENCES codaf.conversations(conversation_id) ON DELETE CASCADE,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        summary TEXT NOT NULL CHECK (octet_length(summary) <= 6000),
        through_seq INT NOT NULL CHECK (through_seq > 0),
        model TEXT NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

MIGRATION_V183_SQL: tuple[str, ...] = (
    # #221: repos come from chat. A chat ticket holds the owner's ask (its body_hash covers it),
    # and every run keeps the intent it was approved with, so the run shows its own intent rather
    # than its factory's. dispatch_run takes at most CHAT_INTENT_CHARS today; 4000 leaves room.
    """
    ALTER TABLE codaf.tickets
    ADD COLUMN IF NOT EXISTS intent TEXT CHECK (char_length(intent) <= 4000)
    """,
    """
    ALTER TABLE codaf.runs
    ADD COLUMN IF NOT EXISTS intent TEXT CHECK (char_length(intent) <= 4000)
    """,
)

MIGRATION_V184_SQL: tuple[str, ...] = (
    # #220 part B, the Floorplan's conversation and run streams:
    # * GET /api/conversation pages the owner's turns by (first envelope time, surface id) and
    #   reads only each page turn's newest envelope. This index covers that aggregate, so it is
    #   an index-only scan instead of sorting every envelope row (floorplan-asks-220.md).
    """
    CREATE INDEX IF NOT EXISTS idx_codaf_a2ui_surfaces_owner_turns
    ON codaf.a2ui_surfaces (launched_by, surface_id, envelope_seq) INCLUDE (created_at)
    WHERE conversation_id IS NOT NULL
    """,
    # * A turn that failed keeps its plain-words error on its last envelope row (the old UI
    #   still reads that row's alert card), so the conversation reads it back as an error.
    """
    ALTER TABLE codaf.a2ui_surfaces
    ADD COLUMN IF NOT EXISTS turn_error TEXT CHECK (char_length(turn_error) <= 300)
    """,
    # * The agent turn (its A2UI surface id) that proposed a run, and the runs its approval
    #   queued: TurnView.approval_ids and run_ids. App-written only.
    "ALTER TABLE codaf.intake ADD COLUMN IF NOT EXISTS turn_id TEXT",
    "ALTER TABLE codaf.intake ADD COLUMN IF NOT EXISTS run_ids TEXT[]",
    # * What GitHub last said about a run's PR (the worker asks while GitHub is connected).
    """
    ALTER TABLE codaf.runs
    ADD COLUMN IF NOT EXISTS pr_state TEXT CHECK (pr_state IN ('open', 'merged', 'closed'))
    """,
    "ALTER TABLE codaf.runs ADD COLUMN IF NOT EXISTS pr_checked_at TIMESTAMPTZ",
)

MIGRATION_V185_SQL: tuple[str, ...] = (
    # #282 (#278 item 2): a factory saved with its repo as a GitHub URL made every Git Data API
    # call /repos/https://github.com/... (GitHub: 404) and left RunView.repo_url null.
    # FactoryConfig now writes owner/name; this rewrites the rows saved before. For the
    # lowercase https://github.com/<owner>/<name> shapes (with or without the scheme, a .git,
    # a trailing slash or a /tree/... path) it gives the same answer as
    # codaf.github.public_repo.owner_name; any other row is left as written (the worker still
    # reads it through FactoryConfig). Idempotent: an owner/name never matches again.
    r"""
    UPDATE codaf.factories
    SET config = jsonb_set(
            config, '{repo}',
            to_jsonb(regexp_replace(
                regexp_replace(
                    btrim(config ->> 'repo'),
                    '^(https://)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(/[^?#]*)?$',
                    '\2/\3'),
                '\.git$', ''))),
        updated_at = NOW()
    WHERE btrim(config ->> 'repo')
          ~ '^(https://)?github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(/[^?#]*)?$'
      AND config ->> 'repo' NOT LIKE '%..%'
    """,
)
MIGRATION_V186_SQL: tuple[str, ...] = (
    # #278 item 3: FactoryConfig no longer has mcp_services (no worker loaded it, #259; the
    # contract dropped it in #274). Drop the key from the rows saved before, so GET
    # /api/factories stops returning it. Idempotent: a row without the key never matches again.
    """
    UPDATE codaf.factories
    SET config = config - 'mcp_services', updated_at = NOW()
    WHERE config ? 'mcp_services'
    """,
)
MIGRATION_V187_SQL: tuple[str, ...] = (
    # #303: New conversation, an optional fresh start (codaf.memory.conversation). A row the
    # owner started with it has started_at; the owner's #206 conversation and the threads before
    # it have none (the timeline before the first fresh start). ended_at is set when a newer one
    # replaced it: read-only from then on. At most one started, unended row per owner: the
    # current pointer (none: the #206 conversation is still current).
    "ALTER TABLE codaf.conversations ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ",
    "ALTER TABLE codaf.conversations ADD COLUMN IF NOT EXISTS ended_at TIMESTAMPTZ",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS conversations_one_current_per_owner
    ON codaf.conversations (launched_by)
    WHERE started_at IS NOT NULL AND ended_at IS NULL
    """,
    # The conversation reads (current and earlier) page one conversation's turns
    """
    CREATE INDEX IF NOT EXISTS idx_codaf_a2ui_surfaces_conversation_turns
    ON codaf.a2ui_surfaces (launched_by, conversation_id, surface_id, envelope_seq)
    INCLUDE (created_at)
    WHERE conversation_id IS NOT NULL
    """,
)

# --- PartyFact build-plan issue 9 (partner skills, UC publish; #181/#187): versions 191–199 ----
MIGRATION_V191_SQL: tuple[str, ...] = (
    # #187: the owner's UC skills location (catalog chosen at first run; schema
    # partyfact_<user_short>) and the last vendored-skills publish outcome.
    """
    CREATE TABLE IF NOT EXISTS codaf.skills_settings (
        owner_user TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        catalog TEXT NOT NULL,
        schema_name TEXT NOT NULL,
        vendored_status TEXT CHECK (vendored_status IN ('published', 'failed')),
        vendored_detail TEXT,
        vendored_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    # #187: skills the owner added (upload, git URL, UC name). The validated bundle waits here
    # for the owner's approval, bound to its sha256, then is published to the UC schema. The
    # contents (base64 per path) are read only to preview, publish and build worker archives.
    """
    CREATE TABLE IF NOT EXISTS codaf.skill_additions (
        addition_id TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        source_kind TEXT NOT NULL CHECK (source_kind IN ('upload', 'git', 'uc')),
        source_ref TEXT NOT NULL,
        skill_name TEXT NOT NULL,
        description TEXT NOT NULL,
        bundle_sha256 TEXT NOT NULL,
        files JSONB NOT NULL,
        contents JSONB NOT NULL,
        status TEXT NOT NULL CHECK (status IN
            ('pending', 'publishing', 'published', 'rejected', 'failed', 'removed',
             'superseded')),
        failure_reason TEXT,
        published_name TEXT,
        approved_by TEXT,
        approved_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS skill_additions_owner_idx
    ON codaf.skill_additions (launched_by, created_at DESC)
    """,
)
MIGRATION_V192_SQL: tuple[str, ...] = (
    # #280: the owner's built-in skill pack switch (all 57 at once). No row means on; off, the
    # chat agent's skills tools and the skills of every run prepared after it get none of them.
    """
    CREATE TABLE IF NOT EXISTS codaf.builtin_skills_settings (
        owner_user TEXT PRIMARY KEY,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT,
        enabled BOOLEAN NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
)

MIGRATION_V193_SQL: tuple[str, ...] = (
    # #313: a run's open worker chat. One row per run whose first task ended cleanly in an Omni
    # session that stays live: the Sandbox and launcher it runs in (re-attached by a new leader,
    # never failed as app_restarted), the newest update pushed, the push state of its PR
    # (the GitHub commit the branch was last pushed to, the worker's own head it carried, and
    # the tree pushes build on), and why it closed. No token is ever stored here.
    """
    CREATE TABLE IF NOT EXISTS codaf.run_chats (
        run_id TEXT PRIMARY KEY REFERENCES codaf.runs (run_id) ON DELETE CASCADE,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('open', 'closing', 'closed')),
        sandbox_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        reusable BOOLEAN NOT NULL DEFAULT FALSE,
        worker_pid TEXT NOT NULL CHECK (worker_pid ~ '^[1-9][0-9]{0,9}$'),
        worker_branch TEXT NOT NULL,
        -- What the run published with, kept for its pushes (never re-read from the factory)
        repo TEXT NOT NULL,
        base_branch TEXT NOT NULL,
        title TEXT NOT NULL,
        ticket_paths TEXT[] NOT NULL,
        allowed_paths TEXT[] NOT NULL,
        opened_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        closes_at TIMESTAMPTZ NOT NULL,
        close_reason TEXT,
        closed_at TIMESTAMPTZ,
        worker_busy BOOLEAN,
        seq INT NOT NULL DEFAULT 0,
        -- The newest update handled, by its bundle's sha256 (the seq is agent-written)
        last_bundle_sha256 TEXT CHECK (last_bundle_sha256 ~ '^[0-9a-f]{64}$'),
        -- Closed with an update not pushed yet (GitHub disconnected, signed out): the worker
        -- pushes it from the run folder once it can
        final_push_pending BOOLEAN NOT NULL DEFAULT FALSE,
        head_branch TEXT NOT NULL,
        pr_number INT,
        pr_url TEXT,
        pushed_head TEXT CHECK (pushed_head ~ '^[0-9a-f]{40}$'),
        pushed_worker_head TEXT CHECK (pushed_worker_head ~ '^[0-9a-f]{40}$'),
        tree_base_sha TEXT NOT NULL CHECK (tree_base_sha ~ '^[0-9a-f]{40}$'),
        tree_base_worker_head TEXT NOT NULL CHECK (tree_base_worker_head ~ '^[0-9a-f]{40}$'),
        follow_up_prs JSONB NOT NULL DEFAULT '[]'::jsonb,
        last_push_at TIMESTAMPTZ,
        push_held_reason TEXT,
        pushes_stopped BOOLEAN NOT NULL DEFAULT FALSE,
        blocked_seen INT NOT NULL DEFAULT 0,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS run_chats_live ON codaf.run_chats (sandbox_id) "
    "WHERE state IN ('open', 'closing') OR final_push_pending",
)
MIGRATION_V194_SQL: tuple[str, ...] = (
    # #314: the audit record of every message the owner sent a run's worker from PartyFact
    # (Message the worker): who sent it, to which run, its text, when, and how far it got. The
    # session it went to is the one this install recorded for the run's attempt, never one read
    # from the Sandbox. `accepted` is what Omnigent answered (NULL while the post is in flight);
    # `delivered` is read from the run's Claude transcript (codaf.worker.messaging). No token is
    # ever stored here.
    """
    CREATE TABLE IF NOT EXISTS codaf.worker_messages (
        message_id TEXT PRIMARY KEY CHECK (message_id ~ '^[0-9a-f]{32}$'),
        run_id TEXT NOT NULL REFERENCES codaf.runs (run_id) ON DELETE CASCADE,
        team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT NOT NULL,
        sent_by TEXT NOT NULL,
        text TEXT NOT NULL CHECK (char_length(text) BETWEEN 1 AND 8000),
        sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        state TEXT NOT NULL DEFAULT 'sent' CHECK (state IN ('sent', 'delivered', 'failed')),
        reason TEXT CHECK (char_length(reason) <= 1000),
        accepted BOOLEAN,
        delivered_at TIMESTAMPTZ,
        sandbox_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        omni_session_id TEXT NOT NULL CHECK (omni_session_id ~ '^[0-9]{1,32}$'),
        idempotency_key TEXT CHECK (char_length(idempotency_key) <= 256),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE (run_id, idempotency_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS worker_messages_run ON codaf.worker_messages (run_id, sent_at)",
    # A message goes to a session no other run's attempt has (codaf.worker.messaging)
    """
    CREATE INDEX IF NOT EXISTS sandbox_attempts_omni_session
    ON codaf.sandbox_attempts (omni_session_id) WHERE omni_session_id IS NOT NULL
    """,
)
MIGRATION_V195_SQL: tuple[str, ...] = (
    # #346: where the owner's message (#314) or run proposal (dispatch_run) came in: PartyFact
    # itself ('app') or its /mcp endpoint ('mcp', #344), and the name the MCP client gave itself
    # (self-reported, unverified: one clipped line, shown only as text). NULL on rows recorded
    # before this, when an MCP-sent one could not be told apart. No token is ever stored here.
    "ALTER TABLE codaf.worker_messages ADD COLUMN IF NOT EXISTS via TEXT"
    " CHECK (via IN ('app', 'mcp'))",
    "ALTER TABLE codaf.worker_messages ADD COLUMN IF NOT EXISTS mcp_client TEXT",
    # Re-runnable, as every migration here (the v4 upgrade path applies them again)
    "ALTER TABLE codaf.worker_messages DROP CONSTRAINT IF EXISTS worker_messages_mcp_client",
    """
    ALTER TABLE codaf.worker_messages ADD CONSTRAINT worker_messages_mcp_client
    CHECK (mcp_client IS NULL OR (via = 'mcp' AND char_length(mcp_client) BETWEEN 1 AND 64))
    """,
    "ALTER TABLE codaf.intake ADD COLUMN IF NOT EXISTS via TEXT CHECK (via IN ('app', 'mcp'))",
    "ALTER TABLE codaf.intake ADD COLUMN IF NOT EXISTS mcp_client TEXT",
    # Re-runnable, as every migration here (the v4 upgrade path applies them again)
    "ALTER TABLE codaf.intake DROP CONSTRAINT IF EXISTS intake_mcp_client",
    """
    ALTER TABLE codaf.intake ADD CONSTRAINT intake_mcp_client
    CHECK (mcp_client IS NULL OR (via = 'mcp' AND char_length(mcp_client) BETWEEN 1 AND 64))
    """,
)

# #370: a volume path as validation stores it. The three names are lowercase, because Unity Catalog
# names are not case-sensitive and the private and outbox volumes are told apart by comparing them.
_VOLUME = "^/Volumes/[a-z0-9_-]+/[a-z0-9_-]+/[a-z0-9_-]+"
_TRACKS = "('connected_isv', 'mcpm', 'built_on', 'delta_sharing')"
_OWNED = """team_id TEXT NOT NULL,
        launched_by TEXT NOT NULL,
        factory_id TEXT"""



def _file_in_volume(column: str) -> str:
    return f"({column} ~ '{_VOLUME}/.+$' AND {column} !~ '/[.]{{1,2}}(/|$)')"


MIGRATION_V211_SQL: tuple[str, ...] = (
    # #370: the validation record. A validation is one partner product; each cycle is one round of
    # evidence for it. Nothing here is deleted: a removed file stays as a row, so the volume it
    # came from can never become the outbox (codaf.validation.record.check_volume_roles).
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validations (
        validation_id TEXT PRIMARY KEY,
        {_OWNED},
        partner_name TEXT NOT NULL
            CHECK (partner_name ~ '[^[:space:]]' AND char_length(partner_name) <= 80),
        product_name TEXT NOT NULL
            CHECK (product_name ~ '[^[:space:]]' AND char_length(product_name) <= 120),
        track TEXT CHECK (track IN {_TRACKS}),
        track_confirmed_at TIMESTAMPTZ,
        expectations TEXT CHECK (char_length(expectations) <= 8000),
        expectations_confirmed_at TIMESTAMPTZ,
        proposed_track TEXT CHECK (proposed_track IN {_TRACKS}),
        proposed_track_reason TEXT CHECK (char_length(proposed_track_reason) <= 500),
        user_agent_product TEXT CHECK (user_agent_product ~ '^[A-Za-z0-9._-]{{1,128}}$'),
        valid_until TIMESTAMPTZ,
        next_check_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CHECK ((track IS NULL) = (track_confirmed_at IS NULL)),
        CHECK (expectations_confirmed_at IS NULL OR expectations IS NOT NULL)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS validations_one_per_product ON codaf.validations
    (team_id, partner_name, product_name, track) NULLS NOT DISTINCT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_cycles (
        cycle_id TEXT PRIMARY KEY,
        validation_id TEXT NOT NULL REFERENCES codaf.validations (validation_id),
        {_OWNED},
        number INT NOT NULL CHECK (number >= 1),
        origin TEXT NOT NULL CHECK (origin IN ('first', 'resubmit', 'renewal')),
        checklist TEXT,
        checklist_sha256 TEXT CHECK (checklist_sha256 ~ '^[0-9a-f]{{64}}$'),
        repo TEXT,
        source_file_id TEXT,
        commit_sha TEXT CHECK (commit_sha ~ '^[0-9a-f]{{40}}$'),
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        sent_at TIMESTAMPTZ,
        closed_at TIMESTAMPTZ,
        UNIQUE (validation_id, number),
        CHECK ((checklist IS NULL) = (checklist_sha256 IS NULL)),
        CHECK (repo IS NULL OR source_file_id IS NULL)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS validation_cycles_one_open ON codaf.validation_cycles
    (validation_id) WHERE sent_at IS NULL AND closed_at IS NULL
    """,
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_files (
        file_id TEXT PRIMARY KEY,
        cycle_id TEXT NOT NULL REFERENCES codaf.validation_cycles (cycle_id),
        {_OWNED},
        kind TEXT NOT NULL CHECK (kind IN ('demo', 'diagram', 'repo_bundle', 'other')),
        name TEXT NOT NULL CHECK (char_length(name) BETWEEN 1 AND 255),
        media_type TEXT,
        size_bytes BIGINT NOT NULL CHECK (size_bytes >= 0),
        sha256 TEXT NOT NULL CHECK (sha256 ~ '^[0-9a-f]{{64}}$'),
        duration_s DOUBLE PRECISION CHECK (duration_s > 0),
        volume_path TEXT NOT NULL CHECK {_file_in_volume("volume_path")},
        state TEXT NOT NULL DEFAULT 'received'
            CHECK (state IN ('received', 'checked', 'rejected', 'removed')),
        reject_code TEXT,
        received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        checked_at TIMESTAMPTZ,
        UNIQUE (file_id, cycle_id),
        CHECK (state <> 'rejected' OR reject_code IS NOT NULL),
        CHECK (state <> 'checked' OR checked_at IS NOT NULL)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS validation_files_live ON codaf.validation_files
    (cycle_id, sha256) WHERE state IN ('received', 'checked')
    """,
    "CREATE INDEX IF NOT EXISTS validation_files_cycle ON codaf.validation_files (cycle_id)",
    # A cycle's source bundle, and a point's clip, are files of that same cycle. Added here, not
    # in the table, because the two tables refer to each other.
    "ALTER TABLE codaf.validation_cycles DROP CONSTRAINT IF EXISTS validation_cycles_source_file",
    """
    ALTER TABLE codaf.validation_cycles ADD CONSTRAINT validation_cycles_source_file
    FOREIGN KEY (source_file_id, cycle_id) REFERENCES codaf.validation_files (file_id, cycle_id)
    """,
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_points (
        point_id TEXT PRIMARY KEY,
        cycle_id TEXT NOT NULL REFERENCES codaf.validation_cycles (cycle_id),
        {_OWNED},
        title TEXT NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
        detail TEXT CHECK (char_length(detail) <= 2000),
        source TEXT NOT NULL CHECK (source IN ('demo', 'partner')),
        file_id TEXT,
        start_s DOUBLE PRECISION CHECK (start_s >= 0),
        evidence_text TEXT CHECK (char_length(evidence_text) <= 500),
        state TEXT NOT NULL CHECK (state IN ('proposed', 'confirmed', 'dismissed')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        FOREIGN KEY (file_id, cycle_id) REFERENCES codaf.validation_files (file_id, cycle_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS validation_points_cycle ON codaf.validation_points (cycle_id)",
    # A waiting row always says what wakes it, and a running one whose it is: a row that broke
    # either rule would never run again.
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_work (
        work_id TEXT PRIMARY KEY,
        cycle_id TEXT NOT NULL REFERENCES codaf.validation_cycles (cycle_id),
        {_OWNED},
        kind TEXT NOT NULL CHECK (kind IN ('check_file', 'read_demo', 'propose_track',
            'match_evidence', 'read_diagram', 'repo_review', 'log_check')),
        state TEXT NOT NULL DEFAULT 'ready' CHECK (state IN
            ('waiting', 'ready', 'running', 'done', 'failed', 'cancelled')),
        waiting_for TEXT CHECK (waiting_for IN ('owner', 'time')),
        due_at TIMESTAMPTZ,
        attempt INT NOT NULL DEFAULT 0,
        polls INT NOT NULL DEFAULT 0,
        retries INT NOT NULL DEFAULT 0,
        leader_epoch BIGINT,
        input JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        error_code TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CHECK ((state = 'waiting') = (waiting_for IS NOT NULL)),
        CHECK (waiting_for IS DISTINCT FROM 'time' OR due_at IS NOT NULL),
        CHECK (state <> 'running' OR leader_epoch IS NOT NULL)
    )
    """,
    # One live row per reader and what it reads (`input.target`, written by create_work_for)
    """
    CREATE UNIQUE INDEX IF NOT EXISTS validation_work_live ON codaf.validation_work
    (cycle_id, kind, (input ->> 'target')) NULLS NOT DISTINCT
    WHERE state IN ('waiting', 'ready', 'running')
    """,
    "CREATE INDEX IF NOT EXISTS validation_work_cycle ON codaf.validation_work (cycle_id)",
    # What a runner pass looks for: rows to run, to wake or to reclaim, in any validation
    """
    CREATE INDEX IF NOT EXISTS validation_work_open ON codaf.validation_work (state, due_at)
    WHERE state IN ('waiting', 'ready', 'running')
    """,
    # Append-only. `work_id` has no foreign key: a partner's claim is `claim-<uuid4>`.
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_observations (
        observation_id BIGSERIAL PRIMARY KEY,
        observation_key TEXT NOT NULL UNIQUE,
        cycle_id TEXT NOT NULL REFERENCES codaf.validation_cycles (cycle_id),
        {_OWNED},
        item_id TEXT NOT NULL,
        source TEXT NOT NULL
            CHECK (source IN ('repo', 'log', 'demo', 'diagram', 'document', 'partner')),
        subject TEXT NOT NULL,
        observation TEXT NOT NULL
            CHECK (observation IN ('supports', 'contradicts', 'not_found', 'unusable')),
        work_id TEXT NOT NULL,
        evidence JSONB NOT NULL,
        observed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CHECK (source <> 'partner'
            OR COALESCE(char_length(evidence ->> 'words'), 0) BETWEEN 1 AND 4000)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS validation_observations_item
    ON codaf.validation_observations (cycle_id, item_id)
    """,
    # `outbox_path` may be set before the package is written: a crash between the two must not
    # lose which volume the package went to.
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_packages (
        package_id TEXT PRIMARY KEY,
        cycle_id TEXT NOT NULL REFERENCES codaf.validation_cycles (cycle_id),
        {_OWNED},
        manifest JSONB NOT NULL,
        manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{{64}}$'),
        state TEXT NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'approved', 'written')),
        approved_at TIMESTAMPTZ,
        written_at TIMESTAMPTZ,
        outbox_path TEXT CHECK {_file_in_volume("outbox_path")},
        zip_sha256 TEXT CHECK (zip_sha256 ~ '^[0-9a-f]{{64}}$'),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CHECK (state = 'draft' OR approved_at IS NOT NULL),
        CHECK (state <> 'written' OR (written_at IS NOT NULL AND outbox_path IS NOT NULL
            AND zip_sha256 IS NOT NULL))
    )
    """,
    "CREATE INDEX IF NOT EXISTS validation_packages_cycle ON codaf.validation_packages (cycle_id)",
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_alerts (
        alert_id BIGSERIAL PRIMARY KEY,
        alert_key TEXT NOT NULL UNIQUE,
        validation_id TEXT NOT NULL REFERENCES codaf.validations (validation_id),
        cycle_id TEXT NOT NULL REFERENCES codaf.validation_cycles (cycle_id),
        {_OWNED},
        kind TEXT NOT NULL CHECK (kind IN
            ('renewal_started', 'no_longer_compliant', 'needs_new_evidence', 'lapsed')),
        item_id TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        seen_at TIMESTAMPTZ
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS validation_alerts_unseen
    ON codaf.validation_alerts (validation_id) WHERE seen_at IS NULL
    """,
    # COALESCE: a CHECK that comes out NULL passes, so a missing reason would slip through
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_facts (
        cycle_id TEXT NOT NULL REFERENCES codaf.validation_cycles (cycle_id),
        fact_id TEXT NOT NULL,
        {_OWNED},
        value BOOLEAN NOT NULL,
        reason TEXT CHECK (char_length(reason) <= 1000),
        answered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (cycle_id, fact_id),
        CHECK (value OR COALESCE(reason, '') ~ '[^[:space:]]')
    )
    """,
    # Install-level, like codaf.leader: one row each, no team, launcher or factory
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_settings (
        id INT PRIMARY KEY CHECK (id = 1),
        private_volume TEXT CHECK (private_volume ~ '{_VOLUME}$'),
        outbox_volume TEXT CHECK (outbox_volume ~ '{_VOLUME}$'),
        warehouse_id TEXT,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_by TEXT,
        CHECK (private_volume <> outbox_volume)
    )
    """,
    "INSERT INTO codaf.validation_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING",
    # The validation runner's own fence: codaf.leader belongs to the worker
    """
    CREATE TABLE IF NOT EXISTS codaf.validation_leader (
        id INT PRIMARY KEY CHECK (id = 1),
        epoch BIGINT NOT NULL DEFAULT 0,
        holder TEXT,
        renewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "INSERT INTO codaf.validation_leader (id, epoch) VALUES (1, 0) ON CONFLICT (id) DO NOTHING",
)

MIGRATION_V212_SQL: tuple[str, ...] = (
    # #375: what a volume was first used for, for good. Written before the first byte goes there,
    # because a file that never gets a row (a refused or broken-off upload) may still be in it.
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_volume_roles (
        volume TEXT PRIMARY KEY CHECK (volume ~ '{_VOLUME}$'),
        role TEXT NOT NULL CHECK (role IN ('private', 'outbox')),
        first_used_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    INSERT INTO codaf.validation_volume_roles (volume, role)
    SELECT DISTINCT substring(volume_path FROM '^/Volumes/[^/]+/[^/]+/[^/]+'), 'private'
    FROM codaf.validation_files ON CONFLICT (volume) DO NOTHING
    """,
    """
    INSERT INTO codaf.validation_volume_roles (volume, role)
    SELECT DISTINCT substring(outbox_path FROM '^/Volumes/[^/]+/[^/]+/[^/]+'), 'outbox'
    FROM codaf.validation_packages WHERE outbox_path IS NOT NULL ON CONFLICT (volume) DO NOTHING
    """,
    # A package that was not sent, but may have reached outbox_path: when it was removed from there
    "ALTER TABLE codaf.validation_packages ADD COLUMN IF NOT EXISTS outbox_removed_at TIMESTAMPTZ",
)

MIGRATION_V213_SQL: tuple[str, ...] = (
    # #442: what the demo's reader wrote, kept once the partner answers the point. NULL on an
    # answered one: it was answered before this, and the reader's text may be gone.
    # withdrawn_file_id: the clip of an earlier check that this came from, which did not come along.
    # never_answered: dismissed because its clip was withdrawn, not by the partner.
    """
    ALTER TABLE codaf.validation_points
        ADD COLUMN IF NOT EXISTS reader_title TEXT
            CHECK (char_length(reader_title) BETWEEN 1 AND 200),
        ADD COLUMN IF NOT EXISTS reader_detail TEXT CHECK (char_length(reader_detail) <= 2000),
        ADD COLUMN IF NOT EXISTS withdrawn_file_id TEXT,
        ADD COLUMN IF NOT EXISTS never_answered BOOLEAN NOT NULL DEFAULT FALSE
    """,
)

MIGRATION_V214_SQL: tuple[str, ...] = (
    # #451: what the partner copied in from Databricks after a send, as they pasted it, and their
    # answer. `checklist` names `item_id`: the partner type can be changed later. `after_check` is
    # the check whose package was the last one sent. A question keeps its id in the next check.
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_questions (
        question_id TEXT NOT NULL,
        cycle_id TEXT NOT NULL REFERENCES codaf.validation_cycles (cycle_id),
        {_OWNED},
        position BIGSERIAL,
        item_id TEXT,
        checklist TEXT NOT NULL,
        words TEXT NOT NULL CHECK (char_length(words) BETWEEN 1 AND 4000),
        answer TEXT CHECK (char_length(answer) BETWEEN 1 AND 4000),
        after_check INT NOT NULL CHECK (after_check >= 1),
        added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (cycle_id, question_id)
    )
    """,
)

MIGRATION_V215_SQL: tuple[str, ...] = (
    # #510: where the partner looked at what reads like a password or a token in a file, and said it
    # is not a real one. By the file's contents, so it goes with the file into the next check. At a
    # second of a clip or on a page. Neither: the reader gave no place. `kinds`: what it looks like.
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_not_real (
        validation_id TEXT NOT NULL REFERENCES codaf.validations (validation_id),
        {_OWNED},
        sha256 TEXT NOT NULL CHECK (sha256 ~ '^[0-9a-f]{{64}}$'),
        start_s INT CHECK (start_s >= 0),
        page INT CHECK (page >= 1),
        kinds TEXT[] NOT NULL CHECK (cardinality(kinds) >= 1),
        said_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE NULLS NOT DISTINCT (validation_id, sha256, start_s, page)
    )
    """,
)

MIGRATION_V216_SQL: tuple[str, ...] = (
    # #511: when the partner said that they told Databricks of this check's package. Their own
    # word, which they can take back: the app sees nothing of it.
    """
    ALTER TABLE codaf.validation_cycles
        ADD COLUMN IF NOT EXISTS told_at TIMESTAMPTZ CHECK (told_at IS NULL OR sent_at IS NOT NULL)
    """,
)

MIGRATION_V217_SQL: tuple[str, ...] = (
    # #514: descriptions that were replaced, because an answer keeps only the hash of the one it was
    # given with (`compared.text_key`). Only as long as an answer that counts was given with it:
    # after that `words` is empty, and a row without verdicts is gone.
    # `verdicts`: by a later text and the judge (`compared.verdict_key`), what that one said of the
    # change from this text to that one, so that nobody asks twice.
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_wordings (
        validation_id TEXT NOT NULL REFERENCES codaf.validations (validation_id),
        {_OWNED},
        sha256 TEXT NOT NULL CHECK (sha256 ~ '^[0-9a-f]{{64}}$'),
        words TEXT NOT NULL CHECK (char_length(words) <= 8000),
        verdicts JSONB NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(verdicts) = 'object'),
        PRIMARY KEY (validation_id, sha256)
    )
    """,
)

# 218 belongs to an open branch (#465)
MIGRATION_V219_SQL: tuple[str, ...] = (
    # #568: the draft of the interview, which counts for nothing until the partner confirms it, and
    # the number of the recording plan. One row for each validation (`validation.interview_store`).
    # `state` "none": there is only a plan number.
    # `heard`, `asked`: the talk's own masked copy. `described`: the partner's text.
    # `base`: what was stored when the draft was saved last, so that a later change elsewhere wins.
    # `confirmed_digest`: the card that was pressed last, for as long as nothing changed after it.
    # `plan_changes`: what made the newest number. `plan_tx`: one transaction gives one number.
    f"""
    CREATE TABLE IF NOT EXISTS codaf.validation_interviews (
        validation_id TEXT PRIMARY KEY REFERENCES codaf.validations (validation_id),
        {_OWNED},
        state TEXT NOT NULL DEFAULT 'none'
            CHECK (state IN ('none', 'talking', 'ready', 'confirmed')),
        draft JSONB NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(draft) = 'object'),
        base JSONB NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(base) = 'object'),
        heard JSONB NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(heard) = 'array'),
        asked JSONB NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(asked) = 'array'),
        described TEXT CHECK (char_length(described) <= 8000),
        second_look TEXT CHECK (second_look IN ('done', 'not_run')),
        confirmed_at TIMESTAMPTZ,
        confirmed_digest TEXT,
        tip TEXT CHECK (char_length(tip) BETWEEN 1 AND 200),
        plan_number INT CHECK (plan_number >= 1),
        plan_made_at TIMESTAMPTZ,
        plan_changes JSONB NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(plan_changes) = 'array'),
        plan_tx TEXT,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CHECK ((plan_number IS NULL) = (plan_made_at IS NULL))
    )
    """,
    # Where the demo shows what the partner said no to. By the clip's contents: a copy of it in the
    # next check has another id
    """
    ALTER TABLE codaf.validation_facts
        ADD COLUMN IF NOT EXISTS shown_sha256 TEXT CHECK (shown_sha256 ~ '^[0-9a-f]{64}$'),
        ADD COLUMN IF NOT EXISTS shown_at_s DOUBLE PRECISION CHECK (shown_at_s >= 0)
    """,
    # For "Start over": what the partner had said until then stays with the check that ended
    "ALTER TABLE codaf.validation_cycles ADD COLUMN IF NOT EXISTS said_before JSONB",
    """
    ALTER TABLE codaf.validation_cycles
        DROP CONSTRAINT IF EXISTS validation_cycles_origin_check,
        ADD CONSTRAINT validation_cycles_origin_check
            CHECK (origin IN ('first', 'resubmit', 'renewal', 'start_over'))
    """,
)

# 220 is the +0 slot of its block, which is never used
MIGRATION_V221_SQL: tuple[str, ...] = (
    # #605: a validation deleted from the list. It keeps every row and file; `deleted_by` is the
    # owner who deleted it. Only `record.list_attempts` still shows it.
    """
    ALTER TABLE codaf.validations
        ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ,
        ADD COLUMN IF NOT EXISTS deleted_by TEXT
    """,
    """
    ALTER TABLE codaf.validations
        DROP CONSTRAINT IF EXISTS validations_deleted_check,
        ADD CONSTRAINT validations_deleted_check
            CHECK ((deleted_at IS NULL) = (deleted_by IS NULL))
    """,
    # One on the list for each product and type. A deleted one no longer holds its place, so the
    # partner can start it again at once. The same name, so that what names the index still holds
    "DROP INDEX IF EXISTS codaf.validations_one_per_product",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS validations_one_per_product ON codaf.validations
    (team_id, partner_name, product_name, track) NULLS NOT DISTINCT WHERE deleted_at IS NULL
    """,
    # Every read, lock and change of a validation goes through this view. `SELECT *` is fixed when
    # the view is made: a migration that adds, drops or changes a column of `validations` drops the
    # view and makes it again (tests/test_validation_soft_delete.py)
    """
    CREATE OR REPLACE VIEW codaf.live_validations AS
    SELECT * FROM codaf.validations WHERE deleted_at IS NULL
    """,
)

# --- Migration numbering (PartyFact spec §18, #137) -------------------------------------------
# Versions 1..LEGACY_MAX_VERSION predate PartyFact and are frozen: never add another one there.
# PartyFact build-plan issue N (the §18 build-plan number, NOT the GitHub issue number) appends
# versions only inside its own block ``100 + N*10 + 1 … 100 + N*10 + 9`` (issue 3 → 131…139,
# issue 4 → 141…149, issue 5 → 151…159, issue 6 → 161…169). The ``+0`` slot is never used.
# Rules: keep VERSIONED_MIGRATIONS sorted ascending, never renumber or delete an applied
# version, and never depend on another open issue's migration (blocks merge in any order; the
# runner applies every unapplied version in tuple order, so a late-merged lower version still
# runs on databases that already applied a higher one).
LEGACY_MAX_VERSION = 5
_BLOCK_BASE = 100
_BLOCK_SIZE = 10

Migration = tuple[int, str, tuple[str, ...]]


class MigrationNumberingError(ValueError):
    """VERSIONED_MIGRATIONS breaks the numbering scheme (unsorted, duplicate, or out of block)."""


def migration_block(issue_number: int) -> range:
    """Return the versions owned by PartyFact build-plan issue ``issue_number`` (§18)."""
    if issue_number < 0:
        raise ValueError(f"build-plan issue number must be >= 0, got {issue_number}")
    start = _BLOCK_BASE + issue_number * _BLOCK_SIZE + 1
    return range(start, start + _BLOCK_SIZE - 1)


def migration_block_owner(version: int) -> int | None:
    """Return the build-plan issue that owns ``version``, or None (legacy or unassigned)."""
    if version <= _BLOCK_BASE:
        return None
    issue_number, offset = divmod(version - _BLOCK_BASE, _BLOCK_SIZE)
    if offset == 0:
        return None
    return issue_number


def validate_versioned_migrations(migrations: tuple[Migration, ...]) -> None:
    """Raise MigrationNumberingError unless ``migrations`` follows the numbering scheme."""
    previous = 0
    for version, name, _statements in migrations:
        if version <= previous:
            raise MigrationNumberingError(
                f"migration {version} ({name}) must be > {previous}: keep the tuple sorted, "
                "with unique versions, and never renumber"
            )
        if version > LEGACY_MAX_VERSION and migration_block_owner(version) is None:
            raise MigrationNumberingError(
                f"migration {version} ({name}) is outside every issue block: build-plan issue "
                f"N uses {_BLOCK_BASE}+N*{_BLOCK_SIZE}+1 … +9 (versions 1–{LEGACY_MAX_VERSION} "
                "are frozen)"
            )
        previous = version


VERSIONED_MIGRATIONS: tuple[Migration, ...] = (
    (1, "core_codaf_schema", SCHEMA_SQL),
    (2, "runs_constraints_and_idempotency", MIGRATION_V2_SQL),
    (3, "llm_calls_and_run_report", MIGRATION_V3_SQL),
    (4, "conversation_genie_id_and_surface_metadata", MIGRATION_V4_SQL),
    (5, "terminal_auth_mode", MIGRATION_V5_SQL),
    # PartyFact blocks go below, in ascending order (see the numbering rules above).
    (111, "cred_key_checks", MIGRATION_V111_SQL),
    (131, "install_owner", MIGRATION_V131_SQL),
    (151, "sandbox_attempts", MIGRATION_V151_SQL),
    (152, "sandbox_attempts_omni_ids", MIGRATION_V152_SQL),
    (153, "reusable_sandboxes", MIGRATION_V153_SQL),
    (171, "events_run_indexes", MIGRATION_V171_SQL),
    (172, "run_approval_requests", MIGRATION_V172_SQL),
    (173, "judge_flag_dismissals", MIGRATION_V173_SQL),
    (174, "run_archive_and_deletions", MIGRATION_V174_SQL),
    (181, "mcp_write_approval_service", MIGRATION_V181_SQL),
    (182, "conversation_summaries", MIGRATION_V182_SQL),
    (183, "chat_ticket_and_run_intent", MIGRATION_V183_SQL),
    (184, "floor_turn_links_and_pr_state", MIGRATION_V184_SQL),
    (185, "factory_repo_owner_name", MIGRATION_V185_SQL),
    (186, "factory_config_drop_mcp_services", MIGRATION_V186_SQL),
    (187, "conversations_per_owner", MIGRATION_V187_SQL),
    (191, "skills_settings_and_additions", MIGRATION_V191_SQL),
    (192, "builtin_skills_pack", MIGRATION_V192_SQL),
    (193, "open_chats", MIGRATION_V193_SQL),
    (194, "worker_messages", MIGRATION_V194_SQL),
    (195, "message_and_proposal_via", MIGRATION_V195_SQL),
    (211, "validation_record", MIGRATION_V211_SQL),
    (212, "validation_volume_roles", MIGRATION_V212_SQL),
    (213, "validation_point_reader_text", MIGRATION_V213_SQL),
    (214, "validation_questions", MIGRATION_V214_SQL),
    (215, "validation_not_real", MIGRATION_V215_SQL),
    (216, "validation_told_databricks", MIGRATION_V216_SQL),
    (217, "validation_wordings", MIGRATION_V217_SQL),
    (219, "validation_interviews", MIGRATION_V219_SQL),
    (221, "validation_soft_delete", MIGRATION_V221_SQL),
)


class SchemaOfAnotherInstallError(RuntimeError):
    """The ``codaf`` schema holds another role's objects, or lets this one create nothing (#448)."""

    def __init__(self) -> None:
        # Shown under "Details for support" to anyone who opens the app: no role or database name
        super().__init__(
            "In this database, another Postgres role owns the codaf schema or something in it. "
            "PartyFact changed nothing and did not give itself access. To use the old data in "
            "this app instead, someone allowed to must run REASSIGN OWNED BY <old role> TO <app "
            "role> in this database (changing the owner of the schema alone is not enough), and "
            "this app must be able to read the old encryption key."
        )


# Every kind of object the migrations could make. A table's row type and a view's rule share its
# owner. 'USAGE' counts a role this one is a member of only if it inherits from it.
_NOT_OUR_SCHEMA_SQL = """
    WITH ns AS (SELECT oid, nspowner FROM pg_namespace WHERE nspname = 'codaf'),
    owners AS (
        SELECT relowner AS owner FROM pg_class JOIN ns ON relnamespace = ns.oid
        UNION SELECT proowner FROM pg_proc JOIN ns ON pronamespace = ns.oid
        UNION SELECT typowner FROM pg_type JOIN ns ON typnamespace = ns.oid
    )
    SELECT EXISTS (SELECT 1 FROM owners WHERE NOT pg_has_role(current_user, owner, 'USAGE'))
        OR EXISTS (
            SELECT 1 FROM ns
            WHERE NOT pg_has_role(current_user, nspowner, 'USAGE')
              AND NOT (has_schema_privilege(current_user, oid, 'CREATE')
                       AND has_schema_privilege(current_user, oid, 'USAGE'))
        )
"""


async def refuse_schema_of_another_install(conn: psycopg.AsyncConnection) -> None:
    """Raise when something in the ``codaf`` schema is not this role's, or we may not use it.

    What is in it decides, not who made it: an admin may have made the schema for this app.
    Ownership, not access: each app has its own service principal and owns what it creates, and
    an app that was merely granted access would share, and overwrite, another app's record.
    """
    cur = await conn.execute(_NOT_OUR_SCHEMA_SQL)
    row = await cur.fetchone()
    if row is None or row[0]:
        raise SchemaOfAnotherInstallError


async def run_migrations(
    conn: psycopg.AsyncConnection,
    *,
    app_sp_role: str | None = None,
    hmac_backfill: tuple[str, bytes] | None = None,
) -> None:
    """Apply versioned schema migrations (per-version tx + lock_timeout) under advisory lock.

    Raises :class:`SchemaOfAnotherInstallError`, with nothing changed, when the schema belongs to
    another install. Checked under the lock: two new installs may start on one database at once.
    """
    validate_versioned_migrations(VERSIONED_MIGRATIONS)
    await conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_ADVISORY_LOCK_KEY,))
    try:
        await refuse_schema_of_another_install(conn)
        await conn.execute("CREATE SCHEMA IF NOT EXISTS codaf")
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS codaf.schema_migrations (
                version INT PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur = await conn.execute("SELECT version FROM codaf.schema_migrations")
        applied = {int(r[0]) for r in await cur.fetchall()}

        for version, name, statements in VERSIONED_MIGRATIONS:
            if version in applied:
                continue
            async with conn.transaction():
                await conn.execute("SET LOCAL lock_timeout = '5s'")
                for stmt in statements:
                    await conn.execute(stmt)
                await conn.execute(
                    """
                    INSERT INTO codaf.schema_migrations (version, name)
                    VALUES (%s, %s)
                    ON CONFLICT (version) DO NOTHING
                    """,
                    (version, name),
                )

        if hmac_backfill is not None:
            await backfill_row_hmacs(
                conn, active_key_id=hmac_backfill[0], hmac_key=hmac_backfill[1]
            )
        if app_sp_role:
            await apply_and_verify_grants(conn, app_sp_role)
    finally:
        await conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_ADVISORY_LOCK_KEY,))


def grant_app_sp_only_sql(app_sp_role: str) -> str:
    """Return explicit SQL revoking PUBLIC DML and granting codaf.* exclusively to app_sp_role."""
    if not _ROLE_RE.match(app_sp_role):
        msg = f"Invalid Postgres role identifier: {app_sp_role!r}"
        raise ValueError(msg)
    quoted = f'"{app_sp_role}"'
    return "\n".join(
        [
            "REVOKE ALL ON SCHEMA codaf FROM PUBLIC;",
            "REVOKE ALL ON ALL TABLES IN SCHEMA codaf FROM PUBLIC;",
            "REVOKE ALL ON ALL SEQUENCES IN SCHEMA codaf FROM PUBLIC;",
            f"GRANT USAGE ON SCHEMA codaf TO {quoted};",
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA codaf TO {quoted};",
            f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA codaf TO {quoted};",
        ]
    )


async def apply_and_verify_grants(
    conn: psycopg.AsyncConnection,
    app_sp_role: str,
) -> dict[str, object]:
    """Execute app-SP-only grants and verify via information_schema.role_table_grants (#41)."""
    for stmt in grant_app_sp_only_sql(app_sp_role).splitlines():
        cleaned = stmt.strip()
        if cleaned:
            await conn.execute(cleaned)

    pub_cur = await conn.execute(
        """
        SELECT COUNT(*)
        FROM information_schema.role_table_grants
        WHERE table_schema = 'codaf' AND grantee = 'PUBLIC'
        """
    )
    pub_row = await pub_cur.fetchone()
    public_grants = int(pub_row[0]) if pub_row else 0
    if public_grants != 0:
        raise RuntimeError(
            f"Lakebase grant self-check failed: PUBLIC still holds {public_grants} grants on codaf"
        )

    sp_cur = await conn.execute(
        """
        SELECT COUNT(DISTINCT table_name)
        FROM information_schema.role_table_grants
        WHERE table_schema = 'codaf'
          AND grantee = %s
          AND privilege_type IN ('SELECT', 'INSERT', 'UPDATE', 'DELETE')
        """,
        (app_sp_role,),
    )
    sp_row = await sp_cur.fetchone()
    sp_tables = int(sp_row[0]) if sp_row else 0
    if sp_tables < len(EXPECTED_TABLES):
        raise RuntimeError(
            f"Lakebase grant self-check failed: role {app_sp_role!r} only granted on "
            f"{sp_tables}/{len(EXPECTED_TABLES)} codaf tables"
        )
    return {
        "app_sp_role": app_sp_role,
        "public_table_grants": public_grants,
        "sp_tables_verified": sp_tables,
    }
