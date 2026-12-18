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

SCOPES = "model-serving ai-gateway unity-catalog genie files offline_access"
# The knob renders plain text, and real Chrome breaks after an ASCII hyphen ("ai-|gateway" on an
# iPhone). Knob copy shows scopes with U+2011 (non-breaking hyphen) and points at Setup & Auth,
# whose ASCII chips are the copy-safe source.
SHOWN_SCOPES = SCOPES.replace("-", "\u2011")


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
        (False, None, ["enable_offline_oauth=true", "oauth_client_id=CLIENT_ID"]),
        (False, "custom-app-id", ["enable_offline_oauth=true"]),
        (True, "custom-app-id", []),
    ],
)
def test_missing_dab_vars_are_named_without_contacting_the_idp(
    enabled: bool, client_id: str | None, missing: list[str]
) -> None:
    assert missing_dab_vars(_Settings(enabled=enabled, client_id=client_id)) == missing


def test_unavailable_hint_states_every_prerequisite_and_what_is_missing() -> None:
    hint = unavailable_hint(["enable_offline_oauth=true", "oauth_client_id=CLIENT_ID"])
    assert hint.startswith("Missing: enable_offline_oauth=true, oauth_client_id=CLIENT_ID.")
    for needed in (
        "build_variant=dev",
        "auth_plugin_paths=extras/codaf_night_owl",
        "enable_offline_oauth=true",
        "oauth_client_id=CLIENT_ID",
        "custom OAuth app",
        "device code",
        "Databricks support",
        SHOWN_SCOPES,
        "Setup & Auth",
        "24\u00a0h",  # no-break space: "24 | h" never splits
    ):
        assert needed in hint, needed
    assert "model-serving" not in hint and "ai-gateway" not in hint
    assert "\n" not in hint
    # Real Chrome breaks a line between "=" and "<"/"("/"[": placeholders stay unbreakable.
    assert not any(f"={c}" in hint for c in "<([{")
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
        ["enable_offline_oauth=true", "oauth_client_id=CLIENT_ID"]
    )

    owl = await _start_plugin(_Settings(enabled=False, client_id="custom-app-id"))
    assert owl["detail"].startswith("Missing: enable_offline_oauth=true.")


# ---------------------------------------------------------------------------- IdP error copy
import asyncio  # noqa: E402
import logging  # noqa: E402
from collections.abc import Callable  # noqa: E402

import httpx  # noqa: E402
from codaf_night_owl.mode import NightOwlMode, NightOwlState  # noqa: E402
from codaf_night_owl.prerequisites import SIGN_IN_ERROR_COPY  # noqa: E402

from codaf.auth.databricks_oidc import DatabricksDeviceCodeClient  # noqa: E402
from night_owl_idp import MockIdP  # noqa: E402

WS = "https://ws-127.cloud.databricks.com"
RAW = "RAW-IDP-TEXT-only-for-logs"


class _NoCredentialBroker:
    """No stored session yet: ON has to start the device-code flow."""

    async def get_access_bearer(self, *, min_valid_seconds: float = 0) -> tuple[str, float]:
        raise RuntimeError("no session")

    async def auth_state(self) -> str:
        return "UNAUTHENTICATED"

    async def remaining_ttl_seconds(self) -> int:
        return 0

    async def forget_session(self) -> bool:
        return False


class _NoStore:
    async def save(self, *_: object) -> int:
        raise AssertionError("an error never stores a token")


