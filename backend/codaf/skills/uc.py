"""Unity Catalog skills REST client (issue #187), in process over ``httpx``.

The contract, verified live on 9cefok on 2026-12-19 (``project-knowhow/skills-mcp-187.md``):

* ``POST /api/2.1/unity-catalog/skills?parent=schemas/<cat>.<schema>&skill_id=<id>`` with
  ``{"comment": ...}`` creates the ``SKILL`` securable (409 ``ALREADY_EXISTS`` if taken);
* ``PUT /api/2.0/fs/files/Skills/<cat>/<schema>/<id>/<path>`` uploads a bundle file (204;
  parents are implicit, and an unset ``overwrite`` replaces);
* ``POST /api/2.1/unity-catalog/skills/<cat>.<schema>.<id>/finalize`` validates SKILL.md and sets
  ``bundle_name`` / ``description`` / ``finalize_time``; only finalized skills appear in the
  Skills MCP;
* ``GET``/``PATCH``/``DELETE /api/2.1/unity-catalog/skills/<full name>``,
  ``GET .../skills?parent=``, ``GET /api/2.0/fs/directories/Skills/...`` and
  ``GET``/``DELETE /api/2.0/fs/files/Skills/...``.

Every call here is a **write or read as the owner through the secure-code credential**
(``token_source``); no new app scope is needed. Errors carry the HTTP status and a checked
Databricks error code only, never response text or the token.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import httpx

TokenSource = Callable[[], Awaitable[str]]

_ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
# UC names: what we create (partyfact_<user>), and what the owner may type as a source.
UC_NAME_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}")
MAX_DOWNLOAD_BYTES = 1024 * 1024
_DEFAULT_NAMESPACE_PATH = "/api/2.0/settings/types/default_namespace_ws/names/default"
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_MAX_LIST_REQUESTS = 200


class UcSkillsError(RuntimeError):
    """A Unity Catalog call failed. Never carries response text or credentials."""

    def __init__(self, op: str, status: int, code: str | None = None) -> None:
        self.op = op
        self.status = status
        self.code = code
        super().__init__(f"Unity Catalog {op} failed (HTTP {status}{', ' + code if code else ''})")


class SchemaNotOwnedError(UcSkillsError):
    """The skills schema exists but the signed-in user does not own it (#187 review B1)."""

    def __init__(self, full_name: str) -> None:
        super().__init__("verify schema owner", 409, "SCHEMA_NOT_OWNED")
        self.args = (
            f"{full_name} already exists and you do not own it; choose another catalog",
        )


def check_uc_part(value: str, what: str) -> str:
    if not isinstance(value, str) or not UC_NAME_PART.fullmatch(value):
        raise ValueError(f"invalid {what} name")
    return value


def _files_path(catalog: str, schema: str, skill: str, rel: str = "") -> str:
    base = "/".join(quote(p, safe="") for p in ("Skills", catalog, schema, skill))
    if rel:
        base += "/" + "/".join(quote(p, safe="") for p in rel.split("/"))
    return base


class UcSkillsClient:
    def __init__(
        self,
        *,
        workspace_host: str,
        token_source: TokenSource,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._host = workspace_host.rstrip("/")
        self._token_source = token_source
        self._transport = transport

    async def _request(
        self,
        op: str,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        content: bytes | None = None,
        ok: tuple[int, ...] = (200,),
    ) -> httpx.Response:
        token = await self._token_source()
        headers = {"Authorization": f"Bearer {token}"}
        if content is not None:
            headers["Content-Type"] = "application/octet-stream"
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=_TIMEOUT, follow_redirects=False
            ) as client:
                resp = await client.request(
                    method,
                    f"{self._host}{path}",
                    params=params,
                    json=json_body,
                    content=content,
                    headers=headers,
                )
        except httpx.HTTPError:
            raise UcSkillsError(op, 0, "UNREACHABLE") from None
        if resp.status_code not in ok:
            code = None
            try:
                body = resp.json()
                raw = body.get("error_code") if isinstance(body, dict) else None
                code = raw if isinstance(raw, str) and _ERROR_CODE.fullmatch(raw) else None
            except ValueError:
                pass
            raise UcSkillsError(op, resp.status_code, code)
        return resp

    # --- Catalog and schema -----------------------------------------------------------------

    async def default_catalog(self) -> str | None:
        """The workspace default catalog (``default_namespace_ws`` setting), or None."""
        try:
            resp = await self._request("default catalog", "GET", _DEFAULT_NAMESPACE_PATH)
        except UcSkillsError as exc:
            if exc.status == 404:
                return None
            raise
        value = ((resp.json() or {}).get("namespace") or {}).get("value")
        return value if isinstance(value, str) and UC_NAME_PART.fullmatch(value) else None

    async def current_user(self) -> str:
        """The token's user name (SCIM ``/Me``)."""
        body = (await self._request("current user", "GET", "/api/2.0/preview/scim/v2/Me")).json()
        name = body.get("userName") if isinstance(body, dict) else None
        if not isinstance(name, str) or not name:
            raise UcSkillsError("current user", 200, "NO_USER_NAME")
        return name

    async def schema_owner(self, catalog: str, schema: str) -> str | None:
        full = f"{check_uc_part(catalog, 'catalog')}.{check_uc_part(schema, 'schema')}"
        try:
            resp = await self._request(
                "get schema", "GET", f"/api/2.1/unity-catalog/schemas/{full}"
            )
        except UcSkillsError as exc:
            if exc.status == 404:
                return None
            raise
        owner = (resp.json() or {}).get("owner")
        return owner if isinstance(owner, str) else None

    async def ensure_owned_schema(self, catalog: str, schema: str, *, comment: str) -> bool:
        """Create ``catalog.schema``, or accept an existing one only if this user owns it.

        A schema someone else created under our name (or another owner whose email local part
        maps to the same ``partyfact_<user_short>``) could serve the main agent skills the owner
        never approved, so it raises ``SchemaNotOwnedError``. True when it was created.
        """
        if await self.ensure_schema(catalog, schema, comment=comment):
            return True
        owner, me = await self.schema_owner(catalog, schema), await self.current_user()
        if owner is None or owner.lower() != me.lower():
            raise SchemaNotOwnedError(f"{catalog}.{schema}")
        return False

    async def ensure_schema(self, catalog: str, schema: str, *, comment: str) -> bool:
        """Create ``catalog.schema``; False when it already exists."""
        try:
            await self._request(
                "create schema",
                "POST",
                "/api/2.1/unity-catalog/schemas",
                json_body={
                    "name": check_uc_part(schema, "schema"),
                    "catalog_name": check_uc_part(catalog, "catalog"),
                    "comment": comment,
                },
            )
        except UcSkillsError as exc:
            if exc.status == 409 or exc.code == "SCHEMA_ALREADY_EXISTS":
                return False
            raise
        return True

    # --- Skills -------------------------------------------------------------------------------

    async def list_skills(self, catalog: str, schema: str) -> list[dict[str, Any]]:
        parent = f"schemas/{check_uc_part(catalog, 'catalog')}.{check_uc_part(schema, 'schema')}"
        out: list[dict[str, Any]] = []
        params: dict[str, Any] = {"parent": parent, "page_size": 200}
        for _ in range(50):  # 10k skills; a server that never ends paging cannot hang us
            body = (await self._request("list skills", "GET", "/api/2.1/unity-catalog/skills",
                                        params=params)).json()
            out += [s for s in (body.get("skills") or []) if isinstance(s, dict)]
            token = body.get("next_page_token")
            if not token:
                break
            params["page_token"] = token
        return out

    async def get_skill(self, full_name: str) -> dict[str, Any] | None:
        try:
            resp = await self._request(
                "get skill", "GET", f"/api/2.1/unity-catalog/skills/{quote(full_name, safe='.')}"
            )
        except UcSkillsError as exc:
            if exc.status == 404:
                return None
            raise
        return resp.json()

    async def create_skill(
        self, catalog: str, schema: str, skill_id: str, *, comment: str
    ) -> dict[str, Any]:
        resp = await self._request(
            "create skill",
            "POST",
            "/api/2.1/unity-catalog/skills",
            params={
                "parent": f"schemas/{check_uc_part(catalog, 'catalog')}."
                f"{check_uc_part(schema, 'schema')}",
                "skill_id": check_uc_part(skill_id, "skill"),
            },
            json_body={"comment": comment},
        )
        return resp.json()

    async def set_comment(self, full_name: str, comment: str) -> None:
        await self._request(
            "update skill",
            "PATCH",
            f"/api/2.1/unity-catalog/skills/{quote(full_name, safe='.')}",
            params={"update_mask": "comment"},
            json_body={"comment": comment},
        )

    async def finalize(self, full_name: str) -> dict[str, Any]:
        resp = await self._request(
            "finalize skill",
            "POST",
            f"/api/2.1/unity-catalog/skills/{quote(full_name, safe='.')}/finalize",
        )
        return resp.json()

    async def delete_skill(self, full_name: str) -> None:
        await self._request(
            "delete skill",
            "DELETE",
            f"/api/2.1/unity-catalog/skills/{quote(full_name, safe='.')}",
            ok=(200, 404),
        )

    # --- Bundle files (Files API under /Skills) -------------------------------------------------

    async def upload_file(
        self, catalog: str, schema: str, skill: str, rel: str, data: bytes
    ) -> None:
        await self._request(
            "upload skill file",
            "PUT",
            "/api/2.0/fs/files/" + _files_path(catalog, schema, skill, rel),
            params={"overwrite": "true"},
            content=data,
            ok=(200, 201, 204),
        )

    async def delete_file(self, catalog: str, schema: str, skill: str, rel: str) -> None:
        await self._request(
            "delete skill file",
            "DELETE",
            "/api/2.0/fs/files/" + _files_path(catalog, schema, skill, rel),
            ok=(200, 204, 404),
        )

    async def list_files(self, catalog: str, schema: str, skill: str) -> list[str]:
        """Every bundle file as a path relative to the skill folder (directories walked)."""
        prefix = "/" + "/".join(("Skills", catalog, schema, skill)) + "/"
        pending = [""]
        out: list[str] = []
        requests = 0
        while pending:
            rel_dir = pending.pop()
            params: dict[str, Any] = {}
            for _ in range(50):
                requests += 1
                if requests > _MAX_LIST_REQUESTS or len(out) > 2000:
                    raise UcSkillsError("list skill files", 413, "TOO_MANY_FILES")
                body = (
                    await self._request(
                        "list skill files",
                        "GET",
                        "/api/2.0/fs/directories/" + _files_path(catalog, schema, skill, rel_dir),
                        params=params or None,
                    )
                ).json()
                for entry in body.get("contents") or []:
                    path = entry.get("path") if isinstance(entry, dict) else None
                    if not isinstance(path, str) or not path.startswith(prefix):
                        continue
                    rel = path[len(prefix):].strip("/")
                    if not rel or rel.count("/") >= 8 or ".." in rel.split("/"):
                        continue  # the server named something odd; never walk or fetch it
                    (pending if entry.get("is_directory") else out).append(rel)
                token = body.get("next_page_token")
                if not token:
                    break
                params = {"page_token": token}
        return sorted(out)

    async def download_file(self, catalog: str, schema: str, skill: str, rel: str) -> bytes:
        """One bundle file's bytes, refused past ``MAX_DOWNLOAD_BYTES``."""
        token = await self._token_source()
        url = f"{self._host}/api/2.0/fs/files/" + _files_path(catalog, schema, skill, rel)
        async with httpx.AsyncClient(
            transport=self._transport, timeout=_TIMEOUT, follow_redirects=False
        ) as client, client.stream(
            "GET", url, headers={"Authorization": f"Bearer {token}"}
        ) as resp:
            if resp.status_code != 200:
                raise UcSkillsError("download skill file", resp.status_code)
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf += chunk
                if len(buf) > MAX_DOWNLOAD_BYTES:
                    raise UcSkillsError("download skill file", 413, "FILE_TOO_LARGE")
        return bytes(buf)
