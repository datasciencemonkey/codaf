"""Durable Lakebase Postgres implementation of WebAuthnCredentialStore."""

from __future__ import annotations

import hashlib

from codaf.auth.cred_store import compute_row_hmac_ring, verify_row_hmac_ring
from codaf.db.pool import DbTarget, acquire_connection
from codaf.protocols import WebAuthnCredential

WEBAUTHN_HMAC_DOMAIN = "codaf.webauthn_credentials.v1"


def cred_hmac_fields(cred_id: str, owner_user: str, public_key_pem: bytes) -> tuple[str, ...]:
    return (cred_id, owner_user, hashlib.sha256(public_key_pem).hexdigest())


class PostgresWebAuthnStore:
    """Persists owner WebAuthn credentials in codaf.webauthn_credentials with rotating row HMAC."""

    def __init__(
        self,
        conn: DbTarget,
        *,
        hmac_key: bytes | None = None,
        hmac_keys: dict[str, bytes] | None = None,
        active_hmac_key_id: str = "v1",
    ) -> None:
        self._conn = conn
        if hmac_keys is not None:
            self._hmac_keys: dict[str, bytes] | None = dict(hmac_keys)
            self._active_hmac_key_id = active_hmac_key_id
        elif hmac_key is not None:
            self._hmac_keys = {active_hmac_key_id: hmac_key}
            self._active_hmac_key_id = active_hmac_key_id
        else:
            self._hmac_keys = None
            self._active_hmac_key_id = active_hmac_key_id

    def _verify_row(
        self,
        cred_id: str,
        owner_user: str,
        public_key_pem: bytes,
        row_hmac: str | None,
    ) -> None:
        if self._hmac_keys is not None:
            verify_row_hmac_ring(
                self._hmac_keys,
                WEBAUTHN_HMAC_DOMAIN,
                cred_hmac_fields(cred_id, owner_user, public_key_pem),
                row_hmac,
            )

    async def list_credentials(self, owner_user: str) -> list[WebAuthnCredential]:
        async with acquire_connection(self._conn) as conn:
            cur = await conn.execute(
                """
                SELECT cred_id, owner_user, public_key, sign_count, row_hmac
                FROM codaf.webauthn_credentials
                WHERE owner_user = %s
                ORDER BY created_at ASC
                """,
                (owner_user,),
            )
            rows = await cur.fetchall()
        creds: list[WebAuthnCredential] = []
        for r in rows:
            cid, owner, pub, sc, rh = str(r[0]), str(r[1]), bytes(r[2]), int(r[3]), r[4]
            self._verify_row(cid, owner, pub, str(rh) if rh is not None else None)
            creds.append(
                WebAuthnCredential(
                    cred_id=cid, owner_user=owner, public_key_pem=pub, sign_count=sc
                )
            )
        return creds

    async def get_credential(self, cred_id: str) -> WebAuthnCredential | None:
        async with acquire_connection(self._conn) as conn:
            cur = await conn.execute(
                """
                SELECT cred_id, owner_user, public_key, sign_count, row_hmac
                FROM codaf.webauthn_credentials
                WHERE cred_id = %s
                """,
                (cred_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        cid, owner, pub, sc, rh = str(row[0]), str(row[1]), bytes(row[2]), int(row[3]), row[4]
        self._verify_row(cid, owner, pub, str(rh) if rh is not None else None)
        return WebAuthnCredential(
            cred_id=cid,
            owner_user=owner,
            public_key_pem=pub,
            sign_count=sc,
        )

    async def save_credential(self, cred: WebAuthnCredential) -> None:
        row_hmac = (
            compute_row_hmac_ring(
                self._active_hmac_key_id,
                self._hmac_keys[self._active_hmac_key_id],
                WEBAUTHN_HMAC_DOMAIN,
                cred_hmac_fields(cred.cred_id, cred.owner_user, cred.public_key_pem),
            )
            if self._hmac_keys is not None
            else None
        )
        async with acquire_connection(self._conn) as conn:
            await conn.execute(
                """
                INSERT INTO codaf.webauthn_credentials
                  (cred_id, owner_user, public_key, sign_count, row_hmac)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (cred_id) DO UPDATE
                SET public_key = EXCLUDED.public_key,
                    sign_count = EXCLUDED.sign_count,
                    row_hmac = EXCLUDED.row_hmac
                """,
                (cred.cred_id, cred.owner_user, cred.public_key_pem, cred.sign_count, row_hmac),
            )

    async def update_sign_count(self, cred_id: str, new_sign_count: int) -> None:
        async with acquire_connection(self._conn) as conn:
            await conn.execute(
                """
                UPDATE codaf.webauthn_credentials
                SET sign_count = %s
                WHERE cred_id = %s
                """,
                (new_sign_count, cred_id),
            )

    async def delete_credential(self, owner_user: str, cred_id: str) -> bool:
        async with acquire_connection(self._conn) as conn:
            cur = await conn.execute(
                """
                DELETE FROM codaf.webauthn_credentials
                WHERE cred_id = %s AND owner_user = %s
                RETURNING cred_id
                """,
                (cred_id, owner_user),
            )
            row = await cur.fetchone()
        return row is not None
