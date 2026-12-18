"""Real-Chrome CUJ: one truthful Browser Terminal readiness signal (#126) and the disabled
terminal + friendly setup errors (#128). FAKE tokens only, offline installers.

A real `UgTerminalProvisioner` (fake runner / installers, a real `TerminalBearerSource` seam and
`TerminalAuthModes` knob with a stand-in unattended mode that speaks the Night Owl plugin's own
badge copy) sits behind the live DualListenerServer + Postgres 16.2. Each scenario is swapped in
on the server loop, then real headless Chrome checks the pill, auth line, knob badge and the
topology's Unity Gateway node agree, at 1280x840 and 390x844, light and dark.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from codaf.config import load_settings
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.protocols import FakeCredentialBroker
from codaf.server import DualListenerServer
from codaf.terminal.auth_modes import InMemoryTerminalAuthModeStore, TerminalAuthModes
from codaf.terminal.bearer_source import Bearer, TerminalBearerSource
from codaf.terminal.tool_install import ToolInstallError
from codaf.terminal.ug_wiring import UgTerminalProvisioner
from test_e2e_playwright_cuj import (
    CHROME_PATH,
    FRONTEND_DIST,
    _assert_contained,
    _free_port,
    _has_playwright_and_chrome,
)

EXTRAS_SRC = Path(__file__).resolve().parents[1] / "extras" / "codaf_night_owl"
if str(EXTRAS_SRC) not in sys.path:
    sys.path.insert(0, str(EXTRAS_SRC))

from codaf_night_owl.mode import _BADGES, LABEL, NightOwlState  # noqa: E402

WS = "https://dbc-cuj-126.cloud.databricks.com"
VIEWS = [
    ("desktop", {"width": 1280, "height": 840}),
    ("iphone", {"width": 390, "height": 844}),
]
BAR = '[data-testid="terminal-ug-bar"]'
# Every token that must never be split across lines (#126: "ai-gateway" wrapped on iPhone).
_SPLIT_TOKENS_JS = """() => {
    const out = [];
    const sel = '.codaf-ug-scope, .codaf-pill, .codaf-ug-auth-badge, '
        + '[data-testid="terminal-ug-bar"] button';
    for (const el of document.querySelectorAll(sel)) {
        if (el.getClientRects().length === 0) continue;
        const range = document.createRange();
        range.selectNodeContents(el);
        const tops = new Set([...range.getClientRects()].map((r) => Math.round(r.top)));
        const words = (el.textContent || '').trim().split(/\\s+/).length;
        if (el.classList.contains('codaf-ug-scope') && tops.size > 1) out.push(el.textContent);
        else if (words === 1 && tops.size > 1) out.push(el.textContent);
    }
    return out;
}"""


def _exe(path: Path, body: str = "#!/bin/sh\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class _Switch:
    def __init__(self, serving: bool = True) -> None:
        self.serving = serving

    async def __call__(self) -> Bearer | None:
        if not self.serving:
            return None
        return Bearer(token="fake-cuj-126", expires_on=2_000_000_000, origin="obo")


async def _never() -> Bearer | None:
    return None


class _NightOwlStandIn:
    """Speaks the real plugin's label and badges; its state is set by the scenario."""

    mode_id = "night-owl"
    label = LABEL

    def __init__(self) -> None:
        self.state = NightOwlState.OFF

    def bind(self, controller: TerminalAuthModes) -> None:
        self.controller = controller

    async def knob_status(self) -> dict[str, Any]:
        return {
            "state": str(self.state),
            "badge": _BADGES[self.state],
            "can_forget": self.state != NightOwlState.OFF,
        }

    async def turn_on(self) -> None: ...

    async def turn_off(self) -> None: ...

    async def forget(self) -> None: ...

    async def resume(self) -> None: ...


class _Runner:
    def __init__(
        self, *, uv_missing: bool = False, uv_stderr: str = "", configure_stderr: str = ""
    ) -> None:
        self.uv_missing = uv_missing
        self.uv_stderr = uv_stderr
        self.configure_stderr = configure_stderr

    async def __call__(
        self, argv: list[str], env: dict[str, str], _timeout: float
    ) -> tuple[int, str, str]:
        name = Path(argv[0]).name
        if name == "uv":
            if self.uv_missing:
                raise FileNotFoundError(2, "No such file or directory", "uv")
            if self.uv_stderr:
                return (2, "", self.uv_stderr)
        if argv[-1] == "--version":
            return (0, "Databricks CLI v1.31.0" if name == "databricks" else "0.2.5", "")
        if len(argv) > 1 and argv[1] == "configure" and self.configure_stderr:
            return (1, "", self.configure_stderr)
        return (0, "Configured", "")