class _FastTime:
    """Sleeping advances the fake clock at once; `hold` parks the poller until released."""

    def __init__(self) -> None:
        self.t = 1_800_000_000.0
        self.hold: Callable[[], bool] = lambda: False
        self.released = asyncio.Event()

    def clock(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        if self.hold() and not self.released.is_set():
            await self.released.wait()
        self.t += seconds
        await asyncio.sleep(0)


def _rig(idp: MockIdP, ft: _FastTime | None = None) -> tuple[NightOwlMode, TerminalAuthModes]:
    ft = ft or _FastTime()
    device = DatabricksDeviceCodeClient(
        workspace_host=WS,
        cred_store=_NoStore(),  # type: ignore[arg-type]
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(idp),
    )
    mode = NightOwlMode(
        broker=_NoCredentialBroker(),
        device_client=device,
        workspace_host=WS,
        clock=ft.clock,
        sleep=ft.sleep,
    )
    modes = TerminalAuthModes(
        TerminalBearerSource(_obo), obo_source=_obo, store=_Store(), owner_user="owner-127"
    )
    modes.register(mode)
    return mode, modes


def test_every_sign_in_error_copy_fits_the_one_line_error_slot() -> None:
    for code in (
        "invalid_scope",
        "unauthorized_client",
        "invalid_client",
        "access_denied",
        "expired_token",
        "slow_down",
    ):
        copy = SIGN_IN_ERROR_COPY[code]
        assert len(copy) <= 160 and "\n" not in copy, code  # the knob truncates past 160
    assert SIGN_IN_ERROR_COPY["invalid_scope"].count(SHOWN_SCOPES) == 1
    assert "Setup & Auth" in SIGN_IN_ERROR_COPY["invalid_scope"]
    assert "Databricks support" in SIGN_IN_ERROR_COPY["unauthorized_client"]
    assert "oauth_client_id" in SIGN_IN_ERROR_COPY["invalid_client"]
    assert "declined" in SIGN_IN_ERROR_COPY["access_denied"]


def test_knob_copy_has_no_ascii_hyphen_a_browser_could_wrap_at() -> None:
    """Real Chrome wraps "ai-|gateway" / "sign-|in" mid-token in the knob's plain-text lines."""
    import re

    from codaf_night_owl import prerequisites as pre

    copies = [
        unavailable_hint(["enable_offline_oauth=true", "oauth_client_id=CLIENT_ID"]),
        *SIGN_IN_ERROR_COPY.values(),
        pre.DEVICE_CODE_UNSUPPORTED_COPY,
        pre.START_FAILED_COPY,
        pre.SIGN_IN_FAILED_COPY,
        pre.CODE_EXPIRED_COPY,
        pre.SLOW_DOWN_DETAIL,
    ]
    for copy in copies:
        assert not re.search(r"\w-\w", copy), copy


@pytest.mark.parametrize(
    ("status", "code"),
    [(400, "invalid_scope"), (400, "unauthorized_client"), (401, "invalid_client")],
)
async def test_device_start_errors_map_to_next_step_copy_and_raw_text_only_logs(
    status: int, code: str, caplog: pytest.LogCaptureFixture
) -> None:
    idp = MockIdP(WS)
    idp.start_error = (status, {"error": code, "error_description": RAW})
    mode, modes = _rig(idp)
    with caplog.at_level(logging.WARNING, logger="codaf_night_owl.mode"):
        with pytest.raises(TerminalAuthModeError) as err:
            await modes.select(MODE_ID)
    assert str(err.value) == SIGN_IN_ERROR_COPY[code]
    st = await mode.knob_status()
    assert st["state"] == "off" and st["error"] == SIGN_IN_ERROR_COPY[code]
    assert RAW not in str(err.value) and RAW not in repr(st)
    assert code in caplog.text and RAW in caplog.text


async def test_workspace_without_device_code_says_ask_databricks_support() -> None:
    idp = MockIdP(WS)
    idp.advertise_device_code = False
    _, modes = _rig(idp)
    with pytest.raises(TerminalAuthModeError) as err:
        await modes.select(MODE_ID)
    assert "device code" in str(err.value) and "Databricks support" in str(err.value)


async def test_unknown_start_failure_points_at_the_oauth_app_prerequisites() -> None:
    idp = MockIdP(WS)
    idp.start_error = (500, {"message": RAW})
    _, modes = _rig(idp)
    with pytest.raises(TerminalAuthModeError) as err:
        await modes.select(MODE_ID)
    assert "oauth_client_id" in str(err.value) and RAW not in str(err.value)


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "access_denied"),
        (400, "expired_token"),
        (401, "invalid_client"),
        (400, "unauthorized_client"),
    ],
)
async def test_device_poll_errors_map_to_next_step_copy(
    status: int, code: str, caplog: pytest.LogCaptureFixture
) -> None:
    idp = MockIdP(WS)
    idp.poll_error = (status, {"error": code, "error_description": RAW})
    mode, modes = _rig(idp)
    with caplog.at_level(logging.WARNING, logger="codaf_night_owl.mode"):
        await modes.select(MODE_ID)
        assert mode.state is NightOwlState.ENABLING
        await mode.wait_flow()
    st = await mode.knob_status()
    assert st["state"] == "off" and st["error"] == SIGN_IN_ERROR_COPY[code]
    assert RAW not in repr(st)
    assert code in caplog.text and RAW in caplog.text


