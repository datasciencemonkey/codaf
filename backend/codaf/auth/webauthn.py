"""Default-deny WebAuthn human-presence step-up backend, TOFU registration, and WS tickets."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from codaf.auth.cbor import CborError, cbor_decode, cbor_decode_prefix
from codaf.auth.middleware import MUTATING_METHODS
from codaf.config import Settings
from codaf.observability import emit_security_audit
from codaf.protocols import WebAuthnCredential, WebAuthnCredentialStore

MAX_CHALLENGE_TTL_SECONDS = 120
MAX_LIVE_CHALLENGES = 32
MAX_LIVE_WS_TICKETS = 32
MAX_CONSECUTIVE_STEPUP_FAILURES = 5
STEPUP_LOCKOUT_SECONDS = 60.0
FLAG_UP = 0x01
FLAG_UV = 0x04
FLAG_AT = 0x40

# Explicit, tested allowlist of non-privileged mutating routes exempt from WebAuthn step-up.
# Every other POST/PUT/PATCH/DELETE and every WS upgrade on the main TCP app is default-deny.
WEBAUTHN_EXEMPT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/auth/webauthn/challenge"),
        ("POST", "/api/auth/webauthn/register/options"),
        ("POST", "/api/auth/webauthn/register"),
        ("POST", "/api/tickets/draft"),
        ("POST", "/api/preferences/suggest"),
        ("POST", "/api/a2ui/turn"),
        ("POST", "/api/a2ui/event"),
        ("POST", "/api/github/auth/poll"),
        # #189: the install claim happens before there is an owner to hold a passkey
        ("POST", "/api/install/claim"),
    }
)


class WebAuthnError(PermissionError):
    """Raised when WebAuthn registration or step-up assertion verification fails."""


class WebAuthnConflictError(RuntimeError):
    """Raised when a WebAuthn lifecycle mutation would violate safety invariants."""


@dataclass(frozen=True, slots=True)
class IssuedChallenge:
    challenge: str
    owner_user: str
    method: str
    path_with_query: str
    body_sha256: str
    expires_at: float


@dataclass(frozen=True, slots=True)
class IssuedRegistrationChallenge:
    challenge: str
    owner_user: str
    expires_at: float


@dataclass(frozen=True, slots=True)
class _WsTicket:
    owner_user: str
    session_id: str
    expires_at: float


def _b64u_decode(val: str) -> bytes:
    padding = "=" * (-len(val) % 4)
    try:
        return base64.urlsafe_b64decode(val + padding)
    except Exception as exc:
        raise WebAuthnError("Invalid base64url encoding in WebAuthn payload") from exc


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class WebAuthnService:
    """Manages WebAuthn challenges, ES256 assertion checks, TOFU registration, and WS tickets."""

    def __init__(
        self,
        settings: Settings,
        store: WebAuthnCredentialStore,
        clock: Callable[[], float] | None = None,
    ) -> None:
        settings.validate_webauthn_store(store)
        self.settings = settings
        self.store = store
        self._clock = time.time if clock is None else clock
        self._challenges: dict[str, IssuedChallenge] = {}
        self._reg_challenges: dict[str, IssuedRegistrationChallenge] = {}
        self._ws_tickets: dict[str, _WsTicket] = {}
        self._failure_counts: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}
        self._setup_code_failures: dict[str, int] = {}
        self._setup_locked_until: dict[str, float] = {}
        self._setup_code_consumed: bool = False
        self._lifecycle_lock = asyncio.Lock()

    def issue_registration_challenge(
        self,
        owner_user: str,
        ttl_seconds: int = MAX_CHALLENGE_TTL_SECONDS,
    ) -> IssuedRegistrationChallenge:
        if ttl_seconds <= 0 or ttl_seconds > MAX_CHALLENGE_TTL_SECONDS:
            msg = f"Challenge TTL must be between 1 and {MAX_CHALLENGE_TTL_SECONDS} seconds"
            raise ValueError(msg)
        self._prune_expired()
        while len(self._reg_challenges) >= MAX_LIVE_CHALLENGES:
            oldest_key = next(iter(self._reg_challenges))
            self._reg_challenges.pop(oldest_key, None)
        token = _b64u_encode(secrets.token_bytes(32))
        issued = IssuedRegistrationChallenge(
            challenge=token,
            owner_user=owner_user,
            expires_at=self._clock() + ttl_seconds,
        )
        self._reg_challenges[token] = issued
        return issued

    def issue_challenge(
        self,
        owner_user: str,
        method: str,
        path_with_query: str,
        body_sha256: str,
        ttl_seconds: int = MAX_CHALLENGE_TTL_SECONDS,
    ) -> IssuedChallenge:
        if ttl_seconds <= 0 or ttl_seconds > MAX_CHALLENGE_TTL_SECONDS:
            msg = f"Challenge TTL must be between 1 and {MAX_CHALLENGE_TTL_SECONDS} seconds"
            raise ValueError(msg)
        self._prune_expired()
        # Enforce strict upper bound on live challenges (FIFO eviction prevents memory DoS)
        while len(self._challenges) >= MAX_LIVE_CHALLENGES:
            oldest_key = next(iter(self._challenges))
            self._challenges.pop(oldest_key, None)
        token = _b64u_encode(secrets.token_bytes(32))
        issued = IssuedChallenge(
            challenge=token,
            owner_user=owner_user,
            method=method.upper(),
            path_with_query=path_with_query,
            body_sha256=body_sha256,
            expires_at=self._clock() + ttl_seconds,
        )
        self._challenges[token] = issued
        return issued

    async def _enforce_enrollment_gate(
        self,
        owner_user: str,
        *,
        setup_code: str | None,
        step_up_verified: bool,
    ) -> bool:
        """Enforce mandatory single-use setup code (prod TOFU) or existing-key step-up.

        Returns True if TOFU setup code should be burned upon successful enrollment.
        """
        existing = await self.store.list_credentials(owner_user)
        if existing:
            if not step_up_verified:
                raise WebAuthnError(
                    "Adding a credential when credentials already exist requires an existing "
                    "credential step-up assertion"
                )
            return False

        now = self._clock()
        if now < self._setup_locked_until.get(owner_user, 0.0):
            emit_security_audit("webauthn_setup_lockout_denied", actor=owner_user)
            raise WebAuthnError(
                "Too many failed setup code attempts; WebAuthn enrollment temporarily locked"
            )

        expected_code = self.settings.webauthn_setup_code
        if not self.settings.dev_mode:
            if not expected_code:
                raise WebAuthnError(
                    "Startup setup code (CODAF_WEBAUTHN_SETUP_CODE) is mandatory in production"
                )
            if self._setup_code_consumed:
                raise WebAuthnError("Startup setup code has already been used")

        if expected_code:
            if not setup_code or not hmac.compare_digest(expected_code, setup_code):
                fails = self._setup_code_failures.get(owner_user, 0) + 1
                self._setup_code_failures[owner_user] = fails
                if fails >= MAX_CONSECUTIVE_STEPUP_FAILURES:
                    self._setup_locked_until[owner_user] = now + STEPUP_LOCKOUT_SECONDS
                    self._setup_code_failures[owner_user] = 0
                    emit_security_audit(
                        "webauthn_setup_lockout_triggered",
                        actor=owner_user,
                        details={"lockout_seconds": STEPUP_LOCKOUT_SECONDS},
                    )
                raise WebAuthnError("Invalid startup setup code for TOFU WebAuthn registration")
            self._setup_code_failures[owner_user] = 0
            return True
        return False

    async def verify_and_register_attestation(
        self,
        *,
        owner_user: str,
        client_data_json_b64u: str,
        attestation_object_b64u: str,
        setup_code: str | None = None,
        step_up_verified: bool = False,
    ) -> WebAuthnCredential:
        """Verify a real navigator.credentials.create() ceremony and store the ES256 passkey."""
        async with self._lifecycle_lock:
            return await self._verify_and_register_attestation_locked(
                owner_user=owner_user,
                client_data_json_b64u=client_data_json_b64u,
                attestation_object_b64u=attestation_object_b64u,
                setup_code=setup_code,
                step_up_verified=step_up_verified,
            )

    async def _verify_and_register_attestation_locked(
        self,
        *,
        owner_user: str,
        client_data_json_b64u: str,
        attestation_object_b64u: str,
        setup_code: str | None = None,
        step_up_verified: bool = False,
    ) -> WebAuthnCredential:
        burn_setup_code = await self._enforce_enrollment_gate(
            owner_user,
            setup_code=setup_code,
            step_up_verified=step_up_verified,
        )

        client_data_raw = _b64u_decode(client_data_json_b64u)
        att_raw = _b64u_decode(attestation_object_b64u)

        try:
            client_data = json.loads(client_data_raw.decode("utf-8"))
        except Exception as exc:
            raise WebAuthnError("Malformed registration clientDataJSON") from exc
        if not isinstance(client_data, dict):
            raise WebAuthnError("Malformed registration clientDataJSON")

        if client_data.get("type") != "webauthn.create":
            raise WebAuthnError("Invalid clientDataJSON type for registration")

        origin = str(client_data.get("origin", "")).rstrip("/")
        if origin not in self.settings.allowed_origins:
            raise WebAuthnError("WebAuthn registration origin not allowed")

        challenge_str = str(client_data.get("challenge", ""))
        issued = self._reg_challenges.pop(challenge_str, None)
        if issued is None:
            raise WebAuthnError("Unknown or already-consumed WebAuthn registration challenge")
        if self._clock() > issued.expires_at:
            raise WebAuthnError("WebAuthn registration challenge expired")
        if not hmac.compare_digest(issued.owner_user, owner_user):
            raise WebAuthnError("WebAuthn registration challenge owner mismatch")

        try:
            att_obj = cbor_decode(att_raw)
        except CborError as exc:
            raise WebAuthnError(f"Malformed CBOR attestationObject: {exc}") from exc

        if not isinstance(att_obj, dict) or not isinstance(att_obj.get("authData"), bytes):
            raise WebAuthnError("attestationObject missing authData bytes")

        auth_data: bytes = att_obj["authData"]
        if len(auth_data) < 55:
            raise WebAuthnError("Registration authenticatorData too short")

        expected_rp_hash = hashlib.sha256(self.settings.app_host.encode("utf-8")).digest()
        if not hmac.compare_digest(auth_data[:32], expected_rp_hash):
            raise WebAuthnError("WebAuthn registration RP ID hash mismatch")

        flags = auth_data[32]
        if not (flags & FLAG_UP) or not (flags & FLAG_UV):
            raise WebAuthnError("WebAuthn registration requires user presence (UP) and UV")
        if not (flags & FLAG_AT):
            raise WebAuthnError("WebAuthn registration missing attested credential data (AT)")

        sign_count = struct.unpack(">I", auth_data[33:37])[0]
        cred_id_len = struct.unpack(">H", auth_data[53:55])[0]
        if cred_id_len < 1 or cred_id_len > 1023 or 55 + cred_id_len >= len(auth_data):
            raise WebAuthnError("Invalid attested credential ID length")

        cred_id_bytes = auth_data[55 : 55 + cred_id_len]
        cred_id = _b64u_encode(cred_id_bytes)
        cose_offset = 55 + cred_id_len
        try:
            cose_key, _next_off = cbor_decode_prefix(auth_data, cose_offset)
        except CborError as exc:
            raise WebAuthnError(f"Malformed COSE public key in attestationObject: {exc}") from exc

        if not isinstance(cose_key, dict):
            raise WebAuthnError("COSE public key must be a CBOR map")
        if cose_key.get(1) != 2 or cose_key.get(3) != -7 or cose_key.get(-1) != 1:
            raise WebAuthnError("Only COSE EC2 ES256 (P-256) passkeys are supported")
        x_bytes = cose_key.get(-2)
        y_bytes = cose_key.get(-3)
        if not isinstance(x_bytes, bytes) or not isinstance(y_bytes, bytes):
            raise WebAuthnError("COSE ES256 key missing x/y coordinates")
        if len(x_bytes) != 32 or len(y_bytes) != 32:
            raise WebAuthnError("COSE ES256 coordinates must be 32 bytes each")

        try:
            pub_key = ec.EllipticCurvePublicNumbers(
                x=int.from_bytes(x_bytes, "big"),
                y=int.from_bytes(y_bytes, "big"),
                curve=ec.SECP256R1(),
            ).public_key()
            public_key_pem = pub_key.public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        except Exception as exc:
            raise WebAuthnError("Invalid ES256 P-256 public key point") from exc

        cred = WebAuthnCredential(
            cred_id=cred_id,
            owner_user=owner_user,
            public_key_pem=public_key_pem,
            sign_count=sign_count,
        )
        await self.store.save_credential(cred)
        if burn_setup_code:
            self._setup_code_consumed = True
        emit_security_audit(
            "webauthn_credential_registered",
            actor=owner_user,
            details={"cred_id": cred_id},
        )
        return cred

    async def revoke_credential(self, owner_user: str, cred_id: str) -> bool:
        """Revoke a registered credential (allows disabling last key when opt-in mode)."""
        async with self._lifecycle_lock:
            creds = await self.store.list_credentials(owner_user)
            if not any(c.cred_id == cred_id for c in creds):
                return False
            if self.settings.require_webauthn and len(creds) <= 1:
                raise WebAuthnConflictError(
                    "Cannot revoke the sole remaining WebAuthn passkey; enroll a backup key first"
                )
            deleted = await self.store.delete_credential(owner_user, cred_id)
            if deleted:
                emit_security_audit(
                    "webauthn_credential_revoked",
                    actor=owner_user,
                    details={"cred_id": cred_id},
                )
            return deleted

    async def register_credential(
        self,
        owner_user: str,
        cred_id: str,
        public_key_pem: bytes,
        *,
        setup_code: str | None = None,
        step_up_verified: bool = False,
    ) -> WebAuthnCredential:
        """Internal/unit-test helper for enrolling a credential directly."""
        if not cred_id.strip():
            raise WebAuthnError("credential_id must be non-empty")
        try:
            loaded_key = serialization.load_pem_public_key(public_key_pem)
        except Exception as exc:
            raise WebAuthnError("Invalid public_key_pem") from exc
        if not isinstance(loaded_key, ec.EllipticCurvePublicKey):
            raise WebAuthnError("Only EC (ES256/P-256) public keys are supported")

        burn_setup_code = await self._enforce_enrollment_gate(
            owner_user,
            setup_code=setup_code,
            step_up_verified=step_up_verified,
        )

        cred = WebAuthnCredential(
            cred_id=cred_id,
            owner_user=owner_user,
            public_key_pem=public_key_pem,
            sign_count=0,
        )
        await self.store.save_credential(cred)
        if burn_setup_code:
            self._setup_code_consumed = True
        return cred

    async def verify_assertion(
        self,
        owner_user: str,
        method: str,
        path_with_query: str,
        body_sha256: str,
        assertion: dict[str, Any],
    ) -> WebAuthnCredential:
        now = self._clock()
        locked_until = self._locked_until.get(owner_user, 0.0)
        if now < locked_until:
            emit_security_audit(
                "webauthn_lockout_denied",
                actor=owner_user,
                details={"method": method, "path": path_with_query},
            )
            raise WebAuthnError("Too many failed WebAuthn attempts; step-up temporarily locked")
        try:
            cred = await self._verify_assertion_inner(
                owner_user=owner_user,
                method=method,
                path_with_query=path_with_query,
                body_sha256=body_sha256,
                assertion=assertion,
            )
        except WebAuthnError as exc:
            fails = self._failure_counts.get(owner_user, 0) + 1
            self._failure_counts[owner_user] = fails
            if fails >= MAX_CONSECUTIVE_STEPUP_FAILURES:
                self._locked_until[owner_user] = self._clock() + STEPUP_LOCKOUT_SECONDS
                self._failure_counts[owner_user] = 0
                emit_security_audit(
                    "webauthn_lockout_triggered",
                    actor=owner_user,
                    details={"lockout_seconds": STEPUP_LOCKOUT_SECONDS},
                )
            else:
                emit_security_audit(
                    "webauthn_stepup_failed",
                    actor=owner_user,
                    details={"reason": str(exc), "consecutive_failures": fails},
                )
            raise
        self._failure_counts[owner_user] = 0
        self._locked_until.pop(owner_user, None)
        emit_security_audit(
            "webauthn_stepup_ok",
            actor=owner_user,
            details={"cred_id": cred.cred_id, "method": method, "path": path_with_query},
        )
        return cred

    async def _verify_assertion_inner(
        self,
        *,
        owner_user: str,
        method: str,
        path_with_query: str,
        body_sha256: str,
        assertion: dict[str, Any],
    ) -> WebAuthnCredential:
        cred_id = str(assertion.get("credential_id", "")).strip()
        client_data_raw = _b64u_decode(str(assertion.get("client_data_json", "")))
        auth_data = _b64u_decode(str(assertion.get("authenticator_data", "")))
        signature = _b64u_decode(str(assertion.get("signature", "")))

        try:
            client_data = json.loads(client_data_raw.decode("utf-8"))
        except Exception as exc:
            raise WebAuthnError("Malformed clientDataJSON") from exc

        if client_data.get("type") != "webauthn.get":
            raise WebAuthnError("Invalid clientDataJSON type")

        origin = str(client_data.get("origin", "")).rstrip("/")
        if origin not in self.settings.allowed_origins:
            raise WebAuthnError("WebAuthn origin not allowed")

        challenge_str = str(client_data.get("challenge", ""))
        issued = self._challenges.pop(challenge_str, None)
        if issued is None:
            raise WebAuthnError("Unknown or already-consumed WebAuthn challenge")

        if self._clock() > issued.expires_at:
            raise WebAuthnError("WebAuthn challenge expired")

        if (
            not hmac.compare_digest(issued.owner_user, owner_user)
            or issued.method != method.upper()
            or issued.path_with_query != path_with_query
            or not hmac.compare_digest(issued.body_sha256, body_sha256)
        ):
            raise WebAuthnError("WebAuthn request binding mismatch (method, path, or body_hash)")

        if len(auth_data) < 37:
            raise WebAuthnError("authenticatorData too short")

        expected_rp_hash = hashlib.sha256(self.settings.app_host.encode("utf-8")).digest()
        if not hmac.compare_digest(auth_data[:32], expected_rp_hash):
            raise WebAuthnError("WebAuthn RP ID hash mismatch")

        flags = auth_data[32]
        if not (flags & FLAG_UP) or not (flags & FLAG_UV):
            raise WebAuthnError("WebAuthn user presence (UP) and user verification (UV) required")

        cred = await self.store.get_credential(cred_id)
        if cred is None or not hmac.compare_digest(cred.owner_user, owner_user):
            raise WebAuthnError("Unknown WebAuthn credential for owner")

        signed_payload = auth_data + hashlib.sha256(client_data_raw).digest()
        pub_key = serialization.load_pem_public_key(cred.public_key_pem)
        if not isinstance(pub_key, ec.EllipticCurvePublicKey):
            raise WebAuthnError("Unsupported WebAuthn key type")
        try:
            pub_key.verify(signature, signed_payload, ec.ECDSA(hashes.SHA256()))
        except InvalidSignature as exc:
            raise WebAuthnError("Invalid WebAuthn cryptographic signature") from exc

        new_sign_count = struct.unpack(">I", auth_data[33:37])[0]
        # Synced passkeys report 0/0 ("counter not supported"); any non-zero counter must advance.
        if not (cred.sign_count == 0 and new_sign_count == 0) and new_sign_count <= cred.sign_count:
            raise WebAuthnError("WebAuthn sign_count regression detected")

        if new_sign_count != cred.sign_count:
            await self.store.update_sign_count(cred.cred_id, new_sign_count)

        return cred

    def mint_ws_ticket(
        self,
        owner_user: str,
        session_id: str,
        ttl_seconds: int = 60,
    ) -> str:
        if ttl_seconds <= 0 or ttl_seconds > MAX_CHALLENGE_TTL_SECONDS:
            msg = f"WS ticket TTL must be between 1 and {MAX_CHALLENGE_TTL_SECONDS} seconds"
            raise ValueError(msg)
        self._prune_expired()
        while len(self._ws_tickets) >= MAX_LIVE_WS_TICKETS:
            oldest_key = next(iter(self._ws_tickets))
            self._ws_tickets.pop(oldest_key, None)
        token = _b64u_encode(secrets.token_bytes(32))
        self._ws_tickets[token] = _WsTicket(
            owner_user=owner_user,
            session_id=session_id,
            expires_at=self._clock() + ttl_seconds,
        )
        return token

    def consume_ws_ticket(self, owner_user: str, ticket: str, session_id: str) -> bool:
        entry = self._ws_tickets.get(ticket)
        if entry is None:
            return False
        if self._clock() > entry.expires_at:
            self._ws_tickets.pop(ticket, None)
            return False
        if not (
            hmac.compare_digest(entry.owner_user, owner_user)
            and hmac.compare_digest(entry.session_id, session_id)
        ):
            return False
        # Consume atomically only on match
        self._ws_tickets.pop(ticket, None)
        return True

    def _prune_expired(self) -> None:
        now = self._clock()
        self._challenges = {k: v for k, v in self._challenges.items() if v.expires_at > now}
        self._reg_challenges = {
            k: v for k, v in self._reg_challenges.items() if v.expires_at > now
        }
        self._ws_tickets = {k: v for k, v in self._ws_tickets.items() if v.expires_at > now}


class DefaultDenyWebAuthnMiddleware:
    """Default-deny WebAuthn step-up enforcement for all mutating TCP HTTP & WS routes."""

    def __init__(
        self,
        app: ASGIApp,
        settings: Settings,
        webauthn: WebAuthnService,
        exempt_routes: frozenset[tuple[str, str]] = WEBAUTHN_EXEMPT_ROUTES,
    ) -> None:
        self.app = app
        self.settings = settings
        self.webauthn = webauthn
        self.exempt_routes = exempt_routes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        if self.settings.dev_mode:
            state["webauthn_verified"] = True
            await self.app(scope, receive, send)
            return

        # Opt-in passkey mode (CODAF_REQUIRE_WEBAUTHN=false): enforce Touch ID once a passkey
        # is enrolled in Setup & Auth; allow SSO+JWKS+CSRF when 0 passkeys are enrolled.
        if not self.settings.require_webauthn:
            owner_check = str(state.get("owner_user", ""))
            if owner_check:
                enrolled = await self.webauthn.store.list_credentials(owner_check)
                if not enrolled:
                    state["webauthn_verified"] = False
                    await self.app(scope, receive, send)
                    return

        if scope_type == "websocket":
            # Browser WebSockets cannot send custom headers: require single-use WS ticket
            # minted via WebAuthn-verified POST /api/auth/webauthn/ws-ticket.
            owner_user = str(state.get("owner_user", ""))
            query_str = scope.get("query_string", b"").decode("latin1")
            params = dict(p.split("=", 1) for p in query_str.split("&") if "=" in p)
            ticket = params.get("ws_ticket", "")
            path = scope.get("path", "")
            session_id = path.rstrip("/").rsplit("/", 1)[-1]
            if (
                not owner_user
                or not ticket
                or not self.webauthn.consume_ws_ticket(owner_user, ticket, session_id)
            ):
                msg: Message = {
                    "type": "websocket.close",
                    "code": 4403,
                    "reason": "WebAuthn single-use WS step-up ticket required",
                }
                await send(msg)
                return
            state["webauthn_verified"] = True
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "").upper()
        if method not in MUTATING_METHODS:
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if (method, path) in self.exempt_routes:
            state["webauthn_verified"] = False
            await self.app(scope, receive, send)
            return

        headers = {
            k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])
        }
        raw_header = headers.get("x-codaf-webauthn", "").strip()
        if not raw_header:
            await self._deny(receive, send, "WebAuthn step-up assertion required")
            return

        try:
            assertion = json.loads(_b64u_decode(raw_header).decode("utf-8"))
        except Exception:
            try:
                assertion = json.loads(raw_header)
            except Exception:
                await self._deny(receive, send, "Malformed X-CoDAF-WebAuthn header")
                return

        query_bytes = scope.get("query_string", b"")
        path_with_query = f"{path}?{query_bytes.decode('latin1')}" if query_bytes else path
        owner_user = str(state.get("owner_user", ""))
        body_sha256 = str(state.get("raw_body_sha256", ""))

        try:
            await self.webauthn.verify_assertion(
                owner_user=owner_user,
                method=method,
                path_with_query=path_with_query,
                body_sha256=body_sha256,
                assertion=assertion,
            )
        except WebAuthnError as exc:
            await self._deny(receive, send, str(exc))
            return

        state["webauthn_verified"] = True
        await self.app(scope, receive, send)

    @staticmethod
    async def _deny(receive: Receive, send: Send, detail: str) -> None:
        response: Any = JSONResponse({"detail": detail}, status_code=403)
        await response({"type": "http"}, receive, send)
