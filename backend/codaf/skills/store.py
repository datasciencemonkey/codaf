"""Lakebase rows for the Skills view (issue #187, migrations 191 and 192).

``codaf.skills_settings`` holds the owner's UC skills location; ``codaf.skill_additions`` holds
added skills waiting for (or past) the owner's approval. A bundle's bytes (``contents``) are
read only to preview, publish and build worker archives; lists never select them.
``codaf.builtin_skills_settings`` holds the owner's built-in skill pack switch (#280): no row
means on.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import secrets
from typing import Any

from codaf.skills.bundle import (
    SKILL_MD,
    SkillBundle,
    SkillBundleError,
    shown_text,
    validate_bundle,
)

logger = logging.getLogger(__name__)

MAX_LISTED_ADDITIONS = 50



def _addition(row: Any) -> dict[str, Any]:
    keys = ("addition_id", "source_kind", "source_ref", "skill_name", "description",
            "bundle_sha256", "files", "status", "failure_reason", "published_name",
            "approved_at", "created_at")
    out = dict(zip(keys, row, strict=True))
    for k in ("approved_at", "created_at"):
        out[k] = out[k].isoformat() if out[k] is not None else None
    return out


async def get_settings(conn: Any, owner: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        """
        SELECT catalog, schema_name, vendored_status, vendored_detail, vendored_at
        FROM codaf.skills_settings WHERE owner_user = %s
        """,
        (owner,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return {
        "catalog": row[0],
        "schema": row[1],
        "vendored_status": row[2],
        "vendored_detail": row[3],
        "vendored_at": row[4].isoformat() if row[4] is not None else None,
    }


async def save_settings(
    conn: Any, *, owner: str, team_id: str, catalog: str, schema: str
) -> None:
    await conn.execute(
        """
        INSERT INTO codaf.skills_settings (owner_user, team_id, launched_by, catalog, schema_name)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (owner_user) DO UPDATE SET
            catalog = EXCLUDED.catalog, schema_name = EXCLUDED.schema_name,
            vendored_status = CASE WHEN codaf.skills_settings.catalog = EXCLUDED.catalog
                                   THEN codaf.skills_settings.vendored_status END,
            updated_at = NOW()
        """,
        (owner, team_id, owner, catalog, schema),
    )


async def builtin_skills_enabled(conn: Any, owner: str) -> bool:
    """Whether the owner's built-in skill pack is on (#280): on unless they turned it off."""
    cur = await conn.execute(
        "SELECT enabled FROM codaf.builtin_skills_settings WHERE owner_user = %s", (owner,)
    )
    row = await cur.fetchone()
    return True if row is None else bool(row[0])


async def builtin_skills_enabled_for_run(conn: Any, run_id: str) -> bool:
    """The pack switch of the owner who launched ``run_id``, read when its Sandbox is prepared.

    Raises ``LookupError`` for an unknown run: whose switch applies is then unknown, so the
    attempt fails rather than default to on.
    """
    cur = await conn.execute(
        """
        SELECT COALESCE(s.enabled, TRUE) FROM codaf.runs r
        LEFT JOIN codaf.builtin_skills_settings s ON s.owner_user = r.launched_by
        WHERE r.run_id = %s
        """,
        (run_id,),
    )
    row = await cur.fetchone()
    if row is None:
        raise LookupError("no such run")
    return bool(row[0])


async def set_builtin_skills_enabled(
    conn: Any, *, owner: str, team_id: str, enabled: bool
) -> bool:
    """Turn the owner's built-in skill pack on or off (idempotent); the stored value."""
    cur = await conn.execute(
        """
        INSERT INTO codaf.builtin_skills_settings (owner_user, team_id, launched_by, enabled)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (owner_user) DO UPDATE SET enabled = EXCLUDED.enabled, updated_at = NOW()
        RETURNING enabled
        """,
        (owner, team_id, owner, enabled),
    )
    row = await cur.fetchone()
    return bool(row[0])


async def set_vendored_result(conn: Any, *, owner: str, status: str, detail: str) -> None:
    await conn.execute(
        """
        UPDATE codaf.skills_settings
        SET vendored_status = %s, vendored_detail = %s, vendored_at = NOW(), updated_at = NOW()
        WHERE owner_user = %s
        """,
        (status, detail[:300], owner),
    )


