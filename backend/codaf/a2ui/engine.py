"""Custom-catalog A2UI v1.0 validator (no basicCatalog) & monotonic SSE envelope streamer."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

_CATALOG_PATH = Path(__file__).resolve().parents[3] / "shared" / "a2ui-catalog.json"
_CATALOG_DATA = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))

ALLOWED_COMPONENTS: frozenset[str] = frozenset(_CATALOG_DATA["components"])
ALLOWED_ACTIONS: frozenset[str] = frozenset(_CATALOG_DATA["allowedActions"])
MAX_DEPTH: int = int(_CATALOG_DATA["maxDepth"])
MAX_PAYLOAD_BYTES: int = int(_CATALOG_DATA["maxPayloadBytes"])

_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_RAW_HTML_RE = re.compile(r"<[a-zA-Z/!][^>]*>")
_JSON_POINTER_RE = re.compile(r"^(/([^/~]|~[01])*)*$")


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

    @property
    def current_seq(self) -> int:
        return len(self.envelopes)


class A2UIEngine:
    """Manages validated A2UI v1.0 surfaces and monotonic SSE envelopes."""

    def __init__(self, *, workspace_host: str) -> None:
        self._workspace_host = workspace_host
        self._surfaces: dict[str, A2UISurfaceState] = {}

    def emit(self, surface_id: str, message: dict[str, Any]) -> dict[str, Any]:
        validate_a2ui_message(message, workspace_host=self._workspace_host)
        surf = self._surfaces.setdefault(surface_id, A2UISurfaceState(surface_id=surface_id))
        seq = surf.current_seq + 1
        envelope = {
            "envelope_seq": seq,
            "surface_id": surface_id,
            "message": message,
        }
        surf.envelopes.append(envelope)
        return envelope

    def create_turn_surface(self, *, mode: str, prompt: str, answer_text: str) -> dict[str, Any]:
        surface_id = f"surf_{uuid.uuid4().hex[:12]}"
        msg = {
            "version": "1.0",
            "updateComponents": {
                "surfaceId": surface_id,
                "components": [
                    {
                        "id": "root",
                        "component": "Card",
                        "props": {"title": f"CoDAF ({mode})"},
                        "children": [
                            {
                                "id": "badge-mode",
                                "component": "Badge",
                                "props": {"label": mode},
                            },
                            {
                                "id": "answer-md",
                                "component": "Markdown",
                                "props": {"text": answer_text},
                            },
                        ],
                    }
                ],
            },
        }
        return self.emit(surface_id, msg)

    def get_surface(self, surface_id: str) -> A2UISurfaceState | None:
        return self._surfaces.get(surface_id)
