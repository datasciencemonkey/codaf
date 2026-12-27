"""The install claim screen and its two API routes (#189, PartyFact spec §4).

These are the only routes, besides health, that answer before the install is claimed
(``CLAIM_PAGE_ROUTES`` / ``CLAIM_API_ROUTES`` in ``codaf.auth.middleware``). The middleware has
already verified the visitor's JWT and, for the POST, Origin and the claim-scoped CSRF token.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from codaf.auth.install_owner import InstallOwnerBinding, normalize_identity
from codaf.auth.middleware import issue_claim_csrf_token
from codaf.auth.setup_help import UNKNOWN
from codaf.claim_page import ASSETS, claim_asset, claim_page_html
from codaf.config import Settings

router = APIRouter(tags=["install"])

_NO_STORE = {"Cache-Control": "no-store"}


def _visitor(request: Request) -> tuple[InstallOwnerBinding, str, str | None]:
    state = request.scope["state"]
    sub = state.get("visitor_sub")
    return (
        request.app.state.install_owner,
        str(state.get("visitor_user") or ""),
        sub if isinstance(sub, str) else None,
    )


def _help(binding: InstallOwnerBinding, settings: Settings) -> dict[str, Any]:
    words = binding.unavailable_help or UNKNOWN
    return words.view(developer_mode=settings.developer_mode)


@router.get("/api/install/status")
async def install_status(request: Request) -> JSONResponse:
    """What this visitor may do: claim, open (it's theirs), nothing (not theirs), or wait."""
    binding, forwarded, sub = _visitor(request)
    settings: Settings = request.app.state.settings
    owner = await binding.owner()
    body: dict[str, Any] = {
        "state": "not_your_install",
        "creator": binding.creator,
        "owner": None,
        "you": normalize_identity(sub if sub is not None else forwarded),
        "reason": None,  # the technical detail, folded on the screen
        "help": None,  # what is wrong, who can fix it and the steps (codaf.auth.setup_help)
        "csrf_token": None,
    }
    if owner is not None:
        mine = owner.matches_forwarded_user(forwarded) and (
            sub is None or owner.matches_subject(sub)
        )
        body.update(state="yours" if mine else "not_your_install", owner=owner.user_name)
    elif binding.state == "unavailable":
        body.update(
            state="unavailable", reason=binding.unavailable_reason, help=_help(binding, settings)
        )
    elif binding.claimant(forwarded, sub) is not None:
        body.update(
            state="claimable", csrf_token=issue_claim_csrf_token(settings.csrf_secret, forwarded)
        )
    return JSONResponse(body, headers=_NO_STORE)


@router.post("/api/install/claim")
async def claim_install(request: Request) -> JSONResponse:
    """Claim the install for this visitor. Only the app's creator can; the database decides."""
    binding, forwarded, sub = _visitor(request)
    result = await binding.claim(forwarded_user=forwarded, verified_sub=sub)
    if result.outcome in {"claimed", "already_yours"} and result.owner is not None:
        return JSONResponse(
            {"state": "yours", "owner": result.owner.user_name}, headers=_NO_STORE
        )
    if result.outcome == "owner_fixed":
        return _error(
            409,
            "owner_fixed",
            "This install's owner was set when it was deployed, so it cannot be claimed.",
        )
    if result.outcome == "unavailable":
        return _error(
            503,
            "unavailable",
            binding.unavailable_reason or "This install cannot be claimed.",
            help=_help(binding, request.app.state.settings),
        )
    owner = result.owner.user_name if result.owner is not None else None
    return _error(
        403,
        "not_your_install",
        "Not your install. Only the person who created this app can claim it.",
        owner=owner,
    )


def _error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, **extra}},
        status_code=status,
        headers=_NO_STORE,
    )


@router.get("/claim", include_in_schema=False)
async def claim_page() -> Response:
    return Response(claim_page_html(), media_type="text/html", headers=_NO_STORE)


@router.get("/claim/claim.js", include_in_schema=False)
async def claim_script() -> Response:
    return Response(claim_asset("claim.js"), media_type=ASSETS["claim.js"], headers=_NO_STORE)


@router.get("/claim/claim.css", include_in_schema=False)
async def claim_styles() -> Response:
    return Response(claim_asset("claim.css"), media_type=ASSETS["claim.css"], headers=_NO_STORE)
