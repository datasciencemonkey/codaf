"""RunBundleCompiler: compiles factory config, confirmed preferences & approved ticket snapshot."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from codaf.db.repos import FactoryConfig


class RunBundleCompiler:
    """Compiles a self-contained run bundle directory from the exact approved ticket snapshot."""

    def compile(
        self,
        *,
        dest_dir: Path,
        run_id: str,
        factory_id: str,
        factory_config: FactoryConfig,
        issue_number: int,
        branch: str,
        base_sha: str,
        approved_title: str,
        approved_body: str,
        preferences_prompt: str,
    ) -> dict[str, Any]:
        dest_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, Any] = {
            "run_id": run_id,
            "factory_id": factory_id,
            "issue_number": issue_number,
            "branch": branch,
            "base_sha": base_sha,
            "harness": factory_config.harness,
            "wall_clock_limit_seconds": factory_config.wall_clock_limit_minutes * 60,
            "mcp_services": list(factory_config.mcp_services),
            "skills": list(factory_config.skills),
            "allowed_paths": list(factory_config.allowed_paths),
        }
        (dest_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2),
            encoding="utf-8",
        )

        instructions = [
            f"# CoDAF Run `{run_id}` — Issue #{issue_number}: {approved_title}",
            "",
            "## Factory Intent",
            factory_config.intent,
            "",
            "## Approved Ticket Specification",
            approved_body,
        ]
        if preferences_prompt.strip():
            instructions.extend(["", preferences_prompt.strip()])
        (dest_dir / "instructions.md").write_text("\n".join(instructions) + "\n", encoding="utf-8")

        mcp_cfg = {
            "mcpServers": {
                svc: {"type": "unity_gateway", "securable": svc}
                for svc in factory_config.mcp_services
            }
        }
        (dest_dir / "mcp.json").write_text(json.dumps(mcp_cfg, indent=2), encoding="utf-8")
        return manifest