async def create_addition(
    conn: Any,
    *,
    owner: str,
    team_id: str,
    source_kind: str,
    source_ref: str,
    bundle: SkillBundle,
) -> dict[str, Any]:
    addition_id = "sa_" + secrets.token_hex(8)
    files = [
        {"path": p, "size": len(d)} for p, d in bundle.files.items()
    ]
    contents = {p: base64.b64encode(d).decode("ascii") for p, d in bundle.files.items()}
    cur = await conn.execute(
        """
        INSERT INTO codaf.skill_additions
          (addition_id, team_id, launched_by, source_kind, source_ref, skill_name, description,
           bundle_sha256, files, contents, status)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, 'pending')
        RETURNING addition_id, source_kind, source_ref, skill_name, description,
               bundle_sha256, files,
               status, failure_reason, published_name, approved_at, created_at
        """,
        (addition_id, team_id, owner, source_kind, source_ref[:500], bundle.name,
         bundle.description, bundle.sha256, json.dumps(files), json.dumps(contents)),
    )
    return _addition(await cur.fetchone())


async def list_additions(conn: Any, owner: str) -> list[dict[str, Any]]:
    """The newest ``MAX_LISTED_ADDITIONS`` additions plus every published one, newest first.

    Workers load every published addition (``published_worker_skills``), so none may drop out
    of the list however many attempts came after it (#233). One published row per name
    (``finish_addition`` supersedes the rest), so that part is bounded by the owner's skills.
    """
    cur = await conn.execute(
        """
        SELECT addition_id, source_kind, source_ref, skill_name, description,
               bundle_sha256, files,
               status, failure_reason, published_name, approved_at, created_at
        FROM (
            SELECT addition_id, source_kind, source_ref, skill_name, description,
                   bundle_sha256, files,
                   status, failure_reason, published_name, approved_at, created_at,
                   ROW_NUMBER() OVER (ORDER BY created_at DESC, addition_id) AS newest
            FROM codaf.skill_additions WHERE launched_by = %s
        ) a
        WHERE newest <= %s OR status = 'published'
        ORDER BY created_at DESC, addition_id
        """,
        (owner, MAX_LISTED_ADDITIONS),
    )
    return [_addition(r) for r in await cur.fetchall()]


async def pending_additions(conn: Any, owner: str, limit: int) -> tuple[list[str], int]:
    """The ids of the newest ``limit`` pending additions, and how many are pending in all."""
    cur = await conn.execute(
        """
        SELECT addition_id, COUNT(*) OVER () FROM codaf.skill_additions
        WHERE launched_by = %s AND status = 'pending'
        ORDER BY created_at DESC, addition_id LIMIT %s
        """,
        (owner, limit),
    )
    rows = await cur.fetchall()
    return [r[0] for r in rows], int(rows[0][1]) if rows else 0


async def get_addition(conn: Any, owner: str, addition_id: str) -> dict[str, Any] | None:
    """One addition plus, while pending, every text file in full for the approval preview.

    An added skill is at most 1 MiB (``bundle.MAX_TOTAL_BYTES``), so the owner can read every
    byte they approve (#187 review): ``skill_md`` and ``text_files[{path, text}]`` (images are
    listed by name only). While pending, each ``files`` entry also carries ``sha256``: the hash
    of an image's stored bytes (the bytes the approval re-validates and re-hashes), and None for
    a file shown as text, which the review hashes from its text itself (#233).
    """
    cur = await conn.execute(
        """
        SELECT addition_id, source_kind, source_ref, skill_name, description,
               bundle_sha256, files,
               status, failure_reason, published_name, approved_at, created_at,
               CASE WHEN status = 'pending' THEN contents END
        FROM codaf.skill_additions
        WHERE launched_by = %s AND addition_id = %s
        """,
        (owner, addition_id),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    out = _addition(row[:-1])
    texts: list[dict[str, str]] = []
    hashes: dict[str, str] = {}
    for path, raw in sorted((row[-1] or {}).items()):
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError, TypeError):
            continue
        if (text := shown_text(data)) is not None:
            texts.append({"path": path, "text": text})
        else:  # an image, listed by name only: its hash is all the review can bind it by
            hashes[path] = hashlib.sha256(data).hexdigest()
    if row[-1]:
        out["files"] = [{**f, "sha256": hashes.get(f["path"])} for f in out["files"]]
    out["skill_md"] = next((t["text"] for t in texts if t["path"] == SKILL_MD), "")
    out["text_files"] = [t for t in texts if t["path"] != SKILL_MD]
    return out


def _decode_bundle(contents: Any) -> SkillBundle:
    if not isinstance(contents, dict):
        raise SkillBundleError("the stored bundle is malformed")
    try:
        files = {p: base64.b64decode(v, validate=True) for p, v in contents.items()}
    except (binascii.Error, ValueError, TypeError):
        raise SkillBundleError("the stored bundle is malformed") from None
    return validate_bundle(files)


