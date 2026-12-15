"""GitHub TicketService: mirror reconciliation (GitHub wins) and preference-aware LLM drafting."""

from __future__ import annotations

import json
from typing import Any

import psycopg

from codaf.github.client import GitHubClient
from codaf.github.parser import (
    TicketDraft,
    compute_ticket_hash,
    parse_declared_paths,
    parse_depends_on,
    render_ticket_body,
)
from codaf.llm.client import LLMClient, LLMMessage
from codaf.memory.preferences import PreferenceStore


class TicketService:
    """Reconciles codaf.tickets with GitHub (GitHub wins) and drafts candidate tickets."""

    def __init__(
        self,
        *,
        conn: psycopg.AsyncConnection,
        gh: GitHubClient | None,
        llm: LLMClient,
        prefs: PreferenceStore,
    ) -> None:
        self._conn = conn
        self._gh = gh
        self._llm = llm
        self._prefs = prefs

    async def sync_factory_tickets(
        self,
        *,
        factory_id: str,
        repo: str,
        team_id: str,
        launched_by: str,
    ) -> list[dict[str, Any]]:
        """Pull open GitHub issues and overwrite mirror metadata (GitHub always wins)."""
        if self._gh is None:
            raise RuntimeError("GitHubClient is required for ticket sync")
        issues = await self._gh.list_open_issues(repo)
        synced: list[dict[str, Any]] = []
        for issue in issues:
            num = int(issue["number"])
            title = str(issue.get("title") or "")
            body = str(issue.get("body") or "")
            body_hash = compute_ticket_hash(title, body)
            depends_on = parse_depends_on(body)
            paths = parse_declared_paths(body)

            cur = await self._conn.execute(
                """
                INSERT INTO codaf.tickets
                  (factory_id, issue_number, team_id, launched_by, title,
                   body_hash, depends_on, paths)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (factory_id, issue_number) DO UPDATE
                SET title = EXCLUDED.title,
                    body_hash = EXCLUDED.body_hash,
                    depends_on = EXCLUDED.depends_on,
                    paths = EXCLUDED.paths,
                    updated_at = NOW()
                RETURNING factory_id, issue_number, title, body_hash,
                          depends_on, paths, gate_state, approved_by, approved_body_hash
                """,
                (factory_id, num, team_id, launched_by, title, body_hash, depends_on, paths),
            )
            r = await cur.fetchone()
            assert r is not None
            synced.append(
                {
                    "factory_id": r[0],
                    "issue_number": int(r[1]),
                    "title": r[2],
                    "body_hash": r[3],
                    "depends_on": list(r[4] or []),
                    "paths": list(r[5] or []),
                    "gate_state": r[6],
                    "approved_by": r[7],
                    # Same rule as the Attention Queue: unapproved, or edited since approval
                    "needs_approval": r[7] is None or r[8] != r[3],
                }
            )
        return synced

    async def draft_tickets(
        self,
        *,
        owner: str,
        factory_id: str,
        factory_intent: str,
        user_request: str,
        obo_token: str | None = None,
    ) -> list[dict[str, Any]]:
        """Draft structured candidate tickets via LLMClient without writing to GitHub."""
        pref_ctx = await self._prefs.format_prompt_context(owner=owner, factory_id=factory_id)
        system_prompt = (
            "You are CoDAF's ticket planner. Return a JSON array of objects with keys: "
            "title, goal, acceptance_criteria (list[str]), declared_paths (list[str]), "
            "depends_on (list[int])."
        )
        if pref_ctx:
            system_prompt = f"{system_prompt}\n\n{pref_ctx}"

        resp = await self._llm.complete(
            [
                LLMMessage(role="system", content=system_prompt),
                LLMMessage(
                    role="user",
                    content=f"Factory intent: {factory_intent}\nRequest: {user_request}",
                ),
            ],
            obo_token=obo_token,
        )
        raw_items = json.loads(resp.content)
        out: list[dict[str, Any]] = []
        for item in raw_items:
            draft = TicketDraft(
                title=str(item["title"]),
                goal=str(item.get("goal") or ""),
                acceptance_criteria=[str(x) for x in item.get("acceptance_criteria") or []],
                declared_paths=[str(x) for x in item.get("declared_paths") or []],
                depends_on=[int(x) for x in item.get("depends_on") or []],
            )
            body = render_ticket_body(draft)
            out.append(
                {
                    "title": draft.title,
                    "body": body,
                    "body_hash": compute_ticket_hash(draft.title, body),
                    "declared_paths": draft.declared_paths,
                    "depends_on": draft.depends_on,
                }
            )
        return out
