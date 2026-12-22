"""AEAD-encrypted Lakebase credential store (Databricks tokens ONLY; rejects GitHub keys)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from typing import Any

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from codaf.db.pool import DbTarget, acquire_connection

_NONCE_LEN = 12
_HKDF_SALT = b"codaf-lakebase-keyring-salt-v1"
_AEAD_INFO = b"codaf-cred-aead-v1"
_HMAC_INFO = b"codaf-row-hmac-v1"
_KEY_CHECK_INFO = b"codaf-key-check-v1"
_CSRF_INFO = b"codaf-csrf-secret-v1"


class CredentialStoreError(ValueError):
    """Raised on forbidden keys, missing decryption keys, or version mismatch."""


class RowIntegrityError(PermissionError):
    """Raised when a security-critical Postgres row fails HMAC tamper verification (#41)."""


def _hkdf_32(secret: str, *, info: bytes) -> bytes:
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_SALT,
        info=info,
    )
    return hkdf.derive(secret.encode("utf-8"))


def _parse_key_spec(raw_key_spec: str) -> list[tuple[str, str]]:
    cleaned = raw_key_spec.strip()
    if not cleaned:
        raise CredentialStoreError("CODAF_CRED_KEY must be non-empty")
    entries: list[tuple[str, str]] = []
    for raw_part in cleaned.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if ":" in part:
            kid, secret = part.split(":", 1)
            kid = kid.strip()
            secret = secret.strip()
            if not kid or not secret:
                raise CredentialStoreError("Invalid key ring entry; expected '<key_id>:<secret>'")
            entries.append((kid, secret))
        else:
            entries.append(("v1", part))
    if not entries:
        raise CredentialStoreError("CODAF_CRED_KEY produced an empty key ring")
    return entries


def derive_keyring(raw_key_spec: str) -> tuple[str, dict[str, bytes], dict[str, bytes]]:
    """Derive HKDF-SHA256 AEAD & row-HMAC key rings from single or comma-separated `id:secret`."""
    entries = _parse_key_spec(raw_key_spec)
    active_key_id = entries[0][0]
    aead_keys = {kid: _hkdf_32(sec, info=_AEAD_INFO) for kid, sec in entries}
    hmac_keys = {kid: _hkdf_32(sec, info=_HMAC_INFO) for kid, sec in entries}
    return active_key_id, aead_keys, hmac_keys


def derive_key_checks(raw_key_spec: str) -> dict[str, str]:
    """Per key id, a hex HKDF check value that identifies the key without revealing it (#195)."""
    entries = _parse_key_spec(raw_key_spec)
    return {kid: _hkdf_32(sec, info=_KEY_CHECK_INFO).hex() for kid, sec in entries}


def derive_csrf_secret(raw_key_spec: str, app_name: str) -> str:
    """The CSRF HMAC secret, derived from the active credential key (#336).

    The credential key is persisted (bound resource, app secret scope or env) and checked
    against ``codaf.cred_key_checks`` at boot, so the CSRF secret is the same in every process
    of an install: a page's token outlives a restart. HKDF under its own label keeps it
    independent of the AEAD, row-HMAC and check keys; the app name in the label keeps two apps
    bound to one secret from accepting each other's tokens.
    """
    _active_kid, active_secret = _parse_key_spec(raw_key_spec)[0]
    return _hkdf_32(active_secret, info=_CSRF_INFO + b":" + app_name.encode("utf-8")).hex()


def derive_legacy_sha256_keys(raw_key_spec: str) -> dict[str, bytes]:
    """Derive pre-HKDF SHA-256 fallback keys for zero-lockout upgrade decryption (#41)."""
    entries = _parse_key_spec(raw_key_spec)
    return {kid: hashlib.sha256(sec.encode("utf-8")).digest() for kid, sec in entries}


def compute_row_hmac(key: bytes, domain: str, fields: tuple[str, ...]) -> str:
    """Compute canonical HMAC-SHA256 over a security-critical Postgres row tuple."""
    payload = "\x1f".join((domain, *fields)).encode("utf-8")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def compute_row_hmac_ring(
    key_id: str,
    key: bytes,
    domain: str,
    fields: tuple[str, ...],
) -> str:
    """Compute key-ID-tagged row HMAC (`<kid>:<hex>`) for zero-downtime key rotation (#41)."""
    return f"{key_id}:{compute_row_hmac(key, domain, fields)}"


def verify_row_hmac(
    key: bytes,
    domain: str,
    fields: tuple[str, ...],
    stored_hmac: str | None,
) -> None:
    """Verify row HMAC in constant time; raise RowIntegrityError on missing or mismatched MAC."""
    verify_row_hmac_ring({"default": key}, domain, fields, stored_hmac)


def verify_row_hmac_ring(
    keys: dict[str, bytes],
    domain: str,
    fields: tuple[str, ...],
    stored_hmac: str | None,
) -> None:
    """Verify `<kid>:<hex>` or untagged row HMAC against a multi-key rotation ring (#41)."""
    if not stored_hmac:
        raise RowIntegrityError(f"Row HMAC integrity check failed for {domain}: missing MAC")
    if ":" in stored_hmac:
        kid, mac = stored_hmac.split(":", 1)
        key = keys.get(kid)
        if key is None:
            raise RowIntegrityError(
                f"Row HMAC integrity check failed for {domain}: unknown key_id {kid!r}"
            )
        expected = compute_row_hmac(key, domain, fields)
        if not hmac.compare_digest(expected, mac):
            raise RowIntegrityError(f"Row HMAC integrity check failed for {domain}")
        return
    for key in keys.values():
        expected = compute_row_hmac(key, domain, fields)
        if hmac.compare_digest(expected, stored_hmac):
            return
    raise RowIntegrityError(f"Row HMAC integrity check failed for {domain}")


