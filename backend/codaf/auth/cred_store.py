"""AEAD-encrypted Lakebase credential store (Databricks tokens ONLY; rejects GitHub keys)."""

from __future__ import annotations

import json
import os
from typing import Any

import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from codaf.db.pool import DbTarget, acquire_connection

_NONCE_LEN = 12


class CredentialStoreError(ValueError):
    """Raised on forbidden keys, missing decryption keys, or version mismatch."""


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
    ) -> None:
        if active_key_id not in keys:
            raise CredentialStoreError(f"active_key_id {active_key_id!r} not in keys")
        self._conn = conn
        self._active_key_id = active_key_id
        self._keys = dict(keys)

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
        if key_id not in self._keys:
            raise CredentialStoreError(f"Unknown decryption key_id: {key_id!r}")
        if len(blob) <= _NONCE_LEN:
            raise CredentialStoreError("Corrupted credential ciphertext")
        nonce, ct = blob[:_NONCE_LEN], blob[_NONCE_LEN:]
        aad = f"{key_name}:{key_id}".encode()
        raw = AESGCM(self._keys[key_id]).decrypt(nonce, ct, aad)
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