async def claim_for_publish(
    conn: Any, *, owner: str, addition_id: str, expected_sha256: str
) -> SkillBundle | None:
    """Move ``pending`` -> ``publishing`` only for the bundle the owner reviewed.

    The stored contents are re-validated and their sha256 recomputed: a row whose bytes no
    longer match the reviewed hash is never published. None when nothing was claimed.
    """
    cur = await conn.execute(
        """
        UPDATE codaf.skill_additions
        SET status = 'publishing', approved_by = %s, approved_at = NOW(), updated_at = NOW()
        WHERE addition_id = %s AND launched_by = %s AND status = 'pending'
          AND bundle_sha256 = %s
        RETURNING contents
        """,
        (owner, addition_id, owner, expected_sha256),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    try:
        bundle = _decode_bundle(row[0])
    except SkillBundleError as exc:
        await finish_addition(conn, addition_id=addition_id, status="failed", reason=str(exc))
        return None
    if bundle.sha256 != expected_sha256:
        await finish_addition(
            conn, addition_id=addition_id, status="failed",
            reason="the stored bundle no longer matches the reviewed hash",
        )
        return None
    return bundle


async def finish_addition(
    conn: Any,
    *,
    addition_id: str,
    status: str,
    reason: str | None = None,
    published_name: str | None = None,
) -> None:
    cur = await conn.execute(
        """
        UPDATE codaf.skill_additions
        SET status = %s, failure_reason = %s, published_name = %s, updated_at = NOW()
        WHERE addition_id = %s AND status = 'publishing'
        RETURNING launched_by, skill_name
        """,
        (status, (reason or None) and reason[:300], published_name, addition_id),
    )
    row = await cur.fetchone()
    if row is not None and status == "published":
        # One published row per name: an older version must never come back to workers
        await conn.execute(
            """
            UPDATE codaf.skill_additions SET status = 'superseded', updated_at = NOW()
            WHERE launched_by = %s AND skill_name = %s AND status = 'published'
              AND addition_id <> %s
            """,
            (row[0], row[1], addition_id),
        )


async def reject_addition(conn: Any, *, owner: str, addition_id: str) -> bool:
    """Pending, failed, or a publish that never finished (a restart mid-publish) -> rejected."""
    cur = await conn.execute(
        """
        UPDATE codaf.skill_additions SET status = 'rejected', updated_at = NOW()
        WHERE addition_id = %s AND launched_by = %s
          AND (status IN ('pending', 'failed')
               OR (status = 'publishing' AND updated_at < NOW() - INTERVAL '10 minutes'))
        RETURNING addition_id
        """,
        (addition_id, owner),
    )
    return await cur.fetchone() is not None


async def published_name(conn: Any, *, owner: str, addition_id: str) -> str | None:
    cur = await conn.execute(
        """
        SELECT published_name FROM codaf.skill_additions
        WHERE addition_id = %s AND launched_by = %s AND status = 'published'
        """,
        (addition_id, owner),
    )
    row = await cur.fetchone()
    return row[0] if row is not None else None


async def mark_removed(conn: Any, *, owner: str, addition_id: str) -> None:
    """Every published row of that name: out of every later worker archive."""
    await conn.execute(
        """
        UPDATE codaf.skill_additions SET status = 'removed', updated_at = NOW()
        WHERE launched_by = %s AND status = 'published' AND skill_name = (
            SELECT skill_name FROM codaf.skill_additions
            WHERE addition_id = %s AND launched_by = %s
        )
        """,
        (owner, addition_id, owner),
    )


async def published_worker_skills(conn: Any) -> list[tuple[str, dict[str, bytes]]]:
    """``(skill name, files)`` for each published addition, newest per name (worker archives)."""
    cur = await conn.execute(
        """
        SELECT DISTINCT ON (skill_name) skill_name, contents FROM codaf.skill_additions
        WHERE status = 'published' ORDER BY skill_name, approved_at DESC
        """
    )
    out: list[tuple[str, dict[str, bytes]]] = []
    for name, contents in await cur.fetchall():
        try:
            out.append((name, _decode_bundle(contents).files))
        except SkillBundleError as exc:
            # e.g. approved before #233 widened the hidden-character check. The view still
            # lists it in use, so say so here (the name and message are app-checked text).
            logger.warning("Added skill %s left out of worker archives: %s", name[:64], exc)
    return out
