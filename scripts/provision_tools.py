#!/usr/bin/env python3
"""Verify installed CoDAF tools and optional binary SHA-256 checksums against tools.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from codaf.bootstrap.verifier import inspect_installed_tools, verify_file_sha256


def main() -> int:
    if len(sys.argv) == 3:
        verify_file_sha256(Path(sys.argv[1]), sys.argv[2])
        print(f"Checksum verified: {sys.argv[1]}")
        return 0
    report = inspect_installed_tools()
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
