"""Write the frontend/backend contract into ``shared/`` (#198).

* ``shared/openapi.json``: the main app's OpenAPI document, built through its factory
  (``create_main_app``) with fixed settings, so the output never depends on the caller's env.
  Production keeps ``openapi_url`` off; this script is the only way the document leaves the app.
* ``shared/events.schema.json``: the live event frames (``codaf.api.views.events_json_schema``).

Operation ``summary``, ``description`` and ``operationId`` are dropped: FastAPI derives them
from handler names and docstrings, which are backend implementation details. The contract is
the paths, methods, parameters, bodies and schemas, so a docstring edit is not a contract
change. Schema descriptions (the view models' field docs) stay.

``uv run --no-sync python scripts/export_openapi.py`` rewrites both files; ``--check`` only
reports drift (exit 1). ``tests/test_contract_drift_198.py`` fails while the committed files
are stale.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from codaf.api.views import events_json_schema
from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker

ROOT = Path(__file__).resolve().parents[1]
OPENAPI = "shared/openapi.json"
EVENTS = "shared/events.schema.json"
REGENERATE = "uv run --no-sync python scripts/export_openapi.py"
# Every feature is on: the contract describes the whole app, and a build with a feature off
# serves a subset of it (#369).
_EXPORT_ENV = {
    "CODAF_DEV_MODE": "false",
    "CODAF_DEVELOPER_MODE": "true",
    "CODAF_BUILD_VARIANT": "dev",
    "CODAF_OWNER_USER": "openapi-export",
    "CODAF_APP_HOST": "codaf.example.invalid",
    "CODAF_CSRF_SECRET": "openapi-export-not-a-secret-0000",
}
_OPERATION_PROSE = ("summary", "description", "operationId")
_METHODS = frozenset({"get", "put", "post", "delete", "patch", "options", "head", "trace"})


def build_openapi() -> dict[str, Any]:
    app = create_main_app(settings=load_settings(_EXPORT_ENV), broker=FakeCredentialBroker())
    schema = app.openapi()
    for operations in schema.get("paths", {}).values():
        for method, operation in operations.items():
            if method in _METHODS:
                for key in _OPERATION_PROSE:
                    operation.pop(key, None)
    return schema


def _render(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def render_contract() -> dict[str, str]:
    """``{repo-relative path: file text}`` of every contract file."""
    return {OPENAPI: _render(build_openapi()), EVENTS: _render(events_json_schema())}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report drift, write nothing")
    args = parser.parse_args(argv)
    stale = []
    for rel, text in render_contract().items():
        path = ROOT / rel
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        stale.append(rel)
        if not args.check:
            path.write_text(text, encoding="utf-8")
    if args.check and stale:
        print(f"Stale: {', '.join(stale)}. Run `{REGENERATE}`.", file=sys.stderr)
        return 1
    print(f"{'Wrote' if stale else 'Up to date:'} {', '.join(stale) or OPENAPI + ', ' + EVENTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