def _is_forbidden_github_key(key_name: str) -> bool:
    low = key_name.strip().lower()
    return "github" in low or low in {"gh", "gh_token"} or low.startswith("gh_")


class EncryptedCredentialStore:
    """Stores AEAD-encrypted Databricks OAuth caches in codaf.credentials with key_id rotation."""

    def __init__(
        self,
        conn: DbTarget,
        *,
        active_key_id: str,
        keys: dict[str, bytes],
        legacy_keys: dict[str, bytes] | None = None,
    ) -> None:
        if active_key_id not in keys:
            raise CredentialStoreError(f"active_key_id {active_key_id!r} not in keys")
        self._conn = conn
        self._active_key_id = active_key_id
        self._keys = dict(keys)
        self._legacy_keys = dict(legacy_keys or {})

    def encrypt_payload(self, key_name: str, payload: dict[str, Any]) -> tuple[str, bytes]:
        if _is_forbidden_github_key(key_name):
            raise CredentialStoreError(
                "GitHub credentials MUST remain strictly in-memory and cannot be stored in Lakebase"
            )
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        nonce = os.urandom(_NONCE_LEN)
        aad = f"{key_name}:{self._active_key_id}".encode()
        ct = AESGCM(self._keys[self._active_key_id]).encrypt(nonce, raw, aad)
        return self._active_key_id, nonce + ct

    def decrypt_payload(self, key_name: str, key_id: str, blob: bytes) -> dict[str, Any]:
        if key_id not in self._keys and key_id not in self._legacy_keys:
            raise CredentialStoreError(f"Unknown decryption key_id: {key_id!r}")
        if len(blob) <= _NONCE_LEN:
            raise CredentialStoreError("Corrupted credential ciphertext")
        nonce, ct = blob[:_NONCE_LEN], blob[_NONCE_LEN:]
        aad = f"{key_name}:{key_id}".encode()
        primary = self._keys.get(key_id)
        if primary is not None:
            try:
                raw = AESGCM(primary).decrypt(nonce, ct, aad)
                return dict(json.loads(raw.decode("utf-8")))
            except InvalidTag:
                if key_id not in self._legacy_keys:
                    raise
        raw = AESGCM(self._legacy_keys[key_id]).decrypt(nonce, ct, aad)
        return dict(json.loads(raw.decode("utf-8")))

    async def save(
        self,
        key_name: str,
        payload: dict[str, Any],
        *,
        expected_version: int | None = None,
        conn: psycopg.AsyncConnection | None = None,
    ) -> int:
        key_id, blob = self.encrypt_payload(key_name, payload)
        target: DbTarget = conn if conn is not None else self._conn
        async with acquire_connection(target) as db:
            if expected_version is None:
                cur = await db.execute(
                    """
                    INSERT INTO codaf.credentials (key, key_id, ciphertext, version)
                    VALUES (%s, %s, %s, 1)
                    ON CONFLICT (key) DO UPDATE
                    SET key_id = EXCLUDED.key_id,
                        ciphertext = EXCLUDED.ciphertext,
                        version = codaf.credentials.version + 1,
                        updated_at = NOW()
                    RETURNING version
                    """,
                    (key_name, key_id, blob),
                )
            else:
                cur = await db.execute(
                    """
                    UPDATE codaf.credentials
                    SET key_id = %s,
                        ciphertext = %s,
                        version = version + 1,
                        updated_at = NOW()
                    WHERE key = %s AND version = %s
                    RETURNING version
                    """,
                    (key_id, blob, key_name, expected_version),
                )
            row = await cur.fetchone()
        if row is None:
            raise CredentialStoreError(
                f"Version conflict saving credential {key_name!r} (expected={expected_version})"
            )
        return int(row[0])

    async def delete(
        self,
        key_name: str,
        *,
        conn: psycopg.AsyncConnection | None = None,
    ) -> bool:
        """Delete one credential row. True when a row existed."""
        target: DbTarget = conn if conn is not None else self._conn
        async with acquire_connection(target) as db:
            cur = await db.execute(
                "DELETE FROM codaf.credentials WHERE key = %s RETURNING key", (key_name,)
            )
            row = await cur.fetchone()
        return row is not None

    async def load(
        self,
        key_name: str,
        *,
        for_update: bool = False,
        conn: psycopg.AsyncConnection | None = None,
    ) -> tuple[dict[str, Any] | None, int]:
        target: DbTarget = conn if conn is not None else self._conn
        async with acquire_connection(target) as db:
            if for_update:
                cur = await db.execute(
                    "SELECT key_id, ciphertext, version FROM codaf.credentials "
                    "WHERE key = %s FOR UPDATE",
                    (key_name,),
                )
            else:
                cur = await db.execute(
                    "SELECT key_id, ciphertext, version FROM codaf.credentials WHERE key = %s",
                    (key_name,),
                )
            row = await cur.fetchone()
        if row is None:
            return None, 0
        payload = self.decrypt_payload(key_name, str(row[0]), bytes(row[1]))
        return payload, int(row[2])