async def test_slow_down_backs_off_says_so_and_names_it_if_the_code_runs_out() -> None:
    idp = MockIdP(WS, pending_polls=10**6)
    idp.slow_down_always = True
    ft = _FastTime()
    ft.hold = lambda: idp.device_polls >= 2
    mode, modes = _rig(idp, ft)
    await modes.select(MODE_ID)
    for _ in range(100):
        if idp.device_polls >= 2:
            break
        await asyncio.sleep(0.01)
    st = await mode.knob_status()
    assert st["state"] == "enabling" and "check less often" in (st["detail"] or "")
    ft.released.set()
    await mode.wait_flow()
    st = await mode.knob_status()
    assert st["state"] == "off" and st["error"] == SIGN_IN_ERROR_COPY["slow_down"]
    # Each slow_down added 5 s: far fewer polls than the 600 s / 1 s a fixed interval would make.
    assert idp.device_polls < 20


def test_readme_and_spec_describe_the_device_code_design_not_pat_rotation() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    spec = (ROOT / "docs/superpowers/specs/2026-12-13-codaf-design.md").read_text(encoding="utf-8")
    for doc in (readme, spec):
        assert "multi-day rotation" not in doc
        assert "PAT rotator" not in doc and "PAT-rotation" not in doc
        assert "24 h" in doc
        for name, value in DAB_VARS[:3]:
            assert f"{name}={value}" in doc
        assert SCOPES in doc


# ---------------------------------------------------------------------------- review follow-ups
async def test_one_early_slow_down_then_no_approval_blames_expiry_not_databricks() -> None:
    from codaf_night_owl.prerequisites import CODE_EXPIRED_COPY

    idp = MockIdP(WS, pending_polls=10**6)
    idp.slow_down_once = True
    mode, modes = _rig(idp)
    await modes.select(MODE_ID)
    await mode.wait_flow()
    st = await mode.knob_status()
    assert st["state"] == "off" and st["error"] == CODE_EXPIRED_COPY


async def test_network_failure_says_try_again_not_fix_your_config() -> None:
    from codaf_night_owl.prerequisites import UNREACHABLE_COPY

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    mode, modes = _rig(offline)  # type: ignore[arg-type]
    with pytest.raises(TerminalAuthModeError) as err:
        await modes.select(MODE_ID)
    assert str(err.value) == UNREACHABLE_COPY and "oauth_client_id" not in UNREACHABLE_COPY


def test_log_fields_escape_the_idp_error_code() -> None:
    from codaf_night_owl.prerequisites import log_fields

    from codaf.auth.databricks_oidc import DatabricksOIDCError

    _, code, desc = log_fields(
        DatabricksOIDCError("x", error="evil\nFORGED line", error_description="d\nx")
    )
    assert "\n" not in code and "\n" not in desc
