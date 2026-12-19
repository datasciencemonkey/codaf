#!/usr/bin/python3 -I
"""pf-otel-headers: the OTel auth header helper for Claude and Codex (spec §9.4).

Installed root-owned (0755) at ``/opt/partyfact/hooks/pf-otel-headers``. Claude's
``otelHeadersHelper`` and Codex's ``[otel] headers_helper`` run it and read one JSON object of
headers from stdout: ``{"Authorization": "Bearer <token>"}``. The token is the Sandbox's DEFAULT
profile token (refreshed by the platform), obtained with the same trusted-CLI rule as the hooks,
so no static token is ever written to a file (verified live on Codex 0.178, #140).
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import pf_common  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    config_path = args[1] if len(args) >= 2 and args[0] == "--config" else None
    try:
        cfg = pf_common.load_config(config_path or pf_common.GUARD_CONFIG_PATH)
        token = pf_common.get_token(cfg)
    except Exception as exc:  # noqa: BLE001 - no header means the exporter gets a 401
        sys.stderr.write(f"pf-otel-headers: {type(exc).__name__}\n")
        return 1
    sys.stdout.write(json.dumps({"Authorization": f"Bearer {token}"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
