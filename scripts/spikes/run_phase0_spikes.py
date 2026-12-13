#!/usr/bin/env python3
"""Phase 0 Live Verification Spike Runner (S1-S3, S5-S9) for workspace profile `9cefok`.

Run once the Arca egress /32 IPs are allowlisted on fevm-serverless-9cefok.cloud.databricks.com:
    uv run --no-sync python scripts/spikes/run_phase0_spikes.py --profile 9cefok
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _run_cmd(argv: list[str], timeout: int = 30) -> dict[str, Any]:
    try:
        proc = subprocess.run(  # noqa: S603
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip()[:1200],
            "stderr": proc.stderr.strip()[:1200],
        }
    except Exception as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc)}


def run_spikes(profile: str) -> dict[str, Any]:
    dbx = shutil.which("databricks") or "databricks"
    report: dict[str, Any] = {
        "profile": profile,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "spikes": {},
    }

    # S1: Workspace auth & reachability
    report["spikes"]["S1_auth_me"] = _run_cmd([dbx, "current-user", "me", "--profile", profile])
    # S5/S6: Sandbox API & CLI v1.31+ availability
    report["spikes"]["S5_sandbox_list"] = _run_cmd([dbx, "sandbox", "list", "--profile", profile])
    # S8: Lakebase Postgres API availability
    report["spikes"]["S8_postgres_projects"] = _run_cmd(
        [dbx, "postgres", "list-projects", "--profile", profile]
    )
    # S7/S1: Apps list + AI Gateway model services
    report["spikes"]["S7_apps_list"] = _run_cmd([dbx, "apps", "list", "--profile", profile])
    report["spikes"]["S1_ai_gateway"] = _run_cmd(
        [dbx, "ai-gateway", "list-model-services", "--profile", profile]
    )
    # S9: Container / host UID & cgroup version check
    cgroup_v2 = Path("/sys/fs/cgroup/memory.max").exists()
    report["spikes"]["S9_local_host"] = {
        "ok": True,
        "uid": os.getuid(),
        "non_root": os.getuid() != 0,
        "cgroup_v2": cgroup_v2,
        "tmux_path": shutil.which("tmux"),
        "ug_path": shutil.which("ug"),
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run CoDAF Phase 0 live verification spikes")
    parser.add_argument("--profile", default="9cefok", help="Databricks CLI profile")
    parser.add_argument("--out", default=None, help="Optional JSON output path")
    args = parser.parse_args()

    result = run_spikes(args.profile)
    rendered = json.dumps(result, indent=2)
    if args.out:
        Path(args.out).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if result["spikes"]["S1_auth_me"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
