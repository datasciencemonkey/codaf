"""Auto-registered Marketplace-clean /api/auth router (zero optional-plugin code in core)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from codaf.auth.secure_code import SecureCodeError, SecureCodeSignIn, sign_in_for
from codaf.worker.launch import wake_worker

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/status")
async def auth_status(request: Request) -> dict[str, Any]:
    broker = request.app.state.broker
    state = await broker.auth_state()
    ttl = await broker.remaining_ttl_seconds()
    settings = request.app.state.settings
    return {
        "auth_state": state,
        "remaining_ttl_seconds": ttl,
        "build_variant": settings.build_variant,
    }


# --- "Sign in with secure code" (PartyFact spec §6.2, #138) ------------------------------------
# Guarded like every other route by owner + JWKS + Origin + CSRF (TrustBoundaryMiddleware).
# Bodies carry only the user code, the verification URL, an opaque flow id and the session state:
# never the device code, an access token or the refresh token.


class SecureCodeConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flow_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    confirmation_code: str = Field(..., min_length=1, max_length=64, pattern=r"^[\sA-Za-z0-9-]+$")


def _secure_code_error(exc: SecureCodeError) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content={"error": exc.to_dict()})


def _secure_code(request: Request) -> SecureCodeSignIn:
    service = sign_in_for(request.app.state.broker)
    if service is None:
        raise SecureCodeError(
            "unavailable", "Secure-code sign-in isn't available on this app.", http_status=503
        )
    return service


@router.get("/secure-code", response_model=None)
async def secure_code_status(request: Request) -> dict[str, Any] | JSONResponse:
    service = sign_in_for(request.app.state.broker)
    if service is None:
        # 200, not 503: the header polls this on every page load and hides itself.
        return {"state": "unavailable", "renews_until": None, "scopes": []}
    try:
        return await service.status()
    except SecureCodeError as exc:
        return _secure_code_error(exc)


@router.post("/secure-code/start", response_model=None)
async def secure_code_start(request: Request) -> dict[str, Any] | JSONResponse:
    try:
        return await _secure_code(request).start()
    except SecureCodeError as exc:
        return _secure_code_error(exc)


@router.post("/secure-code/confirm", response_model=None)
async def secure_code_confirm(
    body: SecureCodeConfirmRequest, request: Request
) -> dict[str, Any] | JSONResponse:
    try:
        status = await _secure_code(request).confirm(body.flow_id, body.confirmation_code)
    except SecureCodeError as exc:
        return _secure_code_error(exc)
    # #302: Gate #6 holds queued runs while the sign-in is gone or short; start them now
    wake_worker(getattr(request.app.state, "worker", None))
    return status


@router.post("/secure-code/sign-out", response_model=None)
async def secure_code_sign_out(request: Request) -> dict[str, Any] | JSONResponse:
    try:
        return await _secure_code(request).sign_out()
    except SecureCodeError as exc:
        return _secure_code_error(exc)
