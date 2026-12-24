"""Operational Postgres repositories for factories, SKIP LOCKED intake, runs, and events."""

from __future__ import annotations

import json
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, Field, field_validator

from codaf.github.public_repo import owner_name
from codaf.skills.partner import Track

# #205: every run goes to a Sandbox. FactoryRepo.upsert_factory, the only writer of factory configs,
# refuses in_app; POST /api/factories turns this into its 422 detail.
IN_APP_REMOVED = (
    "execution_target 'in_app' was removed: every run goes to a Sandbox. "
    "Use execution_target 'sandbox'."
)


class RemovedTargetError(ValueError):
    """A factory config names the in_app target, which was removed (#205)."""


class FactoryConfig(BaseModel):
    """Versioned factory configuration a client sends (workers load no factory MCP services)."""

    # The 5 required fields of the v4 spec, and what POST /api/factories takes. mcp_services went
    # in #278: no worker loaded it (#259) and #274 took it out of the contract. Unknown keys are
    # ignored, so an old client that still sends it, or a row saved before migration 186, parses.

    intent: str = Field(min_length=1)
    repo: str = Field(min_length=1)
    default_branch: str = Field(default="main", min_length=1)
    skills: list[str] = Field(default_factory=list)
    # Always "sandbox" since #205. "in_app" still parses, for configs saved before #205 (the worker
    # fails their queued runs before parsing them) and for the committed contract, which drops the
    # enum member only in a contract-first PR (removing one is breaking, #204). Writes refuse it.
    execution_target: Literal["sandbox", "in_app"] = "sandbox"
    harness: Literal["claude", "codex"] = "claude"
    engine: Literal["superpowers", "omc-autopilot", "omc-ultragoal", "omc-ralph"] = "superpowers"
    wall_clock_limit_minutes: int = Field(default=240, ge=5, lt=1440)
    max_concurrency: int = Field(default=4, ge=1, le=20)
    daily_spend_cap_usd: float = Field(default=25.0, gt=0)
    allowed_paths: list[str] = Field(default_factory=lambda: ["**"])
    # Validation track (#181): picks the workers' partner skills (none: all 18, #334) and the
    # evidence-pack template (none: no pack).
    track: Track | None = None
    # Evidence-pack file names (#181, PIRR "NN — Partner — Doc type — TPS-XXXX"); the partner
    # defaults to the repo owner and the TPS suffix is left out when unset.
    partner_name: str | None = Field(default=None, max_length=80)
    tps_ticket: str | None = Field(default=None, pattern=r"^TPS-[0-9]{1,8}$")

    @field_validator("repo")
    @classmethod
    def _repo_as_owner_name(cls, repo: str) -> str:
        """#282: a GitHub URL becomes ``owner/name`` on every write and on the worker's read (a
        config saved before migration 185), since GitHub's REST paths and the views need it."""
        return owner_name(repo)


