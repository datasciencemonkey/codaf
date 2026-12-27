"""Fail-closed configuration and startup validation for CoDAF."""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from urllib.parse import urlparse

_APP_HOST_WS_ID_RE = re.compile(r"-(\d+)\.[a-z0-9-]+\.databricksapps\.com$", re.IGNORECASE)

_VOLUME_RE = re.compile(r"/Volumes/([A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+)")

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


# #217: how a Sandbox run's agent runs: `claude -p` (headless) or an Omnigent session (omni).
WORKER_MODE_CHOICES: tuple[str, ...] = ("headless", "omni")


class ConfigurationError(ValueError):
    """Raised when CoDAF startup settings violate a security invariant."""


class PeerPolicy(StrEnum):
    """Controls how the main TCP listener treats peer client IP addresses."""

    REJECT_LOCAL = "reject_local"
    ALLOW_CIDRS = "allow_cidrs"
    OFF = "off"


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_cidrs(raw: str | None) -> tuple[IPNetwork, ...]:
    if not raw:
        return ()
    nets: list[IPNetwork] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        try:
            nets.append(ipaddress.ip_network(token, strict=False))
        except ValueError as exc:
            msg = f"Invalid CIDR in CODAF_ALLOWED_PEER_CIDRS: {token!r}"
            raise ConfigurationError(msg) from exc
    return tuple(nets)


