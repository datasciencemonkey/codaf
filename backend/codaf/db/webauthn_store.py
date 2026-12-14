"""Durable Lakebase Postgres implementation of WebAuthnCredentialStore."""

from __future__ import annotations

from codaf.db.pool import DbTarget, acquire_connection
from codaf.protocols import WebAuthnCredential


class PostgresWebAuthnStore:
    """Persists owner WebAuthn credentials in codaf.webauthn_credentials."""

    def __init__(self, conn: DbTarget) -> None:
        self._conn = conn

    async def list_credentials(self, owner_user: str) -> list[WebAuthnCredential]:
        async with acquire_connection(self._conn) as conn:
            cur = await conn.execute(
                """
                SELECT cred_id, owner_user, public_key, sign_count
                FROM codaf.webauthn_credentials
                WHERE owner_user = %s
                ORDER BY created_at ASC
                """,
                (owner_user,),
            )
            rows = await cur.fetchall()
        return [
            WebAuthnCredential(
                cred_id=str(r[0]),
                owner_user=str(r[1]),
                public_key_pem=bytes(r[2]),
                sign_count=int(r[3]),
            )
            for r in rows
        ]

    async def get_credential(self, cred_id: str) -> WebAuthnCredential | None:
        async with acquire_connection(self._conn) as conn:
            cur = await conn.execute(
                """
                SELECT cred_id, owner_user, public_key, sign_count
                FROM codaf.webauthn_credentials
                WHERE cred_id = %s
                """,
                (cred_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return WebAuthnCredential(
            cred_id=str(row[0]),
            owner_user=str(row[1]),
            public_key_pem=bytes(row[2]),
            sign_count=int(row[3]),
        )

    async def save_credential(self, cred: WebAuthnCredential) -> None:
        async with acquire_connection(self._conn) as conn:
            await conn.execute(
                """
                INSERT INTO codaf.webauthn_credentials (cred_id, owner_user, public_key, sign_count)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (cred_id) DO UPDATE
                SET public_key = EXCLUDED.public_key, sign_count = EXCLUDED.sign_count
                """,
                (cred.cred_id, cred.owner_user, cred.public_key_pem, cred.sign_count),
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
