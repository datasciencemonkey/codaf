"""TDD: Night Owl states its exact prerequisites and maps IdP errors to next steps (#127).

No network and no real tokens: the IdP is `night_owl_idp.MockIdP` behind `httpx.MockTransport`.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
EXTRAS_SRC = ROOT / "extras" / "codaf_night_owl"
if str(EXTRAS_SRC) not in sys.path:
    sys.path.insert(0, str(EXTRAS_SRC))

from codaf_night_owl.mode import MODE_ID  # noqa: E402
from codaf_night_owl.plugin import NightOwlAuthPlugin  # noqa: E402
from codaf_night_owl.prerequisites import (  # noqa: E402
    DAB_VARS,
    missing_dab_vars,
    unavailable_hint,
)
from codaf_night_owl.scopes import NIGHT_OWL_SCOPES  # noqa: E402

from codaf.terminal.auth_modes import TerminalAuthModeError, TerminalAuthModes  # noqa: E402
from codaf.terminal.bearer_source import Bearer, TerminalBearerSource  # noqa: E402

SCOPES = "model-serving ai-gateway genie files offline_access"


class _Settings:
    def __init__(self, *, enabled: bool, client_id: str | None) -> None:
        self.enable_offline_oauth = enabled
        self.oauth_client_id = client_id


def test_dab_vars_are_the_real_bundle_variables_wired_to_the_app_env() -> None:
    """Every var the hint names exists in databricks.yml and reaches the app as its env var."""
    dab = yaml.safe_load((ROOT / "databricks.yml").read_text())
    env = {
        e["name"]: e.get("value")
        for e in dab["resources"]["apps"]["codaf_app"]["config"]["env"]
    }
    assert [name for name, _ in DAB_VARS] == [
        "build_variant",
        "auth_plugin_paths",
        "enable_offline_oauth",
        "oauth_client_id",
    ]
    for name, _ in DAB_VARS:
        assert name in dab["variables"], name
        assert env[f"CODAF_{name.upper()}"] == f"${{var.{name}}}", name
    assert dict(DAB_VARS)["auth_plugin_paths"] == "extras/codaf_night_owl"
    assert (EXTRAS_SRC / "pyproject.toml").is_file()
    # Marketplace keeps every Night Owl prerequisite off.
    mp = dab["targets"]["marketplace"]["variables"]
    assert mp["build_variant"] == "marketplace" and mp["auth_plugin_paths"] == "none"
    assert dab["variables"]["enable_offline_oauth"]["default"] == "false"
    assert dab["variables"]["oauth_client_id"]["default"] == "unconfigured"


def test_the_scopes_named_are_exactly_the_scopes_requested() -> None:
    assert " ".join(NIGHT_OWL_SCOPES) == SCOPES


@pytest.mark.parametrize(
    ("enabled", "client_id", "missing"),
    [
        (False, None, ["enable_offline_oauth=true", "oauth_client_id=<id>"]),
        (False, "custom-app-id", ["enable_offline_oauth=true"]),
        (True, "custom-app-id", []),
    ],
)
def test_missing_dab_vars_are_named_without_contacting_the_idp(
    enabled: bool, client_id: str | None, missing: list[str]
) -> None:
    assert missing_dab_vars(_Settings(enabled=enabled, client_id=client_id)) == missing


def test_unavailable_hint_states_every_prerequisite_and_what_is_missing() -> None:
    hint = unavailable_hint(["enable_offline_oauth=true", "oauth_client_id=<id>"])
    assert hint.startswith("Missing: enable_offline_oauth=true, oauth_client_id=<id>.")
    for needed in (
        "build_variant=dev",
        "auth_plugin_paths=extras/codaf_night_owl",
        "enable_offline_oauth=true",
        "oauth_client_id=<id>",
        "custom OAuth app",
        "device code",
        "Databricks support",
        SCOPES,
        "24 h",
    ):
        assert needed in hint, needed
    assert "\n" not in hint
    assert "CODAF_" not in hint  # DAB var names, not env names
    # Nothing missing that the app can see: no "Missing" line, the rest is unchanged.
    assert not unavailable_hint([]).startswith("Missing")
    assert unavailable_hint([]).endswith(hint.split(". ", 1)[1])


class _Store:
    async def get(self, owner: str) -> str | None:
        return None

    async def set(self, owner: str, mode_id: str) -> None:
        pass


async def _obo() -> Bearer:
    return Bearer(token="obo-tok", expires_on=2_000_000_000, origin="obo")


async def _start_plugin(settings: Any, device_client: Any = None) -> dict[str, Any]:
    modes = TerminalAuthModes(
        TerminalBearerSource(_obo), obo_source=_obo, store=_Store(), owner_user="owner-127"
    )

    class _Ctx:
        terminal_modes = modes
        broker = object()
        device_code_client = device_client
        workspace_host = "https://ws-127.cloud.databricks.com"

    _Ctx.settings = settings  # type: ignore[attr-defined]
    await NightOwlAuthPlugin().start(_Ctx())
    knob = await modes.knob()
    assert knob is not None
    owl = next(o for o in knob["options"] if o["id"] == MODE_ID)
    with pytest.raises(TerminalAuthModeError):
        await modes.select(MODE_ID)
    return owl


async def test_plugin_hint_names_the_missing_dab_vars() -> None:
    owl = await _start_plugin(_Settings(enabled=False, client_id=None))
    assert owl["state"] == "unavailable"
    assert owl["detail"] == unavailable_hint(
        ["enable_offline_oauth=true", "oauth_client_id=<id>"]
    )

    owl = await _start_plugin(_Settings(enabled=False, client_id="custom-app-id"))
    assert owl["detail"].startswith("Missing: enable_offline_oauth=true.")
