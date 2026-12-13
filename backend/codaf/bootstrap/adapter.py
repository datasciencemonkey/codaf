"""Dual-mode AgentSetupAdapter: Marketplace-safe zero-PAT default + optional dev ug mode."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from codaf.protocols import CredentialBroker


class SetupMode(StrEnum):
    ZERO_PAT = "zero_pat"
    UG = "ug"


class AgentSetupAdapter:
    """Configures coding harnesses against Databricks Unity Gateway without legacy setup scripts."""

    def __init__(self, *, broker: CredentialBroker, workspace_host: str) -> None:
        self._broker = broker
        self._workspace_host = workspace_host.rstrip("/")

    async def build_harness_config(
        self,
        *,
        mode: SetupMode = SetupMode.ZERO_PAT,
        target: str = "sandbox",
        mcp_services: list[str] | None = None,
        api_key_helper_path: str | None = None,
    ) -> dict[str, Any]:
        services = list(mcp_services or ["system.ai.genie_one_mcp"])
        gateway_url = f"{self._workspace_host}/ai-gateway"

        if mode is SetupMode.ZERO_PAT:
            if target == "sandbox":
                return {
                    "mode": SetupMode.ZERO_PAT.value,
                    "target": "sandbox",
                    "gateway_url": gateway_url,
                    "uses_sandbox_default_profile": True,
                    "mcp_services": services,
                }
            # In-app target refreshes short-lived broker OAuth token via ephemeral apiKeyHelper
            return {
                "mode": SetupMode.ZERO_PAT.value,
                "target": target,
                "gateway_url": gateway_url,
                "uses_sandbox_default_profile": False,
                "apiKeyHelper": api_key_helper_path,
                "mcp_services": services,
            }

        return {
            "mode": SetupMode.UG.value,
            "target": target,
            "gateway_url": gateway_url,
            "mcp_services": services,
            "ug_configure_argv": self.build_ug_configure_argv(
                profile="codaf",
                agents=["claude", "codex"],
                mcp_services=services,
            ),
        }

    @staticmethod
    def build_ug_configure_argv(
        *,
        profile: str,
        agents: list[str],
        mcp_services: list[str],
    ) -> list[str]:
        argv = [
            "ug",
            "configure",
            "--profile",
            profile,
            "--agents",
            ",".join(agents),
            "--enable-databricks-ai-tools",
        ]
        if mcp_services:
            argv.extend(["--mcp", ",".join(mcp_services)])
        return argv
