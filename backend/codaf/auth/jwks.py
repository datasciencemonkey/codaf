"""Cached JWKS JWT verifier (RS256 & ES256) for Databricks Apps proxy access tokens (#36)."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

logger = logging.getLogger(__name__)

DEFAULT_JWKS_TTL_SECONDS = 300.0
MIN_REFRESH_INTERVAL_SECONDS = 5.0
DEFAULT_CLOCK_SKEW_SECONDS = 30.0


def _b64u_decode(raw: str) -> bytes:
    pad = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + pad)


def _jwk_to_public_key(
    jwk: dict[str, Any],
) -> rsa.RSAPublicKey | ec.EllipticCurvePublicKey | None:
    kty = str(jwk.get("kty") or "").upper()
    if kty == "RSA":
        n_raw = jwk.get("n")
        e_raw = jwk.get("e")
        if not isinstance(n_raw, str) or not isinstance(e_raw, str):
            return None
        n = int.from_bytes(_b64u_decode(n_raw), "big")
        e = int.from_bytes(_b64u_decode(e_raw), "big")
        return rsa.RSAPublicNumbers(e=e, n=n).public_key()
    if kty == "EC":
        crv = str(jwk.get("crv") or "")
        if crv != "P-256":
            return None
        x_raw = jwk.get("x")
        y_raw = jwk.get("y")
        if not isinstance(x_raw, str) or not isinstance(y_raw, str):
            return None
        x = int.from_bytes(_b64u_decode(x_raw), "big")
        y = int.from_bytes(_b64u_decode(y_raw), "big")
        return ec.EllipticCurvePublicNumbers(x=x, y=y, curve=ec.SECP256R1()).public_key()
    return None


def _verify_signature(
    *,
    alg: str,
    key: rsa.RSAPublicKey | ec.EllipticCurvePublicKey,
    signing_input: bytes,
    signature: bytes,
) -> bool:
    try:
        if alg == "RS256" and isinstance(key, rsa.RSAPublicKey):
            key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
            return True
        if alg == "ES256" and isinstance(key, ec.EllipticCurvePublicKey):
            if len(signature) == 64:
                r = int.from_bytes(signature[:32], "big")
                s = int.from_bytes(signature[32:], "big")
                der_sig = encode_dss_signature(r, s)
            else:
                der_sig = signature
            key.verify(der_sig, signing_input, ec.ECDSA(hashes.SHA256()))
            return True
    except (InvalidSignature, ValueError):
        return False
    return False


class CachedJwksVerifier:
    """Fail-closed JWT verifier with TTL-cached JWKS and key-rotation refresh.

    Calling it returns the verified claims, or None. With ``expected_sub`` unset (#189, the app
    wiring) ``sub`` is left to the caller, which compares it with the bound install owner.
    """

    def __init__(
        self,
        *,
        jwks_url: str,
        expected_sub: str | None = None,
        expected_iss: str | None = None,
        expected_aud: str | None = None,
        ttl_seconds: float = DEFAULT_JWKS_TTL_SECONDS,
        clock_skew_seconds: float = DEFAULT_CLOCK_SKEW_SECONDS,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.jwks_url = jwks_url.strip()
        self.expected_sub = expected_sub
        self.expected_iss = expected_iss.strip() if expected_iss else None
        self.expected_aud = expected_aud.strip() if expected_aud else None
        self._ttl = ttl_seconds
        self._skew = clock_skew_seconds
        self._transport = transport
        self._clock = time.time if clock is None else clock
        self._lock = asyncio.Lock()
        self._keys_by_kid: dict[str, rsa.RSAPublicKey | ec.EllipticCurvePublicKey] = {}
        self._all_keys: list[rsa.RSAPublicKey | ec.EllipticCurvePublicKey] = []
        self._fetched_at: float = 0.0

    async def _ensure_keys(self, *, force_refresh: bool = False) -> None:
        now = self._clock()
        if not force_refresh and self._all_keys and (now - self._fetched_at) < self._ttl:
            return
        async with self._lock:
            now = self._clock()
            if not force_refresh and self._all_keys and (now - self._fetched_at) < self._ttl:
                return
            if (
                force_refresh
                and self._fetched_at > 0.0
                and (now - self._fetched_at) < MIN_REFRESH_INTERVAL_SECONDS
                and self._transport is None
            ):
                return
            async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:
                resp = await client.get(self.jwks_url)
                if resp.status_code >= 400:
                    return
                data = resp.json()
                # Support OIDC discovery endpoints (.well-known/oauth-authorization-server)
                # that resolve regional jwks_uri (verified live on Databricks workspaces).
                if isinstance(data, dict) and "keys" not in data and isinstance(
                    data.get("jwks_uri"), str
                ):
                    discovered_uri = str(data["jwks_uri"]).strip()
                    if not discovered_uri.startswith("https://"):
                        return
                    resp = await client.get(discovered_uri)
                    if resp.status_code >= 400:
                        return
                    data = resp.json()
            raw_keys = data.get("keys") if isinstance(data, dict) else None
            if not isinstance(raw_keys, list):
                return
            by_kid: dict[str, rsa.RSAPublicKey | ec.EllipticCurvePublicKey] = {}
            all_keys: list[rsa.RSAPublicKey | ec.EllipticCurvePublicKey] = []
            for item in raw_keys:
                if not isinstance(item, dict):
                    continue
                pub = _jwk_to_public_key(item)
                if pub is None:
                    continue
                all_keys.append(pub)
                kid = item.get("kid")
                if isinstance(kid, str) and kid.strip():
                    by_kid[kid.strip()] = pub
            if all_keys:
                self._keys_by_kid = by_kid
                self._all_keys = all_keys
                self._fetched_at = self._clock()

    async def __call__(self, token: str) -> dict[str, Any] | None:
        """Verify signature, exp, iss, aud (and sub == expected_sub if set): claims, or None."""
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        hdr_b64, pld_b64, sig_b64 = parts
        try:
            header = json.loads(_b64u_decode(hdr_b64).decode("utf-8"))
            claims = json.loads(_b64u_decode(pld_b64).decode("utf-8"))
            signature = _b64u_decode(sig_b64)
        except Exception:
            return None

        if not isinstance(header, dict) or not isinstance(claims, dict):
            return None

        alg = str(header.get("alg") or "")
        if alg not in {"RS256", "ES256"}:
            logger.warning("JWKS reject: unsupported alg=%r", alg)
            return None

        # Validate standard claims BEFORE/ALONGSIDE cryptographic verification
        now = self._clock()
        exp = claims.get("exp")
        if not isinstance(exp, int | float) or now > float(exp) + self._skew:
            logger.warning("JWKS reject: token expired")
            return None

        nbf = claims.get("nbf")
        if isinstance(nbf, int | float) and now + self._skew < float(nbf):
            logger.warning("JWKS reject: token not yet valid")
            return None

        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            logger.warning("JWKS reject: no sub (got_type=%s)", type(sub).__name__)
            return None
        if self.expected_sub is not None and not hmac.compare_digest(sub, self.expected_sub):
            logger.warning("JWKS reject: sub mismatch")
            return None

        if self.expected_iss is not None:
            iss = claims.get("iss")
            if not isinstance(iss, str) or not hmac.compare_digest(
                iss.rstrip("/"), self.expected_iss.rstrip("/")
            ):
                logger.warning(
                    "JWKS reject: iss mismatch (got=%r expected=%r)", iss, self.expected_iss
                )
                return None

        if self.expected_aud is not None:
            aud = claims.get("aud")
            if isinstance(aud, str):
                aud_ok = hmac.compare_digest(aud, self.expected_aud)
            elif isinstance(aud, list):
                aud_ok = any(
                    isinstance(a, str) and hmac.compare_digest(a, self.expected_aud) for a in aud
                )
            else:
                aud_ok = False
            if not aud_ok:
                logger.warning(
                    "JWKS reject: aud mismatch (got=%r expected=%r)", aud, self.expected_aud
                )
                return None

        kid = header.get("kid")
        try:
            await self._ensure_keys(force_refresh=False)
        except Exception as exc:
            logger.warning("JWKS reject: fetch failed (%s)", type(exc).__name__)
            return None

        candidates: list[rsa.RSAPublicKey | ec.EllipticCurvePublicKey] = []
        if isinstance(kid, str) and kid.strip():
            key = self._keys_by_kid.get(kid.strip())
            if key is None:
                try:
                    await self._ensure_keys(force_refresh=True)
                except Exception as exc:
                    logger.warning("JWKS reject: refresh failed (%s)", type(exc).__name__)
                    return None
                key = self._keys_by_kid.get(kid.strip())
            if key is not None:
                candidates.append(key)
        else:
            candidates.extend(self._all_keys)

        if not candidates:
            logger.warning(
                "JWKS reject: no matching key for kid=%r (loaded=%s)",
                kid,
                sorted(self._keys_by_kid.keys()),
            )
            return None

        signing_input = f"{hdr_b64}.{pld_b64}".encode("ascii")
        verified = any(
            _verify_signature(
                alg=alg,
                key=cand,
                signing_input=signing_input,
                signature=signature,
            )
            for cand in candidates
        )
        if not verified:
            logger.warning("JWKS reject: invalid signature for kid=%r", kid)
            return None
        return claims
