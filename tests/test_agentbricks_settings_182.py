"""#182 / #257: CODAF_MAIN_AGENT selects the chat main agent; Agent Bricks is the default."""

from __future__ import annotations

import pytest

from codaf.config import ConfigurationError, load_settings

_BASE = {"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"}


def test_main_agent_defaults_to_agentbricks() -> None:
    assert load_settings(_BASE).main_agent == "agentbricks"


def test_main_agent_still_accepts_the_orchestrator() -> None:
    assert load_settings({**_BASE, "CODAF_MAIN_AGENT": " Orchestrator "}).main_agent == (
        "orchestrator"
    )


def test_main_agent_rejects_unknown_values() -> None:
    with pytest.raises(ConfigurationError, match="CODAF_MAIN_AGENT"):
        load_settings({**_BASE, "CODAF_MAIN_AGENT": "langgraph"})
