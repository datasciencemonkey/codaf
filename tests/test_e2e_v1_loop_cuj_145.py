"""Real-Chrome CUJ for the PartyFact v1 loop (#145). FAKE tokens only, no live workspace or GitHub.

sign in with secure code -> chat -> Approve & Launch -> guarded Sandbox run -> results shown with
the PR link and (#181) the Connected ISV evidence pack, built in the app with validate_pwaf and
downloadable.

The real ``bootstrap_runtime`` loads the secure-code ``broker`` provider against a loopback mock
two-code IdP (``tests/secure_code_idp.py``). The Sandbox slots are fakes: ``InMemorySandboxClient``
(the "agent" commits on top of the pinned base and writes result.json, result.bundle and the hook
logs into a fake run folder), a fake ``prepare_worker`` and the real ``SandboxDispatcher`` reading
that folder. The ``publisher`` slot is the real ``RunPublisher``: real ``BundleChecker`` against a
local bare repo standing in for the public origin, and ``httpx.MockTransport`` for the GitHub Git
Data API. The real worker loop runs in the server's event loop.

Screenshots of every results state at 1440x900 and 390x844, light and dark, land in
``CODAF_CUJ_SCREENSHOT_DIR`` (``145-<state>-<view>-<theme>.png``).
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path
from typing import Any

import httpx
import httpx2
import psycopg
import pytest
from tests.fake_sandbox import ExecCall, InMemorySandboxClient

from codaf.auth.secure_code import sign_in_for
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.execution.sandbox import SandboxDispatcher
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.sandbox import ExecResult
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    REQUIRED_PREFLIGHT_CHECKS,
    PreflightCheck,
    PreparedWorker,
    WorkerAttempt,
)
from codaf.llm.orchestrator import DEFAULT_ORCHESTRATOR_MODEL
from codaf.publisher.run_publisher import OriginRepoCache, RunPublisher
from codaf.runtime import bootstrap_runtime
from codaf.server import DualListenerServer
from cuj_matrix import THEMES, views
from secure_code_idp import SecureCodeIdP, serve_http
from test_e2e_playwright_cuj import (
    CHROME_PATH,
    _assert_contained,
    _free_port,
)
from test_run_publisher_145 import _GitHub, _Origin

pytestmark = pytest.mark.chrome

REPO_ROOT = Path(__file__).resolve().parents[1]
REPO = "acme/connector"
PR_URL = f"https://github.com/{REPO}/pull/7"
VIEWS = {"desktop": {"width": 1440, "height": 900}, "phone": {"width": 390, "height": 844}}


class _Folder:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.written: dict[str, bytes] = {}

    async def read_file(self, path: str, *, max_bytes: int) -> bytes | None:
        return self.files.get(path)

    async def write_file(self, path: str, data: bytes) -> None:
        self.written[path] = data


# The agent's commit: a PWAF connector whose run_tests.sh lacks the RESULT line (one WARN).
CONNECTOR = {
    "src/health.py": "OK = True\n",
    "src/connector.py": (
        'import os\nAPP_AUTH_TYPE = os.environ["APP_AUTH_TYPE"]\n'
        'MODES = ["pat", "oauth_m2m", "u2m_custom_oauth_app", "u2m_token_env"]\n'
        'useragent.with_product("acme-connector", "1.2.0")\n'
    ),
    "run_tests.sh": "#!/bin/sh\nenv -i APP_AUTH_TYPE=pat python -m src.connector\n",
    ".env.template": "DATABRICKS_HOST=\nDATABRICKS_TOKEN=\nDATABRICKS_CLIENT_ID=\n"
    "DATABRICKS_CLIENT_SECRET=\n",
    "build_report.md": "# Build report\nPAT and OAuth M2M pass; U2M needs a browser.\n",
}


async def _prepare(client: Any, attempt: WorkerAttempt) -> PreparedWorker:
    checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
    return PreparedWorker(attempt, checks, AGENT_BINARIES[attempt.harness])


def _agent_handler(origin: _Origin, folder: _Folder, launches: list[str]) -> Any:
    def handler(call: ExecCall) -> ExecResult | None:
        if "pf-launch" in call.argv:
            base_sha, branch, run_folder = call.argv[8], call.argv[9], call.argv[10]
            launches.append(base_sha)
            bundle, sha = origin.agent_bundle(branch, CONNECTOR)
            result = {
                "status": "ok",
                "exit_code": 0,
                "timed_out": False,
                "bundle_sha256": sha,
                "summary": "Added src/health.py with a Lakebase health flag and a unit test.",
            }
            hooks = [
                {"hook": "pf-guard", "tool": "Bash", "decision": "deny", "layer": "mandatory"},
                # Owner decision 2026-12-19: 0.8-0.9 flags (not blocked), >= 0.9 blocks.
                {
                    "hook": "pf-judge",
                    "tool": "Bash",
                    "tool_use_id": "t-6",
                    "outcome": "injection_flagged",
                    "probability": 0.8,
                    "blocked": False,
                    "attention": True,
                },
                {
                    "hook": "pf-judge",
                    "tool": "WebFetch",
                    "tool_use_id": "t-7",
                    "outcome": "injection_blocked",
                    "probability": 0.99,
                    "blocked": True,
                    "attention": True,
                },
            ]
            denial = {
                "tool": "Bash",
                "command": "databricks apps delete codaf",
                "reason": "PartyFact protects its own app, data and credentials",
                "layer": "mandatory",
                "approvable": False,
            }
            folder.files[f"{run_folder}/result.bundle"] = bundle.read_bytes()
            folder.files[f"{run_folder}/hook_events.jsonl"] = (
                "\n".join(json.dumps(h) for h in hooks) + "\n"
            ).encode()
            folder.files[f"{run_folder}/approval_requests.jsonl"] = (
                json.dumps(denial) + "\n"
            ).encode()
            folder.files[f"{run_folder}/result.json"] = json.dumps(result).encode()  # last
            return ExecResult(exit_code=0, stdout="4242\n", stderr="")
        if call.argv[:2] == ("kill", "-0"):
            done = any(k.endswith("/result.json") for k in folder.files)
            return ExecResult(exit_code=1 if done else 0, stdout="", stderr="")
        return None

    return handler


def _anthropic(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "msg_145",
            "type": "message",
            "role": "assistant",
            "model": DEFAULT_ORCHESTRATOR_MODEL,
            "content": [
                {
                    "type": "text",
                    "text": "Connector Factory is ready: approve issue #21 to run it in a "
                    "guarded Sandbox.",
                }
            ],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 40, "output_tokens": 20},
        },
    )


SEEDED = {
    # state label -> (run_id, issue, run state, runs.summary, run_results event data)
    "no-changes": (
        "run_seed_nochg",
        31,
        "needs_human",
        "No changes: the run finished without committing anything, so there is nothing to "
        "publish.",
        {"result_status": "no_commits", "summary": "The connector already passes every check."},
    ),
    "hardening-failed": (
        "run_seed_hard",
        32,
        "failed",
        "hardening_failed: preflight sudo_blocked failed (sudo -n true exited 0)",
        None,
    ),
    "failed": (
        "run_seed_launch",
        35,
        "failed",
        "Launch failed: unsupported_repo: only public GitHub repos are supported in v1, got "
        "'git@github.com:acme/private-connector.git'",
        None,
    ),
    "needs-human": (
        "run_seed_fail",
        33,
        "needs_human",
        "GitHub rejected the publish (HTTP 422): Reference already exists",
        {"result_status": "ok", "summary": "Fixed the retry loop in client.py."},
    ),
    "sign-in-required": ("run_seed_wait", 34, "running", None, None),
}


async def _seed(dsn: str) -> None:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as db:
        for fid, name in (("f-connector", "Connector Factory"), ("f-history", "Earlier runs")):
            tracked = fid == "f-connector"
            await FactoryRepo(db).upsert_factory(
                factory_id=fid,
                team_id="default",
                launched_by="owner-145",
                owner="owner-145",
                name=name,
                config=FactoryConfig(
                    intent="Validate partner connectors for Connected ISV",
                    repo=REPO,
                    default_branch="main",
                    execution_target="sandbox",
                    wall_clock_limit_minutes=30,
                    track="connected_isv" if tracked else None,
                    partner_name="Acme" if tracked else None,
                    tps_ticket="TPS-2181" if tracked else None,
                ),
            )
        await db.execute(
            """
            INSERT INTO codaf.tickets
              (factory_id, issue_number, team_id, launched_by, title, body_hash,
               depends_on, paths, est_usd)
            VALUES ('f-connector', 21, 'default', 'owner-145', 'Add a Lakebase health flag',
                    'hash-21', '{}',
                    ARRAY['src/', 'run_tests.sh', '.env.template', 'build_report.md'], 2.00)
            """
        )
        for run_id, issue, state, summary, data in SEEDED.values():
            await db.execute(
                """
                INSERT INTO codaf.runs
                  (run_id, team_id, launched_by, factory_id, issue_number, target, state,
                   summary, sandbox_name, started_at)
                VALUES (%s, 'default', 'owner-145', 'f-history', %s, 'sandbox', %s, %s, %s,
                        NOW() - make_interval(mins => %s))
                """,
                (run_id, issue, state, summary, f"pf-run-{run_id}", issue),
            )
            if data is not None:
                await db.execute(
                    """
                    INSERT INTO codaf.events
                      (team_id, launched_by, factory_id, run_id, source, type, data)
                    VALUES ('default', 'owner-145', 'f-history', %s, 'run_folder', 'run_results',
                            %s::jsonb)
                    """,
                    (run_id, json.dumps({**data, "convenience_only": True})),
                )


def _run_row(dsn: str, run_id: str) -> Any:
    """Sync read (Playwright's sync API already runs an event loop in this thread)."""
    with psycopg.connect(dsn, autocommit=True) as c:
        return c.execute(
            "SELECT state, summary, base_sha, pr_url FROM codaf.runs WHERE run_id = %s",
            (run_id,),
        ).fetchone()


def test_v1_loop_sign_in_chat_approve_run_results_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    (tmp_path / "origin-src").mkdir()
    origin = _Origin(tmp_path / "origin-src")
    folder = _Folder()
    launches: list[str] = []
    gh = _GitHub()
    clients: list[InMemorySandboxClient] = []

    def _sandbox_client(ctx: Any) -> InMemorySandboxClient:
        client = InMemorySandboxClient(credential_provider=BrokerCredentialProvider(ctx.broker))
        client.add_exec_handler(_agent_handler(origin, folder, launches))
        clients.append(client)
        return client

    runtime.register_component("sandbox_client", _sandbox_client)
    runtime.register_component("prepare_worker", lambda ctx: _prepare)
    runtime.register_component(
        "target_resolver",
        lambda ctx: SandboxDispatcher(
            client=ctx.sandbox_client,
            credentials=BrokerCredentialProvider(ctx.broker),
            prepare_worker=ctx.prepare_worker,
            run_folder_reader=folder,
            # WorkerAttempt needs https; the loopback IdP is http (the fake Sandbox never calls it)
            workspace_host="https://ws-145.cloud.databricks.com",
            owner_workspace_user=ctx.owner_workspace_user,
            poll_interval_seconds=0.05,
        ),
    )
    runtime.register_component(
        "publisher",
        lambda ctx: RunPublisher(
            vault=ctx.github_vault,
            origins=OriginRepoCache(
                tmp_path / "origins", url_for=lambda r: str(origin.bare), allow_file_protocol=True
            ),
            transport=httpx.MockTransport(gh),
        ),
    )

    idp = SecureCodeIdP()
    port = _free_port()
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}

    with serve_http(idp) as ws:

        async def _serve() -> None:
            async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
                await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_OWNER_USER": "owner-145",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{port}",
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "false",
                    # #257: this CUJ mocks the orchestrator's model call; agentbricks is the
                    # default now, and the orchestrator's retirement moves the CUJ to it.
                    "CODAF_MAIN_AGENT": "orchestrator",
                }
            )
            async with bootstrap_runtime(
                settings,
                dsn=pg_dsn,
                workspace_host=ws,
                cred_key="v1:cuj-145-key",
                github_client_id="Iv1.cuj145",
                orchestrator_transport=httpx2.MockTransport(_anthropic),
            ) as rt:
                await _seed(pg_dsn)
                rt.github_vault.set_token_for_testing("gho_cuj145_memory_only", scopes=("repo",))
                srv = DualListenerServer(
                    settings=settings, broker=rt.broker
                )
                rt.attach_to(srv.main_app, srv.path_a_app)
                srv.main_app.state.frontend_dist_dir = REPO_ROOT / "frontend" / "dist"
                stop = asyncio.Event()
                holder.update(loop=asyncio.get_running_loop(), srv=srv, rt=rt, stop=stop)
                worker_task = asyncio.create_task(
                    rt.run_worker_loop(stop, tick_interval_seconds=0.25)
                )
                task = asyncio.create_task(srv.serve())
                await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
                started.set()
                await task
                stop.set()
                await asyncio.wait_for(worker_task, timeout=10)

        thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
        thread.start()
        assert started.wait(timeout=30.0)
        rt = holder["rt"]
        loop = holder["loop"]

        def _on_server(coro: Any) -> Any:
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=15)

        console_errors: list[str] = []
        page_errors: list[str] = []
        base = f"http://127.0.0.1:{port}/"
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
                )

                def _open(view: str, theme: str, hash_: str = "#attention") -> tuple[Any, Any]:
                    ctx = browser.new_context(viewport=VIEWS[view], device_scale_factor=1)
                    ctx.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
                    page = ctx.new_page()
                    page.on(
                        "console",
                        lambda m: console_errors.append(m.text) if m.type == "error" else None,
                    )
                    page.on("pageerror", lambda e: page_errors.append(str(e)))
                    page.goto(base + hash_, wait_until="networkidle")
                    return ctx, page

                def _runs_view(page: Any) -> None:
                    page.evaluate("() => { window.location.hash = '#factories'; }")
                    page.wait_for_selector(".codaf-run-card")

                def _shoot_card(page: Any, run_id: str, name: str, view: str, theme: str) -> None:
                    box = page.get_by_test_id(f"run-results-{run_id}")
                    box.wait_for()
                    box.scroll_into_view_if_needed()
                    page.wait_for_timeout(300)
                    _assert_contained(page, f"results {name} {view} {theme}")
                    html = page.content()
                    for secret in [*idp.issued, "gho_cuj145_memory_only"]:
                        assert secret not in html, f"secret leaked into the page ({name})"
                    page.get_by_test_id(f"run-{run_id}").screenshot(
                        path=str(shots / f"145-{name}-{view}-{theme}.png")
                    )

                # 1. Signed out: a live Sandbox run says so instead of waiting silently.
                ctx, page = _open("desktop", "light")
                _runs_view(page)
                wait_box = page.get_by_test_id("run-results-run_seed_wait")
                wait_box.get_by_text("Sign in with secure code to continue").wait_for()

                # 2. Sign in with secure code, starting from the run card's own button.
                wait_box.get_by_role("button", name="Sign in with secure code").click()
                user_code = page.get_by_test_id("secure-code-user-code")
                user_code.wait_for()
                code_text = (user_code.text_content() or "").strip()
                page.get_by_label("Confirmation code").fill(idp.confirmation_code_for(code_text))
                page.get_by_role("button", name="Finish sign-in").click()
                page.get_by_test_id("secure-code-signed-in").wait_for()
                page.keyboard.press("Escape")

                # 3. Chat with the agent (mock Unity Gateway reply through the real orchestrator).
                page.get_by_role("button", name="Chat", exact=True).click()
                page.get_by_role("button", name="Plan Coding Task").click()
                page.get_by_label("Unified PartyFact Prompt").fill(
                    "Validate my connector repo acme/connector for Connected ISV"
                )
                page.get_by_role("button", name="Submit").click()
                page.wait_for_selector('[data-testid="a2ui-surface"]')
                surface = page.locator('[data-testid="a2ui-surface"]').inner_text()
                assert "approve issue #21" in surface

                # 4. Approve & Launch the ticket (Gate -> pinned base -> guarded Sandbox run).
                page.evaluate("() => { window.location.hash = '#attention'; }")
                page.get_by_role("button", name="Approve & Launch").click()
                page.wait_for_function(
                    "() => (document.querySelector('[data-testid=\"action-banner\"]')"
                    "?.textContent || '').includes('queued for the 6-check Gate')"
                )
                banner = page.locator('[data-testid="action-banner"]').inner_text()
                run_id = banner.split("run ", 1)[1].split(" ", 1)[0]

                # 5. Results shown with the PR link (worker: BundleChecker -> Git Data API PR).
                _runs_view(page)
                results = page.get_by_test_id(f"run-results-{run_id}")
                try:
                    results.get_by_text("Pull request opened").wait_for(timeout=30_000)
                except Exception as exc:
                    row = _run_row(pg_dsn, run_id)
                    raise AssertionError(f"run did not publish: {row}") from exc
                link = results.get_by_role("link", name="Open pull request #7 ↗")
                assert link.get_attribute("href") == PR_URL
                assert link.get_attribute("rel") == "noopener noreferrer"
                text = results.inner_text()
                assert "Added src/health.py with a Lakebase health flag" in text
                assert "not an audit record" in text
                assert "databricks apps delete codaf" in text
                assert "Judge flags (2)" in text.replace("JUDGE FLAGS", "Judge flags")
                assert "1 blocked · 1 flagged, not blocked" in text
                flagged = results.locator(".codaf-rr-judge.is-flagged")
                blocked = results.locator(".codaf-rr-judge.is-blocked")
                assert flagged.count() == 1 and blocked.count() == 1
                assert "Flagged, not blocked" in flagged.inner_text()
                assert "Bash · score 0.80" in flagged.inner_text()
                assert "Blocked" in blocked.inner_text()
                assert "WebFetch · score 0.99" in blocked.inner_text()
                # #181: the evidence pack, built in the app from the published commit.
                pack = page.get_by_test_id(f"run-evidence-{run_id}")
                pack.wait_for(timeout=15_000)
                assert "Connected ISV evidence pack (PIRR)" in pack.inner_text()
                pwaf = pack.get_by_test_id("evidence-pwaf")
                assert pwaf.inner_text() == "validate_pwaf: WARN"
                names = [a.inner_text() for a in pack.locator("li a").all()]
                assert names == [
                    "04 — Acme — Integration Overview — TPS-2181.md",
                    "04a — Acme — PWAF Validation — TPS-2181.json",
                    "04b — Acme — Build Report — TPS-2181.md",
                    "04c — Acme — User-Agent Proof — TPS-2181.md",
                ]
                zip_url = pack.get_by_role("link", name="Download pack (.zip)").get_attribute(
                    "href"
                )
                download = ctx.request.get(base.rstrip("/") + str(zip_url))
                assert download.ok and download.headers["content-type"] == "application/zip"
                assert download.headers["content-disposition"].startswith("attachment")
                report = ctx.request.get(
                    base.rstrip("/") + str(pack.locator("li a").nth(2).get_attribute("href"))
                )
                assert report.body() == CONNECTOR["build_report.md"].encode()
                stored = f"/Workspace/Users/owner-145/.partyfact/runs/{run_id}/evidence"
                assert sorted(folder.written) == sorted(f"{stored}/{n}" for n in names)
                assert launches == [origin.base]  # the 'HEAD' base was pinned before launch
                assert ("POST", f"/repos/{REPO}/pulls") in gh.calls
                assert all(c.list_all() == [] for c in clients)  # Sandbox deleted
                ctx.close()

                # Signed in, the live run is just running (the same card as step 1).
                states = {"pr-opened": run_id, **{k: v[0] for k, v in SEEDED.items()}}
                states["running"] = states.pop("sign-in-required")
                for view in views(VIEWS):
                    for theme in THEMES:
                        ctx, page = _open(view, theme)
                        _runs_view(page)
                        page.get_by_test_id("run-results-run_seed_wait").get_by_text(
                            "Running in a guarded Sandbox"
                        ).wait_for()
                        for name, rid in states.items():
                            _shoot_card(page, rid, name, view, theme)
                        # Full-page captures of a scrolled page draw sticky chrome mid-document
                        page.evaluate("() => window.scrollTo(0, 0)")
                        page.wait_for_timeout(300)
                        page.screenshot(
                            path=str(shots / f"145-runs-view-{view}-{theme}.png"), full_page=True
                        )
                        ctx.close()

                # 6. Signed out mid-run: the live run asks for sign-in again.
                _on_server(sign_in_for(rt.broker).sign_out())
                for view in views(VIEWS):
                    for theme in THEMES:
                        ctx, page = _open(view, theme)
                        _runs_view(page)
                        page.get_by_test_id("run-results-run_seed_wait").get_by_text(
                            "Sign in with secure code to continue"
                        ).wait_for()
                        _shoot_card(page, "run_seed_wait", "sign-in-required", view, theme)
                        ctx.close()
                browser.close()
        finally:
            srv = holder.get("srv")
            if srv is not None:
                loop.call_soon_threadsafe(srv.request_shutdown)
            thread.join(timeout=20.0)

    assert page_errors == []
    assert console_errors == [], console_errors

    async def _db() -> tuple[Any, ...]:
        async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as c:
            row = await (
                await c.execute(
                    "SELECT state, pr_url, base_sha FROM codaf.runs WHERE factory_id='f-connector'"
                )
            ).fetchone()
            assert row is not None
            return tuple(row)

    state, pr_url, base_sha = asyncio.run(_db())
    assert (state, pr_url, base_sha) == ("in_review", PR_URL, origin.base)
