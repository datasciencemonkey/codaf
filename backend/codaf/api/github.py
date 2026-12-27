"""Auto-registered FastAPI router for in-memory GitHub auth, ticket drafting & mirror sync."""

from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from codaf.db.pool import request_db_connection
from codaf.db.repos import FactoryRepo
from codaf.github.client import GitHubClient
from codaf.github.errors import (
    GitHubAPIError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubTransportError,
)
from codaf.github.service import TicketService
from codaf.github.vault import (
    GitHubAlreadyConnectedError,
    GitHubAuthError,
    GitHubTokenVault,
    GitHubUnconfiguredError,
)
from codaf.llm.client import MockLLMClient
from codaf.memory.preferences import PreferenceStore
from codaf.worker.launch import wake_worker

MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(tags=["github"])


class DevicePollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flow_id: str = Field(min_length=1, max_length=256)


class DraftTicketsRequest(BaseModel):
    factory_id: str = Field(min_length=1, max_length=128)
    factory_intent: str = Field(default="", max_length=4000)
    request: str = Field(min_length=1, max_length=8000)


NETWORK_ERROR_DETAIL = "Could not reach GitHub (network error). Check connectivity and try again."
# Upstream failures that warrant a precise 429 / 502 / 504 instead of an opaque 500
_RETRYABLE_GITHUB_ERRORS = (GitHubTransportError, GitHubRateLimitError)


def _rate_limit_detail(retry_after_seconds: int | None) -> str:
    if retry_after_seconds is None:
        return "GitHub API rate limit reached — try again shortly."
    if retry_after_seconds < 60:
        return f"GitHub API rate limit reached — try again in ~{retry_after_seconds} s."
    return f"GitHub API rate limit reached — resets in ~{math.ceil(retry_after_seconds / 60)} min."


def _upstream_http_exception(
    exc: GitHubTransportError | GitHubRateLimitError, *, action: str
) -> HTTPException:
    """Map typed upstream GitHub failures to 504 / 502 / 429 with fixed, token-free details."""
    if isinstance(exc, GitHubRateLimitError):
        retry = exc.retry_after_seconds
        return HTTPException(
            status_code=429,
            detail=_rate_limit_detail(retry),
            headers={"Retry-After": str(retry)} if retry is not None else None,
        )
    if isinstance(exc, GitHubTimeoutError):
        return HTTPException(
            status_code=504,
            detail=f"GitHub timed out while {action}. Try again in a moment.",
        )
    return HTTPException(status_code=502, detail=NETWORK_ERROR_DETAIL)


def _get_vault(request: Request) -> GitHubTokenVault:
    vault = getattr(request.app.state, "github_vault", None)
    if vault is None:
        vault = GitHubTokenVault(client_id="codaf-unconfigured")
        request.app.state.github_vault = vault
    return vault


@router.get("/api/github/auth/status")
async def github_auth_status(request: Request) -> dict[str, Any]:
    return _get_vault(request).status()


@router.post("/api/github/auth/start")
async def github_auth_start(request: Request) -> dict[str, Any]:
    """Owner-guarded initiation of in-memory GitHub device flow (409 while already connected)."""
    try:
        return await _get_vault(request).start_device_flow()
    except GitHubUnconfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GitHubAlreadyConnectedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except _RETRYABLE_GITHUB_ERRORS as exc:
        raise _upstream_http_exception(exc, action="starting sign-in") from exc
    except GitHubAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/github/auth/poll")
async def github_auth_poll(payload: DevicePollRequest, request: Request) -> dict[str, Any]:
    """Non-privileged poll of a server-initiated device flow by opaque flow_id."""
    try:
        result = await _get_vault(request).poll_device_flow(payload.flow_id)
    except _RETRYABLE_GITHUB_ERRORS as exc:
        raise _upstream_http_exception(exc, action="checking sign-in") from exc
    except GitHubAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result.get("status") == "authenticated":
        # #258: the worker holds queued runs until GitHub is connected; start them now
        wake_worker(getattr(request.app.state, "worker", None))
    return result


@router.post("/api/github/auth/logout")
async def github_auth_logout(request: Request) -> dict[str, Any]:
    """Owner-guarded clear of the in-memory GitHub token."""
    _get_vault(request).clear()
    return {"authenticated": False}


@router.post("/api/tickets/draft")
async def draft_tickets_preview(payload: DraftTicketsRequest, request: Request) -> dict[str, Any]:
    """Preview-only drafting: NEVER writes to GitHub or falls back to MockLLM in prod."""
    owner = str(request.scope["state"]["owner_user"])
    obo = request.headers.get("x-forwarded-access-token")
    drafter = getattr(request.app.state, "ticket_drafter", None)
    if drafter is not None:
        try:
            drafts = await drafter.draft(
                owner_user=owner,
                factory_id=payload.factory_id,
                user_request=payload.request,
                obo_token=obo,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"factory_id": payload.factory_id, "drafts": drafts}

    llm = getattr(request.app.state, "llm_client", None)
    if llm is None:
        raise HTTPException(
            status_code=503,
            detail="Ticket drafting is not configured",
        )
    async with request_db_connection(request) as conn:
        assert conn is not None
        svc = TicketService(conn=conn, gh=None, llm=llm, prefs=PreferenceStore(conn))
        drafts = await svc.draft_tickets(
            owner=owner,
            factory_id=payload.factory_id,
            factory_intent=payload.factory_intent,
            user_request=payload.request,
            obo_token=obo,
        )
    return {"factory_id": payload.factory_id, "drafts": drafts}


@router.post("/api/github/factories/{factory_id}/sync")
async def sync_factory_tickets(factory_id: str, request: Request) -> dict[str, Any]:
    """Owner-guarded GitHub issue mirror sync into codaf.tickets."""
    vault = _get_vault(request)
    owner = str(request.scope["state"]["owner_user"])
    llm = getattr(request.app.state, "llm_client", None) or MockLLMClient(responses=["[]"])
    # Tests and local visual QA inject a mock transport; production uses the real network
    transport = getattr(request.app.state, "github_transport", None)
    async with request_db_connection(request) as conn:
        assert conn is not None
        factory = await FactoryRepo(conn).get_factory(factory_id)
        if factory is None:
            raise HTTPException(status_code=404, detail="Factory not found")
        repo = str(factory["config"]["repo"])
        svc = TicketService(
            conn=conn,
            gh=GitHubClient(vault, transport=transport),
            llm=llm,
            prefs=PreferenceStore(conn),
        )
        try:
            items = await svc.sync_factory_tickets(
                factory_id=factory_id,
                repo=repo,
                team_id=str(factory["team_id"]),
                launched_by=owner,
            )
        except GitHubAuthError as exc:
            raise HTTPException(
                status_code=401,
                detail="GitHub is not signed in. Connect GitHub in Settings to sync issues.",
            ) from exc
        except _RETRYABLE_GITHUB_ERRORS as exc:
            raise _upstream_http_exception(exc, action="syncing issues") from exc
        except GitHubAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "factory_id": factory_id,
        "repo": repo,
        "synced": len(items),
        "needs_approval": sum(1 for t in items if t["needs_approval"]),
        "tickets": items,
    }
