"""WebAuthn registration, challenge issuance, and single-use WS step-up ticket endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf.auth.webauthn import MAX_CHALLENGE_TTL_SECONDS, WebAuthnError, WebAuthnService

router = APIRouter(prefix="/api/auth/webauthn", tags=["webauthn"])


class ChallengeRequest(BaseModel):
    method: str = Field(min_length=3, max_length=10)
    path_with_query: str = Field(min_length=1, max_length=1024)
    body_sha256: str = Field(min_length=64, max_length=64)
    ttl_seconds: int = Field(default=MAX_CHALLENGE_TTL_SECONDS, ge=1, le=MAX_CHALLENGE_TTL_SECONDS)


class RegisterCredentialRequest(BaseModel):
    credential_id: str = Field(min_length=1, max_length=512)
    public_key_pem: str = Field(min_length=32, max_length=8192)
    setup_code: str | None = None
    step_up_assertion: dict[str, Any] | None = None


class WsTicketRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)


@router.get("/credentials")
async def list_credentials(request: Request) -> dict[str, object]:
    """List registered WebAuthn passkey metadata for the authenticated owner."""
    svc: WebAuthnService = request.app.state.webauthn
    owner_user = str(request.scope["state"]["owner_user"])
    creds = await svc.store.list_credentials(owner_user)
    return {
        "rp_id": svc.settings.app_host,
        "count": len(creds),
        "credentials": [
            {"credential_id": c.cred_id, "sign_count": c.sign_count}
            for c in creds
        ],
    }


@router.post("/challenge")
async def create_challenge(payload: ChallengeRequest, request: Request) -> dict[str, object]:
    svc: WebAuthnService = request.app.state.webauthn
    owner_user = str(request.scope["state"]["owner_user"])
    issued = svc.issue_challenge(
        owner_user=owner_user,
        method=payload.method,
        path_with_query=payload.path_with_query,
        body_sha256=payload.body_sha256,
        ttl_seconds=payload.ttl_seconds,
    )
    return {
        "challenge": issued.challenge,
        "rp_id": svc.settings.app_host,
        "expires_at": issued.expires_at,
    }


@router.post("/register")
async def register_credential(
    payload: RegisterCredentialRequest,
    request: Request,
) -> dict[str, object]:
    svc: WebAuthnService = request.app.state.webauthn
    owner_user = str(request.scope["state"]["owner_user"])
    existing = await svc.store.list_credentials(owner_user)

    step_up_ok = False
    if existing:
        if payload.step_up_assertion is None:
            raise HTTPException(
                status_code=403,
                detail="Adding another credential requires an existing WebAuthn assertion",
            )
        query = request.scope.get("query_string", b"").decode("latin1")
        path_q = f"{request.url.path}?{query}" if query else request.url.path
        body_hash = str(request.scope["state"].get("raw_body_sha256", ""))
        try:
            await svc.verify_assertion(
                owner_user=owner_user,
                method="POST",
                path_with_query=path_q,
                body_sha256=body_hash,
                assertion=payload.step_up_assertion,
            )
        except WebAuthnError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        step_up_ok = True

    try:
        cred = await svc.register_credential(
            owner_user=owner_user,
            cred_id=payload.credential_id,
            public_key_pem=payload.public_key_pem.encode("utf-8"),
            setup_code=payload.setup_code,
            step_up_verified=step_up_ok,
        )
    except WebAuthnError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return {"credential_id": cred.cred_id, "registered": True}


@router.post("/ws-ticket")
async def mint_ws_ticket(payload: WsTicketRequest, request: Request) -> dict[str, object]:
    """Protected by DefaultDenyWebAuthnMiddleware; mints single-use WS ticket bound to session."""
    svc: WebAuthnService = request.app.state.webauthn
    owner_user = str(request.scope["state"]["owner_user"])
    ticket = svc.mint_ws_ticket(owner_user=owner_user, session_id=payload.session_id)
    return {"ws_ticket": ticket, "session_id": payload.session_id}
