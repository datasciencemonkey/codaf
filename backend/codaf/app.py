"""Main CoDAF FastAPI application factory (TCP owner_browser surface)."""

from __future__ import annotations

from fastapi import FastAPI

from codaf.api.registry import register_routers
from codaf.auth.install_owner import InstallOwnerBinding
from codaf.auth.jwks import CachedJwksVerifier
from codaf.auth.middleware import JwksVerifier, TrustBoundaryMiddleware
from codaf.auth.peer import IPAddress, PeerPolicyMiddleware
from codaf.auth.webauthn import DefaultDenyWebAuthnMiddleware, WebAuthnService
from codaf.config import Settings, load_settings
from codaf.observability import (
    SecurityHeadersAndRequestIdMiddleware,
    register_error_handlers,
)
from codaf.protocols import (
    CredentialBroker,
    FakeCredentialBroker,
    InMemoryWebAuthnStore,
    WebAuthnCredentialStore,
)


def create_main_app(
    settings: Settings | None = None,
    *,
    webauthn_store: WebAuthnCredentialStore | None = None,
    broker: CredentialBroker | None = None,
    local_ips: frozenset[IPAddress] | None = None,
    jwks_verifier: JwksVerifier | None = None,
    install_owner: InstallOwnerBinding | None = None,
) -> FastAPI:
    """Assemble the main TCP FastAPI app with layered security middleware and auto-routers."""
    cfg = load_settings() if settings is None else settings
    binding = install_owner or InstallOwnerBinding.from_settings(cfg)
    store = InMemoryWebAuthnStore() if webauthn_store is None else webauthn_store
    webauthn = WebAuthnService(settings=cfg, store=store)

    app = FastAPI(
        title="CoDAF (CoDA Factory)",
        docs_url="/api/docs" if cfg.dev_mode else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if cfg.dev_mode else None,
    )
    resolved_jwks: JwksVerifier | None = jwks_verifier
    if resolved_jwks is None and not cfg.dev_mode and cfg.jwks_url:
        # No expected_sub: the middleware compares `sub` with the bound owner (#189)
        resolved_jwks = CachedJwksVerifier(
            jwks_url=cfg.jwks_url,
            expected_iss=cfg.jwks_issuer,
            expected_aud=cfg.jwks_audience,
        )

    app.state.settings = cfg
    app.state.webauthn = webauthn
    app.state.jwks_verifier = resolved_jwks
    app.state.install_owner = binding
    app.state.broker = broker or FakeCredentialBroker()
    app.state.process_hardened = False
    app.state.enforce_process_hardening = not cfg.dev_mode
    app.state.mounted_routers = register_routers(app)
    register_error_handlers(app)

    # Middleware order (Starlette wraps outside-in: last added runs first):
    # 1. SecurityHeadersAndRequestIdMiddleware (outermost — headers + X-Request-ID even on 403)
    # 2. PeerPolicyMiddleware (rejects local peers before reading headers/body)
    # 3. TrustBoundaryMiddleware (owner, JWKS, Origin, CSRF, raw body hash <= 1MB, CSP)
    # 4. DefaultDenyWebAuthnMiddleware (innermost — verifies WebAuthn using body hash + owner)
    app.add_middleware(DefaultDenyWebAuthnMiddleware, settings=cfg, webauthn=webauthn)
    app.add_middleware(
        TrustBoundaryMiddleware,
        settings=cfg,
        jwks_verifier=resolved_jwks,
        install_owner=binding,
    )
    app.add_middleware(PeerPolicyMiddleware, settings=cfg, local_ips=local_ips)
    app.add_middleware(SecurityHeadersAndRequestIdMiddleware, settings=cfg)

    return app
