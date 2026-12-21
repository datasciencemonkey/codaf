"""Custom-catalog A2UI v1.0 validator (no basicCatalog) & monotonic SSE envelope streamer."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from codaf.db.pool import DbTarget, acquire_connection

DEFAULT_MAX_CACHED_SURFACES = 64

_CATALOG_PATH = Path(__file__).resolve().parents[3] / "shared" / "a2ui-catalog.json"
_CATALOG_DATA = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))

ALLOWED_COMPONENTS: frozenset[str] = frozenset(_CATALOG_DATA["components"])
COMPONENT_SCHEMAS: dict[str, dict[str, list[str]]] = dict(
    _CATALOG_DATA.get("componentSchemas") or {}
)
ALLOWED_ACTIONS: frozenset[str] = frozenset(_CATALOG_DATA["allowedActions"])
MAX_DEPTH: int = int(_CATALOG_DATA["maxDepth"])
MAX_PAYLOAD_BYTES: int = int(_CATALOG_DATA["maxPayloadBytes"])

_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_RAW_HTML_RE = re.compile(r"<[a-zA-Z/!][^>]*>")
_JSON_POINTER_RE = re.compile(r"^(/([^/~]|~[01])*)*$")


def escape_markdown_html(text: str) -> str:
    """Escape raw HTML tags while preserving SQL comparisons like `a < 10 AND b > 5`."""
    return _RAW_HTML_RE.sub(
        lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"),
        text,
    )


class A2UIValidationError(ValueError):
    """Raised when an A2UI v1.0 message violates catalog, depth, size, Markdown, URL, or action."""


def _validate_url(url: str, *, workspace_host: str) -> None:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        raise A2UIValidationError(f"openUrl scheme {parsed.scheme!r} not in allowlist (https only)")
    host = (parsed.hostname or "").lower()
    allowed_hosts = {"github.com", workspace_host.strip().lower()}
    if host not in allowed_hosts:
        raise A2UIValidationError(
            f"openUrl host {host!r} not in allowlist ({sorted(allowed_hosts)})"
        )


def is_allowed_open_url(url: str, *, workspace_host: str) -> bool:
    """True when `url` passes the same `openUrl` allowlist the validator enforces."""
    try:
        _validate_url(url, workspace_host=workspace_host)
    except A2UIValidationError:
        return False
    return True


def _validate_value(val: Any, *, workspace_host: str) -> None:
    if isinstance(val, dict):
        if "@path" in val:
            ptr = str(val["@path"])
            if not _JSON_POINTER_RE.match(ptr):
                raise A2UIValidationError(f"Invalid RFC 6901 JSON Pointer in @path: {ptr!r}")
        if "@call" in val:
            fn_name = str(val["@call"])
            if fn_name == "openUrl":
                _validate_url(str(val.get("url") or ""), workspace_host=workspace_host)
            elif fn_name == "invoke_codaf_action":
                action = str(val.get("action") or "")
                if action not in ALLOWED_ACTIONS:
                    raise A2UIValidationError(
                        f"invoke_codaf_action {action!r} is privileged or not allowlisted"
                    )
            else:
                raise A2UIValidationError(f"Unknown A2UI @call function: {fn_name!r}")
        for sub in val.values():
            _validate_value(sub, workspace_host=workspace_host)
    elif isinstance(val, list):
        for item in val:
            _validate_value(item, workspace_host=workspace_host)


def _validate_component(node: dict[str, Any], *, depth: int, workspace_host: str) -> None:
    if depth > MAX_DEPTH:
        raise A2UIValidationError(f"A2UI component tree depth exceeds maximum ({MAX_DEPTH})")
    comp_type = str(node.get("component") or "")
    if comp_type not in ALLOWED_COMPONENTS:
        raise A2UIValidationError(
            f"Component {comp_type!r} is not in custom catalog (basicCatalog is never registered)"
        )
    props = node.get("props") or {}
    if not isinstance(props, dict):
        raise A2UIValidationError("Component props must be a JSON object")

    if comp_type == "Markdown":
        text = str(props.get("text") or "")
        if _MD_IMAGE_RE.search(text):
            raise A2UIValidationError(
                "Markdown image syntax is disabled to block pixel exfiltration"
            )
        if _RAW_HTML_RE.search(text):
            raise A2UIValidationError("Raw HTML is forbidden inside A2UI Markdown components")

    _validate_value(props, workspace_host=workspace_host)

    for child in node.get("children") or []:
        if not isinstance(child, dict):
            raise A2UIValidationError("A2UI child node must be an object")
        _validate_component(child, depth=depth + 1, workspace_host=workspace_host)


def validate_a2ui_message(message: dict[str, Any], *, workspace_host: str) -> None:
    """Validate an A2UI v1.0 message against CoDAF's canonical custom catalog and safety limits."""
    raw = json.dumps(message, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise A2UIValidationError(f"A2UI payload exceeds max size ({MAX_PAYLOAD_BYTES} bytes)")
    if message.get("version") != "1.0":
        raise A2UIValidationError("A2UI message must declare version == '1.0'")

    msg_keys = {"createSurface", "updateComponents", "updateDataModel"} & set(message.keys())
    if not msg_keys:
        raise A2UIValidationError("A2UI v1.0 message missing standard payload key")

    if "updateComponents" in message:
        comps = (message["updateComponents"] or {}).get("components") or []
        for comp in comps:
            _validate_component(comp, depth=1, workspace_host=workspace_host)
    if "updateDataModel" in message:
        _validate_value(message["updateDataModel"], workspace_host=workspace_host)


@dataclass(slots=True)
class A2UISurfaceState:
    surface_id: str
    envelopes: list[dict[str, Any]] = field(default_factory=list)
    completed: bool = True
    updated: asyncio.Event = field(default_factory=asyncio.Event)
    # #220: what the contract's `turn` frame says about an agent turn on this surface
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    activity: str | None = None  # the step in plain words while the agent works
    error: str | None = None  # plain words, once the turn failed

    @property
    def current_seq(self) -> int:
        return len(self.envelopes)


class A2UIEngine:
    """Manages validated A2UI v1.0 surfaces, bounded LRU cache & live SSE streaming (#60)."""

    def __init__(
        self,
        *,
        workspace_host: str,
        db: DbTarget | None = None,
        max_cached_surfaces: int = DEFAULT_MAX_CACHED_SURFACES,
    ) -> None:
        self._workspace_host = workspace_host
        self._db = db
        self._max_cached_surfaces = max(1, max_cached_surfaces)
        self._surfaces: OrderedDict[str, A2UISurfaceState] = OrderedDict()

    @property
    def workspace_host(self) -> str:
        """Host the `openUrl` allowlist accepts besides github.com."""
        return self._workspace_host

    def _evict_if_needed(self) -> None:
        while len(self._surfaces) > self._max_cached_surfaces:
            # Prefer evicting completed surfaces first so active streams stay resident
            evict_key = next(
                (k for k, s in self._surfaces.items() if s.completed),
                next(iter(self._surfaces)),
            )
            self._surfaces.pop(evict_key, None)

    def begin_async_surface(self, surface_id: str | None = None) -> str:
        """Allocate a live incomplete surface for an async 202 A2UI turn stream."""
        sid = surface_id or f"surf_{uuid.uuid4().hex[:12]}"
        surf = A2UISurfaceState(surface_id=sid, completed=False)
        self._surfaces[sid] = surf
        self._surfaces.move_to_end(sid)
        self._evict_if_needed()
        return sid

    def complete_surface(self, surface_id: str) -> None:
        """Mark an async surface complete and wake all live SSE subscribers."""
        surf = self._surfaces.get(surface_id)
        if surf is not None:
            surf.completed = True
            surf.updated.set()

    def set_activity(self, surface_id: str, activity: str | None) -> None:
        """The agent turn's current step (#220), in plain words; None while it thinks."""
        surf = self._surfaces.get(surface_id)
        if surf is not None and surf.activity != activity:
            surf.activity = activity
            surf.updated.set()

    async def record_turn_error(self, surface_id: str, error: str) -> None:
        """Mark the turn on ``surface_id`` failed (#220), live and on its newest stored row, so
        ``GET /api/conversation`` reads it back as an error. ``error`` is app-written plain
        words, never upstream text."""
        surf = self._surfaces.get(surface_id)
        if surf is not None:
            surf.error = error
            surf.updated.set()
        if self._db is None:
            return
        async with acquire_connection(self._db) as conn:
            await conn.execute(
                """
                UPDATE codaf.a2ui_surfaces SET turn_error = %s
                WHERE surface_id = %s AND envelope_seq = (
                    SELECT MAX(envelope_seq) FROM codaf.a2ui_surfaces WHERE surface_id = %s
                )
                """,
                (error, surface_id, surface_id),
            )

    def emit(self, surface_id: str, message: dict[str, Any]) -> dict[str, Any]:
        validate_a2ui_message(message, workspace_host=self._workspace_host)
        surf = self._surfaces.get(surface_id)
        if surf is None:
            surf = A2UISurfaceState(surface_id=surface_id, completed=True)
            self._surfaces[surface_id] = surf
        self._surfaces.move_to_end(surface_id)
        seq = surf.current_seq + 1
        envelope = {
            "envelope_seq": seq,
            "surface_id": surface_id,
            "message": message,
        }
        surf.envelopes.append(envelope)
        surf.updated.set()
        self._evict_if_needed()
        return envelope

    def push_existing_envelope(
        self,
        surface_id: str,
        envelope: dict[str, Any],
    ) -> dict[str, Any]:
        """Rebind a validated envelope onto an async surface_id and notify subscribers."""
        msg = dict(envelope["message"])
        for key in ("updateComponents", "updateDataModel", "createSurface"):
            if isinstance(msg.get(key), dict) and "surfaceId" in msg[key]:
                msg[key] = {**msg[key], "surfaceId": surface_id}
        emitted = self.emit(surface_id, msg)
        if "conversation_id" in envelope:
            emitted["conversation_id"] = envelope["conversation_id"]
        return emitted

    async def persist_envelope(
        self,
        envelope: dict[str, Any],
        *,
        team_id: str = "default",
        launched_by: str = "owner",
        factory_id: str | None = None,
        conversation_id: str | None = None,
        mode: str | None = None,
        prompt: str | None = None,
    ) -> None:
        """Persist a validated envelope to codaf.a2ui_surfaces when Postgres is wired."""
        if self._db is None:
            return
        async with acquire_connection(self._db) as conn:
            await conn.execute(
                """
                INSERT INTO codaf.a2ui_surfaces
                  (surface_id, envelope_seq, conversation_id, team_id, launched_by,
                   factory_id, mode, prompt, envelope_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (surface_id, envelope_seq) DO UPDATE
                SET mode = COALESCE(EXCLUDED.mode, codaf.a2ui_surfaces.mode),
                    prompt = COALESCE(EXCLUDED.prompt, codaf.a2ui_surfaces.prompt)
                """,
                (
                    str(envelope["surface_id"]),
                    int(envelope["envelope_seq"]),
                    conversation_id,
                    team_id,
                    launched_by,
                    factory_id,
                    mode,
                    prompt,
                    json.dumps(envelope),
                ),
            )

    def create_turn_surface(
        self,
        *,
        mode: str,
        prompt: str,
        answer_text: str,
        title: str | None = None,
    ) -> dict[str, Any]:
        surface_id = f"surf_{uuid.uuid4().hex[:12]}"
        default_title = {
            "ask_genie": "Genie One",
            "plan_coding": "CoDAF Planner",
        }.get(mode, "CoDAF Assistant")
        heading = (title or "").strip() or default_title
        msg = {
            "version": "1.0",
            "updateComponents": {
                "surfaceId": surface_id,
                "components": [
                    {
                        "id": "root",
                        "component": "Card",
                        "props": {"title": heading},
                        "children": [
                            {
                                "id": "answer-md",
                                "component": "Markdown",
                                "props": {"text": escape_markdown_html(answer_text)},
                            },
                        ],
                    }
                ],
            },
        }
        return self.emit(surface_id, msg)

    def create_structured_surface(
        self,
        *,
        title: str | None,
        mode: str,
        blocks: list[dict[str, Any]],
        data_model: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build and validate a structured custom-catalog surface (+ optional updateDataModel).

        ``title=None`` leaves the card untitled (the catalog's ``Card.title`` is optional)."""
        surface_id = f"surf_{uuid.uuid4().hex[:12]}"
        children: list[dict[str, Any]] = []
        for idx, raw_block in enumerate(blocks):
            if not isinstance(raw_block, dict):
                raise A2UIValidationError(f"Block #{idx} must be a JSON object")
            comp = str(raw_block.get("component") or "")
            if comp not in ALLOWED_COMPONENTS:
                raise A2UIValidationError(
                    f"Component {comp!r} is not in custom catalog ({sorted(ALLOWED_COMPONENTS)})"
                )
            props = dict(raw_block.get("props") or {})
            schema = COMPONENT_SCHEMAS.get(comp, {})
            for req in schema.get("required", []):
                if req not in props:
                    raise A2UIValidationError(
                        f"Component {comp!r} missing required prop {req!r}"
                    )
            if comp == "Markdown" and isinstance(props.get("text"), str):
                props["text"] = escape_markdown_html(props["text"])
            node: dict[str, Any] = {
                "id": str(raw_block.get("id") or f"blk_{idx}"),
                "component": comp,
                "props": props,
            }
            if raw_block.get("children"):
                node["children"] = list(raw_block["children"])
            children.append(node)

        msg: dict[str, Any] = {
            "version": "1.0",
            "updateComponents": {
                "surfaceId": surface_id,
                "components": [
                    {
                        "id": "root",
                        "component": "Card",
                        "props": (
                            {} if title is None else {"title": title.strip() or f"CoDAF ({mode})"}
                        ),
                        "children": children,
                    }
                ],
            },
        }
        if data_model is not None:
            msg["updateDataModel"] = data_model
        return self.emit(surface_id, msg)

    def get_surface(self, surface_id: str) -> A2UISurfaceState | None:
        return self._surfaces.get(surface_id)

    async def get_surface_async(self, surface_id: str) -> A2UISurfaceState | None:
        """Look up surface in memory, falling back to codaf.a2ui_surfaces after app restarts."""
        cached = self._surfaces.get(surface_id)
        if cached is not None:
            return cached
        if self._db is None:
            return None
        async with acquire_connection(self._db) as conn:
            cur = await conn.execute(
                """
                SELECT envelope_json, created_at, turn_error
                FROM codaf.a2ui_surfaces
                WHERE surface_id = %s
                ORDER BY envelope_seq ASC
                """,
                (surface_id,),
            )
            rows = await cur.fetchall()
        if not rows:
            return None
        state = A2UISurfaceState(
            surface_id=surface_id,
            envelopes=[dict(r[0]) for r in rows],
            completed=True,
            started_at=min(r[1] for r in rows),
            error=rows[-1][2],
        )
        self._surfaces[surface_id] = state
        self._surfaces.move_to_end(surface_id)
        self._evict_if_needed()
        return state