def _parse_origins(raw: str | None, app_host: str) -> tuple[str, ...]:
    if raw:
        return tuple(o.strip().rstrip("/") for o in raw.split(",") if o.strip())
    if app_host:
        return (f"https://{app_host}",)
    return ()


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime settings for a CoDAF Industry instance."""

    # Empty = runtime owner binding (#189): the app's creator claims the install at first visit
    # (codaf.auth.install_owner). Set (a DAB deploy, or dev mode) = this owner, fixed.
    owner_user: str
    dev_mode: bool = False
    peer_policy: PeerPolicy = PeerPolicy.REJECT_LOCAL
    allowed_peer_cidrs: tuple[IPNetwork, ...] = ()
    app_host: str = "localhost"
    allowed_origins: tuple[str, ...] = ()
    # A placeholder until the runtime derives the install's stable secret from the persisted
    # credential key (#336, codaf.runtime.bootstrap_runtime); CODAF_CSRF_SECRET pins it instead.
    csrf_secret: str = field(repr=False, default_factory=lambda: secrets.token_hex(32))
    csrf_secret_pinned: bool = False
    path_a_socket: str = "/tmp/codaf-run/path-a.sock"  # noqa: S108
    bind_host: str = "0.0.0.0"  # noqa: S104
    bind_port: int = 8000
    build_variant: str = "marketplace"
    # #373: the edition. Off (the default, and every Marketplace build) is the validation app:
    # the developer routes, agent tools, worker and loopback listener do not exist.
    developer_mode: bool = False
    max_body_bytes: int = 1_048_576
    jwks_url: str | None = None
    jwks_issuer: str | None = None
    jwks_audience: str | None = None
    jwks_subject: str | None = None
    workspace_id: str | None = None
    allow_unverified_proxy: bool = False
    enable_terminal: bool = False
    # #348: Open terminal on runs (WS /ws/runs/{run_id}/terminal). Labs only: refused at boot on
    # a Marketplace build (``CODAF_BUILD_VARIANT=marketplace``).
    enable_run_terminal: bool = False
    enable_omnigent_host: bool = False
    # #217: CODAF_WORKER_MODE (WORKER_MODE_CHOICES). The dev target runs omni.
    worker_mode: str = "headless"
    # #375: a bundle deploy may set the validation volumes. None: chosen on the settings screen.
    validation_private_volume: str | None = None
    validation_outbox_volume: str | None = None



def _parse_validation_volumes(source: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """In the form of ``validation.record.parse_volume``, which core may not import (a test
    compares the two)."""
    found: list[str | None] = []
    for name in ("CODAF_VALIDATION_PRIVATE_VOLUME", "CODAF_VALIDATION_OUTBOX_VOLUME"):
        raw = (source.get(name) or "").strip()
        if raw == "unconfigured":  # the bundle's default: a bundle refuses an empty value
            raw = ""
        match = _VOLUME_RE.fullmatch(raw)
        if raw and match is None:
            raise ConfigurationError(
                f"{name} must be /Volumes/<catalog>/<schema>/<volume> (got {raw!r})"
            )
        found.append("/Volumes/" + match[1].lower() if match else None)
    private, outbox = found
    if private is not None and private == outbox:
        raise ConfigurationError(
            "CODAF_VALIDATION_PRIVATE_VOLUME and CODAF_VALIDATION_OUTBOX_VOLUME must be two "
            "different volumes."
        )
    return private, outbox


def load_settings(env: Mapping[str, Any] | None = None) -> Settings:
    """Load and fail-closed validate CoDAF settings from environment."""
    source: Mapping[str, Any] = os.environ if env is None else env

    dev_mode = _parse_bool(source.get("CODAF_DEV_MODE"), default=False)
    in_databricks_apps = any(
        bool(source.get(key)) for key in ("DATABRICKS_APP_NAME", "DATABRICKS_APP_PORT")
    )
    if dev_mode and in_databricks_apps:
        raise ConfigurationError(
            "CODAF_DEV_MODE=true is forbidden when DATABRICKS_APP_* runtime variables are present."
        )

    # #189: boot never fails closed on a missing owner. Without CODAF_OWNER_USER (a Marketplace
    # or Labs install cannot pass variables) the owner is bound at runtime: until the app's
    # creator claims the install, every route except the claim screen and health returns 403.
    owner_user = (source.get("CODAF_OWNER_USER") or "").strip()
    if not owner_user and dev_mode:
        owner_user = "dev-owner"

    raw_policy = (source.get("CODAF_PEER_POLICY") or PeerPolicy.REJECT_LOCAL.value).strip().lower()
    try:
        peer_policy = PeerPolicy(raw_policy)
    except ValueError as exc:
        raise ConfigurationError(f"Invalid CODAF_PEER_POLICY: {raw_policy!r}") from exc

    allowed_peer_cidrs = _parse_cidrs(source.get("CODAF_ALLOWED_PEER_CIDRS"))
    if peer_policy is PeerPolicy.ALLOW_CIDRS and not allowed_peer_cidrs:
        raise ConfigurationError(
            "CODAF_ALLOWED_PEER_CIDRS must be non-empty when CODAF_PEER_POLICY=allow_cidrs."
        )

    raw_app_host = (source.get("CODAF_APP_HOST") or "").strip()
    if not raw_app_host or raw_app_host.lower() == "auto":
        raw_app_url = (source.get("DATABRICKS_APP_URL") or "").strip()
        if raw_app_url:
            parsed_url = urlparse(raw_app_url)
            raw_app_host = (parsed_url.hostname or "").strip()
        elif raw_app_host.lower() == "auto":
            raw_app_host = ""
    app_host = raw_app_host or ("localhost" if dev_mode else "")
    if not app_host and not dev_mode:
        raise ConfigurationError(
            "CODAF_APP_HOST (or DATABRICKS_APP_URL) must be set in production for "
            "the Origin check and CSP."
        )

    allowed_origins = _parse_origins(source.get("CODAF_ALLOWED_ORIGINS"), app_host)
    if dev_mode and not source.get("CODAF_ALLOWED_ORIGINS"):
        allowed_origins = (
            "http://localhost:8000",
            "http://localhost:5173",
            "http://127.0.0.1:8000",
            "http://127.0.0.1:5173",
        )

    raw_port = source.get("DATABRICKS_APP_PORT") or source.get("CODAF_PORT") or "8000"
    try:
        bind_port = int(raw_port)
    except ValueError as exc:
        raise ConfigurationError(f"Invalid port value: {raw_port!r}") from exc

    build_variant = (source.get("CODAF_BUILD_VARIANT") or "marketplace").strip().lower()
    if build_variant not in {"marketplace", "dev"}:
        raise ConfigurationError(f"Invalid CODAF_BUILD_VARIANT: {build_variant!r}")

    developer_mode = _parse_bool(source.get("CODAF_DEVELOPER_MODE"), default=False)
    if developer_mode and build_variant == "marketplace" and not dev_mode:
        raise ConfigurationError(
            "CODAF_DEVELOPER_MODE=true is forbidden in Marketplace builds: developer mode is on "
            "in labs only."
        )

    pinned_csrf_secret = (source.get("CODAF_CSRF_SECRET") or "").strip()
    csrf_secret = pinned_csrf_secret or secrets.token_hex(32)
    path_a_socket = (
        source.get("CODAF_PATH_A_SOCKET") or "/tmp/codaf-run/path-a.sock"  # noqa: S108
    ).strip()
    raw_ws_host = (source.get("DATABRICKS_HOST") or "").strip().rstrip("/")
    if raw_ws_host and not raw_ws_host.startswith(("http://", "https://")):
        raw_ws_host = f"https://{raw_ws_host}"

    # #189: JWKS defaults to `auto` (app.yaml sets none of these); an explicit value wins.
    raw_jwks_url = (source.get("CODAF_JWKS_URL") or "auto").strip()
    if raw_jwks_url.lower() == "auto":
        jwks_url = (
            f"{raw_ws_host}/oidc/.well-known/oauth-authorization-server" if raw_ws_host else None
        )
    else:
        jwks_url = raw_jwks_url or None

    raw_jwks_iss = (source.get("CODAF_JWKS_ISSUER") or "auto").strip()
    if raw_jwks_iss.lower() == "auto":
        jwks_issuer = f"{raw_ws_host}/oidc" if raw_ws_host else None
    else:
        jwks_issuer = raw_jwks_iss or None

    jwks_subject = (source.get("CODAF_JWKS_SUBJECT") or "").strip() or None

    ws_id = (source.get("DATABRICKS_WORKSPACE_ID") or "").strip()
    if not ws_id and app_host:
        m_ws = _APP_HOST_WS_ID_RE.search(app_host)
        if m_ws:
            ws_id = m_ws.group(1)

    # Databricks Apps proxy sends `<scim_user_id>@<workspace_id>` in X-Forwarded-User.
    if in_databricks_apps and owner_user.isdigit() and ws_id:
        owner_user = f"{owner_user}@{ws_id}"

    raw_jwks_aud = (source.get("CODAF_JWKS_AUDIENCE") or "auto").strip()
    if raw_jwks_aud.lower() == "auto":
        jwks_audience = ws_id or None
    else:
        jwks_audience = raw_jwks_aud or None
    allow_unverified_proxy = _parse_bool(
        source.get("CODAF_ALLOW_UNVERIFIED_PROXY"), default=False
    )
    if allow_unverified_proxy and build_variant == "marketplace" and not dev_mode:
        raise ConfigurationError(
            "CODAF_ALLOW_UNVERIFIED_PROXY=true is forbidden in Marketplace production builds."
        )
    default_local_exec = dev_mode or build_variant != "marketplace"
    enable_terminal = _parse_bool(source.get("CODAF_ENABLE_TERMINAL"), default=default_local_exec)
    enable_run_terminal = _parse_bool(source.get("CODAF_ENABLE_RUN_TERMINAL"), default=False)
    if enable_run_terminal and build_variant == "marketplace":
        raise ConfigurationError(
            "CODAF_ENABLE_RUN_TERMINAL=true is forbidden in Marketplace builds: Open terminal is "
            "on in labs only."
        )
    # #348: the app-container terminal is parked (it comes back labs-only in PR5), so its own
    # flag is reserved and cannot turn it on yet.
    if _parse_bool(source.get("CODAF_ENABLE_LOCAL_TERMINAL"), default=False):
        raise ConfigurationError(
            "CODAF_ENABLE_LOCAL_TERMINAL is reserved: the app-container terminal is parked."
        )
    enable_omnigent_host = _parse_bool(source.get("CODAF_ENABLE_OMNIGENT_HOST"), default=False)
    worker_mode = (source.get("CODAF_WORKER_MODE") or "headless").strip().lower()
    if worker_mode not in WORKER_MODE_CHOICES:
        raise ConfigurationError(
            f"CODAF_WORKER_MODE must be one of {', '.join(WORKER_MODE_CHOICES)} "
            f"(got {worker_mode!r})"
        )

    if not developer_mode:  # one switch: no developer feature's own flag survives it
        enable_terminal = enable_run_terminal = enable_omnigent_host = False

    if in_databricks_apps and not dev_mode and not jwks_url and not allow_unverified_proxy:
        raise ConfigurationError(
            "CODAF_JWKS_URL must be configured in Databricks Apps production so "
            "X-Forwarded-Access-Token is cryptographically verified."
        )
    if jwks_url and not dev_mode and (not jwks_issuer or not jwks_audience):
        raise ConfigurationError(
            "CODAF_JWKS_ISSUER and CODAF_JWKS_AUDIENCE are mandatory whenever "
            "CODAF_JWKS_URL is configured in production."
        )

    private_volume, outbox_volume = _parse_validation_volumes(source)
    return Settings(
        owner_user=owner_user,
        dev_mode=dev_mode,
        peer_policy=peer_policy,
        allowed_peer_cidrs=allowed_peer_cidrs,
        app_host=app_host,
        allowed_origins=allowed_origins,
        csrf_secret=csrf_secret,
        csrf_secret_pinned=bool(pinned_csrf_secret),
        path_a_socket=path_a_socket,
        bind_port=bind_port,
        build_variant=build_variant,
        developer_mode=developer_mode,
        jwks_url=jwks_url,
        jwks_issuer=jwks_issuer,
        jwks_audience=jwks_audience,
        jwks_subject=jwks_subject,
        workspace_id=ws_id or None,
        allow_unverified_proxy=allow_unverified_proxy,
        enable_terminal=enable_terminal,
        enable_run_terminal=enable_run_terminal,
        enable_omnigent_host=enable_omnigent_host,
        worker_mode=worker_mode,
        validation_private_volume=private_volume,
        validation_outbox_volume=outbox_volume,
    )