class FactoryRepo:
    """CRUD and versioning for codaf.factories."""

    def __init__(self, conn: psycopg.AsyncConnection) -> None:
        self._conn = conn

    async def upsert_factory(
        self,
        *,
        factory_id: str,
        team_id: str,
        launched_by: str,
        owner: str,
        name: str,
        config: FactoryConfig,
    ) -> dict[str, Any]:
        if config.execution_target == "in_app":
            raise RemovedTargetError(IN_APP_REMOVED)
        payload = json.dumps(config.model_dump())
        cur = await self._conn.execute(
            """
            INSERT INTO codaf.factories
              (factory_id, team_id, launched_by, owner, name, config, config_version)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, 1)
            ON CONFLICT (factory_id) DO UPDATE
            SET name = EXCLUDED.name,
                config = EXCLUDED.config,
                config_version = codaf.factories.config_version + 1,
                updated_at = NOW()
            RETURNING factory_id, team_id, launched_by, owner, name, config, config_version
            """,
            (factory_id, team_id, launched_by, owner, name, payload),
        )
        row = await cur.fetchone()
        assert row is not None
        return {
            "factory_id": row[0],
            "team_id": row[1],
            "launched_by": row[2],
            "owner": row[3],
            "name": row[4],
            "config": row[5],
            "config_version": int(row[6]),
        }

    async def insert_factory(
        self,
        *,
        factory_id: str,
        team_id: str,
        owner: str,
        name: str,
        config: FactoryConfig,
    ) -> dict[str, Any] | None:
        """Create a factory, or return None when ``factory_id`` exists: never changes one (#221,
        the path ``dispatch_run`` uses; ``upsert_factory`` is the owner's own edit)."""
        if config.execution_target == "in_app":
            raise RemovedTargetError(IN_APP_REMOVED)
        cur = await self._conn.execute(
            """
            INSERT INTO codaf.factories
              (factory_id, team_id, launched_by, owner, name, config, config_version)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, 1)
            ON CONFLICT (factory_id) DO NOTHING
            RETURNING factory_id, team_id, launched_by, owner, name, config, config_version
            """,
            (factory_id, team_id, owner, owner, name, json.dumps(config.model_dump())),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        return dict(
            zip(
                ("factory_id", "team_id", "launched_by", "owner", "name", "config"),
                row[:6],
                strict=True,
            ),
            config_version=int(row[6]),
        )

    async def list_factories(self, owner: str | None = None) -> list[dict[str, Any]]:
        if owner is None:
            cur = await self._conn.execute(
                """
                SELECT factory_id, team_id, launched_by, owner, name, config, config_version
                FROM codaf.factories
                ORDER BY created_at ASC
                """
            )
        else:
            cur = await self._conn.execute(
                """
                SELECT factory_id, team_id, launched_by, owner, name, config, config_version
                FROM codaf.factories
                WHERE owner = %s
                ORDER BY created_at ASC
                """,
                (owner,),
            )
        rows = await cur.fetchall()
        return [
            {
                "factory_id": r[0],
                "team_id": r[1],
                "launched_by": r[2],
                "owner": r[3],
                "name": r[4],
                "config": r[5],
                "config_version": int(r[6]),
            }
            for r in rows
        ]

    async def get_factory(self, factory_id: str) -> dict[str, Any] | None:
        cur = await self._conn.execute(
            """
            SELECT factory_id, team_id, launched_by, owner, name, config, config_version
            FROM codaf.factories
            WHERE factory_id = %s
            """,
            (factory_id,),
        )
        r = await cur.fetchone()
        if r is None:
            return None
        return {
            "factory_id": r[0],
            "team_id": r[1],
            "launched_by": r[2],
            "owner": r[3],
            "name": r[4],
            "config": r[5],
            "config_version": int(r[6]),
        }


# `dispatch_run` proposals (#182, #184): resolved only by the owner in Needs you
MAIN_AGENT_INTAKE_SOURCE = "main_agent"
MAX_PROPOSAL_ISSUES = 50
# Pending proposals at once: Needs you lists exactly this many, so none is hidden
MAX_PENDING_PROPOSALS = 50
# #221: a run the owner asks for in chat (`dispatch_run(repo, intent)`) has no GitHub issue. Its
# ticket is numbered above every real issue number, so (factory_id, issue_number) stays unique and
# the approval and Gate path is unchanged; issue links and `Closes #N` skip these numbers.
CHAT_ISSUE_BASE = 900_000_000


def is_chat_issue(issue_number: int) -> bool:
    """True for a chat ticket's number, which names no GitHub issue."""
    return issue_number > CHAT_ISSUE_BASE


class IntakeRepo:
    """Intake queue with atomic FOR UPDATE SKIP LOCKED claiming."""

    def __init__(self, conn: psycopg.AsyncConnection) -> None:
        self._conn = conn

    async def enqueue(
        self,
        *,
        team_id: str,
        launched_by: str,
        factory_id: str,
        source: str,
        body: str,
        turn_id: str | None = None,
        via: str | None = None,
        mcp_client: str | None = None,
    ) -> int:
        """``via`` (#346): where a proposal came in, ``app`` or ``mcp``, with the MCP client's
        self-reported name."""
        cur = await self._conn.execute(
            """
            INSERT INTO codaf.intake
              (team_id, launched_by, factory_id, source, body, state, turn_id, via, mcp_client)
            VALUES (%s, %s, %s, %s, %s, 'queued', %s, %s, %s)
            RETURNING intake_id
            """,
            (team_id, launched_by, factory_id, source, body, turn_id, via, mcp_client),
        )
        row = await cur.fetchone()
        assert row is not None
        return int(row[0])

    async def claim_next(self) -> dict[str, Any] | None:
        """Claim the oldest queued row, never a main-agent proposal (only the owner resolves it)."""
        cur = await self._conn.execute(
            """
            WITH next_item AS (
                SELECT intake_id
                FROM codaf.intake
                WHERE state = 'queued' AND source <> %s
                ORDER BY intake_id ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE codaf.intake i
            SET state = 'claimed', claimed_at = NOW()
            FROM next_item n
            WHERE i.intake_id = n.intake_id
            RETURNING i.intake_id, i.team_id, i.launched_by, i.factory_id, i.source, i.body, i.state
            """,
            (MAIN_AGENT_INTAKE_SOURCE,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        return {
            "intake_id": int(row[0]),
            "team_id": row[1],
            "launched_by": row[2],
            "factory_id": row[3],
            "source": row[4],
            "body": row[5],
            "state": row[6],
        }


class RunEventRepo:
    """Fenced CAS run transitions (joined on codaf.leader) and append-only event log."""

    def __init__(self, conn: psycopg.AsyncConnection) -> None:
        self._conn = conn

    async def create_run(
        self,
        *,
        run_id: str,
        team_id: str,
        launched_by: str,
        factory_id: str,
        issue_number: int,
        target: str,
        base_sha: str,
        attempt: int = 1,
        parent_run_id: str | None = None,
    ) -> None:
        await self._conn.execute(
            """
            INSERT INTO codaf.runs
              (run_id, team_id, launched_by, factory_id, issue_number, attempt,
               parent_run_id, target, base_sha, state)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'queued')
            """,
            (
                run_id,
                team_id,
                launched_by,
                factory_id,
                issue_number,
                attempt,
                parent_run_id,
                target,
                base_sha,
            ),
        )

    async def transition_run_fenced(
        self,
        *,
        run_id: str,
        expected_state: str,
        new_state: str,
        fencing_epoch: int,
    ) -> bool:
        """Compare-and-set run state joined on singleton codaf.leader.epoch."""
        cur = await self._conn.execute(
            """
            UPDATE codaf.runs r
            SET state = %s, fencing_epoch = %s, last_event_at = NOW()
            FROM codaf.leader l
            WHERE r.run_id = %s
              AND r.state = %s
              AND l.id = 1
              AND l.epoch = %s
            RETURNING r.run_id
            """,
            (new_state, fencing_epoch, run_id, expected_state, fencing_epoch),
        )
        return (await cur.fetchone()) is not None

    async def append_event(
        self,
        *,
        team_id: str,
        launched_by: str,
        factory_id: str,
        run_id: str | None,
        source: str,
        event_type: str,
        data: dict[str, Any] | None = None,
    ) -> int:
        cur = await self._conn.execute(
            """
            INSERT INTO codaf.events
              (team_id, launched_by, factory_id, run_id, source, type, data)
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
            RETURNING event_id
            """,
            (
                team_id,
                launched_by,
                factory_id,
                run_id,
                source,
                event_type,
                json.dumps(data or {}),
            ),
        )
        row = await cur.fetchone()
        assert row is not None
        return int(row[0])
