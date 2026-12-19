"""``FakeUc``: an in-memory Unity Catalog skills API + Skills MCP for tests (#187).

Shapes follow the live 9cefok spike (``project-knowhow/skills-mcp-187.md``): skill rows with
``name = skills/<cat>.<schema>.<id>``, Files API bundles under ``/Skills/...``, ``finalize``
reading the SKILL.md frontmatter, and the stateless JSON-RPC Skills MCP at
``/ai-gateway/skills/?schema=`` whose errors are JSON-RPC errors on HTTP 200.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import unquote

import httpx

from codaf.skills.bundle import SkillBundleError, parse_frontmatter

TOKEN = "secure-code-token-xyz"


class FakeUc:
    def __init__(self, *, default_catalog: str | None = "main", token: str = TOKEN) -> None:
        self.default = default_catalog
        self.token = token
        self.schemas: set[str] = set()
        self.me = "owner@example.com"  # SCIM /Me userName of the token's user
        self.schema_owners: dict[str, str] = {}  # default owner: self.me
        self.skills: dict[str, dict[str, Any]] = {}  # full name -> row
        self.files: dict[str, dict[str, bytes]] = {}  # full name -> {rel: bytes}
        self.calls: list[tuple[str, str]] = []
        self.auth_headers: set[str] = set()
        self.fail: dict[tuple[str, str], int] = {}  # (method, path prefix) -> status

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    @staticmethod
    def _err(status: int, code: str) -> httpx.Response:
        return httpx.Response(status, json={"error_code": code, "message": f"{code} detail"})

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        self.calls.append((request.method, path))
        self.auth_headers.add(request.headers.get("authorization", ""))
        for (method, prefix), status in self.fail.items():
            if request.method == method and path.startswith(prefix):
                return self._err(status, "INTERNAL_ERROR")
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return self._err(401, "UNAUTHENTICATED")
        if path == "/api/2.0/settings/types/default_namespace_ws/names/default":
            if self.default is None:
                return self._err(404, "RESOURCE_DOES_NOT_EXIST")
            return httpx.Response(200, json={"namespace": {"value": self.default}})
        if path == "/api/2.0/preview/scim/v2/Me":
            return httpx.Response(200, json={"userName": self.me})
        if path.startswith("/api/2.1/unity-catalog/schemas/") and request.method == "GET":
            full = path.removeprefix("/api/2.1/unity-catalog/schemas/")
            if full not in self.schemas:
                return self._err(404, "SCHEMA_DOES_NOT_EXIST")
            return httpx.Response(
                200, json={"full_name": full, "owner": self.schema_owners.get(full, self.me)}
            )
        if path == "/api/2.1/unity-catalog/schemas" and request.method == "POST":
            body = json.loads(request.content)
            full = f"{body['catalog_name']}.{body['name']}"
            if full in self.schemas:
                return self._err(409, "SCHEMA_ALREADY_EXISTS")
            self.schemas.add(full)
            return httpx.Response(200, json={"full_name": full})
        if path == "/api/2.1/unity-catalog/skills":
            parent = request.url.params["parent"].removeprefix("schemas/")
            if parent not in self.schemas:
                return self._err(404, "SCHEMA_DOES_NOT_EXIST")
            if request.method == "GET":
                rows = [r for f, r in self.skills.items() if f.rsplit(".", 1)[0] == parent]
                return httpx.Response(200, json={"skills": rows})
            skill_id = request.url.params["skill_id"].lower()
            full = f"{parent}.{skill_id}"
            if full in self.skills:
                return self._err(409, "ALREADY_EXISTS")
            self.skills[full] = {
                "name": f"skills/{full}",
                "comment": json.loads(request.content).get("comment"),
                "securable_type": "SKILL",
            }
            self.files[full] = {}
            return httpx.Response(200, json=self.skills[full])
        if path.startswith("/api/2.1/unity-catalog/skills/"):
            rest = path.removeprefix("/api/2.1/unity-catalog/skills/")
            finalize = rest.endswith("/finalize")
            full = rest.removesuffix("/finalize")
            row = self.skills.get(full)
            if row is None:
                return self._err(404, "NOT_FOUND")
            if finalize:
                md = self.files[full].get("SKILL.md")
                if md is None:
                    return self._err(404, "NOT_FOUND")
                try:
                    name, desc = parse_frontmatter(md.decode())
                except SkillBundleError:
                    return self._err(400, "INVALID_PARAMETER_VALUE")
                row.update(bundle_name=name, description=desc, finalize_time="2026-12-19T00:00Z")
                return httpx.Response(200, json=row)
            if request.method == "GET":
                return httpx.Response(200, json=row)
            if request.method == "PATCH":
                row["comment"] = json.loads(request.content).get("comment")
                return httpx.Response(200, json=row)
            if request.method == "DELETE":
                del self.skills[full]
                del self.files[full]
                return httpx.Response(200, json={})
        for api in ("/api/2.0/fs/files/Skills/", "/api/2.0/fs/directories/Skills/"):
            if path.startswith(api):
                return self._files(request, api, path.removeprefix(api))
        if path == "/ai-gateway/skills/":
            return self._mcp(request)
        return self._err(404, "ENDPOINT_NOT_FOUND")

    def _files(self, request: httpx.Request, api: str, rest: str) -> httpx.Response:
        cat, schema, skill, *rel = rest.rstrip("/").split("/")
        full = f"{cat}.{schema}.{skill}"
        bundle = self.files.get(full)
        if bundle is None:
            return self._err(404, "NOT_FOUND")
        rel_path = "/".join(rel)
        if api.endswith("directories/Skills/"):
            prefix = f"{rel_path}/" if rel_path else ""
            entries: dict[str, bool] = {}
            for p in bundle:
                if p.startswith(prefix):
                    head, _, tail = p[len(prefix):].partition("/")
                    entries[prefix + head] = bool(tail)
            base = f"/Skills/{cat}/{schema}/{skill}/"
            return httpx.Response(
                200,
                json={
                    "contents": [
                        {"path": base + p + ("/" if d else ""), "is_directory": d}
                        for p, d in sorted(entries.items())
                    ]
                },
            )
        if request.method == "PUT":
            bundle[rel_path] = request.content
            return httpx.Response(204)
        if request.method == "DELETE":
            bundle.pop(rel_path, None)
            return httpx.Response(204)
        if rel_path not in bundle:
            return self._err(404, "FILES_API_FILE_NOT_FOUND")
        return httpx.Response(200, content=bundle[rel_path])

    # --- Skills MCP -----------------------------------------------------------------------------

    def _finalized(self, schema: str) -> list[tuple[str, dict[str, Any]]]:
        return [
            (f, r) for f, r in sorted(self.skills.items())
            if f.rsplit(".", 1)[0] == schema and r.get("finalize_time")
        ]

    def _mcp(self, request: httpx.Request) -> httpx.Response:
        msg = json.loads(request.content)
        mid = msg.get("id")
        method = msg.get("method")

        def ok(result: Any) -> httpx.Response:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": mid, "result": result})

        def err(code: int, message: str) -> httpx.Response:
            return httpx.Response(
                200, json={"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}
            )

        if method == "initialize":
            return ok({"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                       "serverInfo": {"name": "skills-mcp", "version": "0.1.0"}})
        if method == "notifications/initialized":
            return httpx.Response(200, text="200 OK")
        if method == "tools/list":
            tools = [{"name": n, "inputSchema": {"type": "object"}} for n in (
                "load_skill", "get_skill_files", "list_skills", "create_skill",
                "update_skill", "delete_skill")]
            for schema in request.url.params.get_list("schema"):
                tools += [{"name": f"skill_{f}", "inputSchema": {"type": "object"}}
                          for f, _ in self._finalized(schema)]
            return ok({"tools": tools})
        if method != "tools/call":
            return err(-32601, "Method not implemented yet")
        name = msg["params"]["name"]
        args = msg["params"].get("arguments") or {}
        if name == "list_skills":
            rows = self._finalized(f"{args['catalog']}.{args['schema']}")
            if not rows:
                return ok({"content": [{"type": "text", "text": "No skills found"}]})
            text = "\n".join(f"- {f}: {r['description']}" for f, r in rows)
            found = f"Found {len(rows)} skill(s)\n{text}"
            return ok({"content": [{"type": "text", "text": found}]})
        if name in {"load_skill", "get_skill_files"}:
            bundle = self.files.get(args["full_name"])
            if bundle is None:
                return err(-32600, f"Skill not found: {args['full_name']}")
            if name == "load_skill":
                body = bundle["SKILL.md"].decode()
                return ok({"content": [{"type": "text",
                                        "text": f"[Loaded {args['full_name']}]\n\n{body}"}]})
            missing = [p for p in args["paths"] if p not in bundle]
            if missing:
                return err(-32600, f"Skill file(s) not found under: {missing}")
            text = "\n".join(f"=== {p} ===\n{bundle[p].decode()}" for p in args["paths"])
            return ok({"content": [{"type": "text", "text": text}]})
        return err(-32601, f"Unknown tool: {name}")