# ug 0.2.5's missing-scope error, as logged live on 9cefok (#131).
UC_SCOPE_403 = (
    f"ERROR The access token for {WS} is missing an OAuth scope required by the Unity Gateway "
    'APIs (HTTP 403 Forbidden: {"error_code":403,"message":"Provided OAuth token does not have '
    'required scopes: unity-catalog"}). Re-authenticate to mint a token with the needed '
    f"scopes:\n  databricks auth login --host {WS}\n"
)


def _fail_with(exc: BaseException) -> Any:
    async def _install(**_kwargs: Any) -> Path:
        raise exc

    return _install


def _chained(outer: Exception, inner: Exception) -> Exception:
    try:
        raise outer from inner
    except Exception as exc:  # noqa: BLE001 - a real __cause__ chain
        return exc


def _scenario(
    root: Path,
    name: str,
    *,
    agents: tuple[str, ...] = ("claude", "codex"),
    ug: bool = True,
    cli: bool = True,
    configured: bool = True,
    serving: bool = True,
    knob: NightOwlState | None = None,
    runner: _Runner | None = None,
    cli_installer: Any = None,
    agent_fallbacks: dict[str, Any] | None = None,
) -> UgTerminalProvisioner:
    home = root / name / "home"
    sys_dir = root / name / "sys"
    sys_dir.mkdir(parents=True, exist_ok=True)
    if ug:
        _exe(home / ".local" / "bin" / "ug")
    if cli:
        _exe(sys_dir / "databricks")
    for agent in agents:
        _exe(sys_dir / agent)
    switch = _Switch(serving)
    seam = TerminalBearerSource(switch)
    modes = None
    if knob is not None:
        modes = TerminalAuthModes(
            seam, obo_source=switch, store=InMemoryTerminalAuthModeStore(), owner_user="o"
        )
        mode = _NightOwlStandIn()
        mode.state = knob
        modes.register(mode)
        if knob == NightOwlState.PAUSED_AUTH:
            modes._selected = mode.mode_id
            seam.use(_never, mode=LABEL, scopes=())
        elif knob == NightOwlState.ACTIVE:
            modes._selected = mode.mode_id
            seam.use(
                switch,
                mode=LABEL,
                scopes=("model-serving", "ai-gateway", "unity-catalog", "genie", "files"),
            )
    prov = UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=home,
        metadata_service_url="http://127.0.0.1:9/cuj-126",
        bearer_source=seam,
        auth_modes=modes,
        uv_bin="uv",
        search_path=f"{sys_dir}{os.pathsep}/usr/bin{os.pathsep}/bin",
        runner=runner or _Runner(),
        cli_installer=cli_installer,
        agent_fallbacks=agent_fallbacks if agent_fallbacks is not None else {},
        bearer_probe=lambda: _has(seam),
    )
    prov._configured = configured
    return prov


async def _has(seam: TerminalBearerSource) -> bool:
    return (await seam()) is not None


