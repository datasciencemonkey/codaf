"""Publish skills to the owner's UC skills schema (issue #187, PartyFact spec §10).

* **Where:** ``<catalog>.partyfact_<user_short>``. The catalog is chosen at first run (default:
  the workspace default catalog) and stored as a setting (``codaf.skills_settings``);
  ``<user_short>`` is the owner's email local part, lowercased, non-alphanumerics -> ``_``.
* **Who:** the owner, through the secure-code credential only (the caller passes a
  ``UcSkillsClient`` whose token source is the secure-code provider). No new app scope.
* **How:** create the ``SKILL`` securable, upload every bundle file, delete files no longer in
  the bundle, finalize, then stamp the comment with the bundle sha256. The stamp is written
  last, so an interrupted publish is redone on the next run, and an unchanged skill is skipped.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable

from codaf.skills.bundle import SkillBundle, bundle_from_directory
from codaf.skills.databricks import ALL_DATABRICKS_SKILLS, DATABRICKS_SKILLS_ROOT
from codaf.skills.partner import ALL_PARTNER_SKILLS, PARTNER_SKILLS_ROOT
from codaf.skills.uc import UcSkillsClient, UcSkillsError

SCHEMA_PREFIX = "partyfact_"
MARKER_PREFIX = "PartyFact skill, bundle sha256 "
SCHEMA_COMMENT = "PartyFact skills (main agent Skills MCP and workers). Managed by PartyFact."
_UPLOAD_CONCURRENCY = 8

Progress = Callable[[int, int, str], None]


def user_short(email: str) -> str:
    local = (email or "").split("@", 1)[0].lower()
    return re.sub(r"[^a-z0-9]", "_", local) or "owner"


def skills_schema_name(email: str) -> str:
    return f"{SCHEMA_PREFIX}{user_short(email)}"


def marker_comment(bundle: SkillBundle) -> str:
    return f"{MARKER_PREFIX}{bundle.sha256}"


def vendored_bundles() -> list[tuple[str, SkillBundle]]:
    """``(skill_id, bundle)`` for every vendored skill; the folder name is the UC skill id."""
    out = [(s, bundle_from_directory(DATABRICKS_SKILLS_ROOT / s)) for s in ALL_DATABRICKS_SKILLS]
    out += [(s, bundle_from_directory(PARTNER_SKILLS_ROOT / s)) for s in ALL_PARTNER_SKILLS]
    return out


async def publish_bundle(
    client: UcSkillsClient, *, catalog: str, schema: str, skill_id: str, bundle: SkillBundle
) -> str:
    """Publish one bundle as ``catalog.schema.skill_id``: ``"published"`` or ``"unchanged"``."""
    full = f"{catalog}.{schema}.{skill_id}"
    marker = marker_comment(bundle)
    existing = await client.get_skill(full)
    if existing is not None and existing.get("comment") == marker and existing.get(
        "finalize_time"
    ):
        return "unchanged"
    if existing is None:
        try:
            await client.create_skill(catalog, schema, skill_id, comment="")
        except UcSkillsError as exc:
            if exc.status != 409:
                raise
    stale: list[str] = []
    if existing is not None:
        stale = [p for p in await client.list_files(catalog, schema, skill_id)
                 if p not in bundle.files]
    gate = asyncio.Semaphore(_UPLOAD_CONCURRENCY)

    async def _put(rel: str) -> None:
        async with gate:
            await client.upload_file(catalog, schema, skill_id, rel, bundle.files[rel])

    async def _drop(rel: str) -> None:
        async with gate:
            await client.delete_file(catalog, schema, skill_id, rel)

    await asyncio.gather(*(_put(rel) for rel in bundle.files))
    await asyncio.gather(*(_drop(rel) for rel in stale))
    await client.finalize(full)
    await client.set_comment(full, marker)
    return "published"


async def publish_vendored(
    client: UcSkillsClient,
    *,
    catalog: str,
    schema: str,
    on_progress: Progress | None = None,
) -> dict[str, int | bool]:
    """Create the schema if needed and publish every vendored skill (skipping unchanged ones)."""
    created = await client.ensure_owned_schema(catalog, schema, comment=SCHEMA_COMMENT)
    bundles = vendored_bundles()
    counts = {"published": 0, "unchanged": 0}
    for i, (skill_id, bundle) in enumerate(bundles, 1):
        result = await publish_bundle(
            client, catalog=catalog, schema=schema, skill_id=skill_id, bundle=bundle
        )
        counts[result] += 1
        if on_progress is not None:
            on_progress(i, len(bundles), skill_id)
    return {**counts, "schema_created": created}