@pytest.mark.skipif(
    not _has_playwright_and_chrome(),
    reason="Playwright, google-chrome, or built frontend/dist not available in this environment",
)
def test_terminal_truthful_readiness_and_disabled_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    from codaf.db.migrations import run_migrations

    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # never the developer's ~/.databrickscfg
    port = _free_port()
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}

    async def _serve() -> None:
        async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
            await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            await run_migrations(conn)
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_OWNER_USER": "owner-126",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{port}",
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "true",
                }
            )
            srv = DualListenerServer(
                settings=settings,
                webauthn_store=PostgresWebAuthnStore(conn),
                broker=FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=22000),
            )
            srv.main_app.state.db_conn = conn
            srv.path_a_app.state.db_conn = conn
            srv.main_app.state.frontend_dist_dir = FRONTEND_DIST
            holder.update(loop=asyncio.get_running_loop(), srv=srv, settings=settings)
            task = asyncio.create_task(srv.serve())
            await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
            started.set()
            await task

    thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
    thread.start()
    assert started.wait(timeout=15.0)

    def _on_loop(fn: Callable[[], Any]) -> Any:
        async def _run() -> Any:
            out = fn()
            if asyncio.iscoroutine(out):
                out = await out
            return out

        return asyncio.run_coroutine_threadsafe(_run(), holder["loop"]).result(10)

    def _use(prov: UgTerminalProvisioner, *, enabled: bool = True) -> None:
        def _swap() -> None:
            app = holder["srv"].main_app
            app.state.settings = dataclasses.replace(holder["settings"], enable_terminal=enabled)
            app.state.ug_provisioner = prov

        _on_loop(_swap)

    async def _settle(prov: UgTerminalProvisioner) -> None:
        if prov.kick() is not None:
            await prov.wait_idle()

    console_errors: list[str] = []
    page_errors: list[str] = []
    seen: dict[str, dict[str, str]] = {}
    base = f"http://127.0.0.1:{port}/#/terminal"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
            )

            def _shoot(name: str, phase: str, *, topology: bool = False) -> None:
                for view, viewport in VIEWS:
                    for theme in ("light", "dark"):
                        ctx = browser.new_context(viewport=viewport, device_scale_factor=2)
                        ctx.add_init_script(
                            f"window.localStorage.setItem('codaf-theme', '{theme}')"
                        )
                        page = ctx.new_page()
                        page.on(
                            "console",
                            lambda m: console_errors.append(m.text)
                            if m.type == "error"
                            else None,
                        )
                        page.on("pageerror", lambda e: page_errors.append(str(e)))
                        page.goto(base, wait_until="networkidle")
                        if phase == "disabled":
                            page.get_by_test_id("terminal-disabled").wait_for()
                        else:
                            page.wait_for_function(
                                "(s) => document.querySelector('[data-testid=\"terminal-ug-bar\"]')"
                                "?.dataset.phase === s",
                                arg=phase,
                            )
                        where = f"{name} {view} {theme}"
                        _assert_contained(page, where)
                        assert page.evaluate(_SPLIT_TOKENS_JS) == [], f"mid-token wrap in {where}"
                        text = page.locator('section[aria-label="Browser Terminal"]').inner_text()
                        assert "[Errno" not in text and "Traceback" not in text, where
                        gateway = page.evaluate(
                            "() => [...document.querySelectorAll('.codaf-fabric-label')]"
                            ".find((e) => (e.textContent || '').includes('Unity Gateway'))"
                            "?.querySelector('.codaf-fabric-label-detail')?.textContent ?? null"
                        )
                        seen[where] = {
                            "pill": page.locator('[data-testid="terminal-ug-status-pill"]')
                            .all_inner_texts()[0]
                            if phase != "disabled"
                            else "",
                            "text": text,
                            "gateway": gateway or "",
                        }
                        page.locator('section[aria-label="Browser Terminal"]').screenshot(
                            path=str(shots / f"126-{name}-{view}-{theme}.png")
                        )
                        if topology:
                            page.get_by_test_id("factory-topology").screenshot(
                                path=str(shots / f"126-topology-{name}-{view}-{theme}.png")
                            )
                        ctx.close()

            root = tmp_path / "scenarios"
            # 1. Ready: the selected mode (OBO) serves a bearer
            _use(_scenario(root, "ready"))
            _shoot("ready", "ready", topology=True)
            # 2. Configured, but no bearer served: never Ready beside "Waiting"
            _use(_scenario(root, "waiting", serving=False))
            _shoot("waiting", "awaiting_session", topology=True)
            # 3. Paused Night Owl: "Paused · Sign in again" in pill and auth line
            _use(_scenario(root, "paused", knob=NightOwlState.PAUSED_AUTH))
            _shoot("paused", "paused_auth", topology=True)
            # 4. Night Owl On with agents installed keeps the plugin's own copy...
            _use(_scenario(root, "on-agents", knob=NightOwlState.ACTIVE))
            _shoot("on-agents", "ready")
            # 5. ...and without claude/codex claims no agents
            _use(
                _scenario(
                    root, "on-no-agents", agents=(), configured=False, knob=NightOwlState.ACTIVE
                )
            )
            _shoot("on-no-agents", "idle", topology=True)
            # 6. Terminal disabled (Marketplace default): one line, no dead buttons
            _use(_scenario(root, "disabled"), enabled=False)
            _shoot("disabled", "disabled", topology=True)

            # 7. Each friendly setup error (raw errno / stderr only in the server log)
            tls = _chained(
                ToolInstallError("Download failed (ConnectError)"),
                httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
            )
            net = _chained(
                ToolInstallError("Download failed (ConnectError)"),
                httpx.ConnectError("[Errno -2] Name or service not known"),
            )
            bad_sum = ToolInstallError("databricks_cli.zip: checksum mismatch (download rejected)")
            errors = {
                "err-uv": _scenario(root, "err-uv", ug=False, runner=_Runner(uv_missing=True)),
                "err-npm": _scenario(
                    root,
                    "err-npm",
                    agents=(),
                    configured=False,
                    agent_fallbacks={
                        "claude": _fail_with(ToolInstallError("Claude Code: bad version")),
                        "codex": _fail_with(ToolInstallError("Codex: missing bin/codex")),
                    },
                ),
                "err-tls": _scenario(
                    root, "err-tls", cli=False, configured=False, cli_installer=_fail_with(tls)
                ),
                "err-network": _scenario(
                    root, "err-network", cli=False, configured=False, cli_installer=_fail_with(net)
                ),
                "err-checksum": _scenario(
                    root,
                    "err-checksum",
                    cli=False,
                    configured=False,
                    cli_installer=_fail_with(bad_sum),
                ),
                # #131: the session token lacks the new unity-catalog scope.
                "err-uc-scope": _scenario(
                    root,
                    "err-uc-scope",
                    configured=False,
                    runner=_Runner(configure_stderr=UC_SCOPE_403),
                ),
                "err-uc-scope-offline": _scenario(
                    root,
                    "err-uc-scope-offline",
                    configured=False,
                    knob=NightOwlState.ACTIVE,
                    runner=_Runner(configure_stderr=UC_SCOPE_403),
                ),
            }
            for name, prov in errors.items():
                _use(prov)
                _on_loop(lambda prov=prov: _settle(prov))
                _shoot(name, "error")
            browser.close()

        assert page_errors == []
        assert console_errors == []
        for where, got in seen.items():
            name = where.split(" ")[0]
            expect = {
                "ready": ("Ready · system.ai", "databricks runs as you", "Ready · system.ai"),
                "waiting": ("Waiting for your session", "Waiting for your session", "Waiting"),
                "paused": ("Paused · Sign in again", "Paused · Sign in again", "Paused"),
            }.get(name)
            if expect:
                pill, line, gateway = expect
                assert got["pill"] == pill, (where, got)
                assert line in got["text"], (where, got)
                assert got["gateway"].startswith(gateway) or not got["gateway"], (where, got)
                assert ("Ready" in got["text"]) == (name == "ready"), (where, got)
        on = seen["on-agents desktop light"]["text"]
        assert _BADGES[NightOwlState.ACTIVE] in on
        off = seen["on-no-agents desktop light"]["text"]
        assert "agents keep running" not in off and "stays signed in" in off
        disabled = seen["disabled desktop light"]["text"]
        assert "enable_terminal" in disabled and "New Terminal Tab" not in disabled
        assert seen["disabled desktop light"]["gateway"] == "Terminal off"
        assert seen["ready desktop light"]["gateway"] == "Ready · system.ai"
        assert seen["on-no-agents desktop light"]["gateway"] == "Coding agents not set up"
        for name, needle in {
            "err-uv": "uv isn't installed",
            "err-npm": "npm",
            "err-tls": "TLS",
            "err-network": "network",
            "err-checksum": "checksum",
            "err-uc-scope": "Reload the app to approve it",
            "err-uc-scope-offline": "custom OAuth app's scopes",
        }.items():
            assert needle in seen[f"{name} desktop light"]["text"], name
        for name in ("err-uc-scope", "err-uc-scope-offline"):
            text = seen[f"{name} desktop light"]["text"]
            assert "Unity Catalog" in text and "required scopes" not in text, (name, text)
            assert "auth login" not in text and "403" not in text, (name, text)
    finally:
        srv = holder.get("srv")
        loop = holder.get("loop")
        if srv is not None and loop is not None:
            loop.call_soon_threadsafe(srv.request_shutdown)
        thread.join(timeout=5.0)
