"""End-to-end real-browser Playwright CUJ test against live DualListenerServer + Postgres 16.2."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
import threading
from pathlib import Path

import httpx
import httpx2
import psycopg
import pytest

from codaf.a2ui.engine import A2UIEngine
from codaf.cli import run_cli
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.github.vault import GitHubIdentity, GitHubTokenVault
from codaf.llm.orchestrator import DEFAULT_ORCHESTRATOR_MODEL, AnthropicOrchestrator
from codaf.memory.preferences import PreferenceStore
from codaf.protocols import FakeCredentialBroker
from codaf.server import DualListenerServer

pytestmark = pytest.mark.chrome

CHROME_PATH = shutil.which("google-chrome") or "/usr/bin/google-chrome"
FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
# #182: CODAF_MAIN_AGENT=agentbricks runs the chat leg through the embedded Agent Bricks main agent
# (a fake Unity Gateway model) instead of the Anthropic orchestrator; the UI must not change.
MAIN_AGENT = (os.environ.get("CODAF_MAIN_AGENT") or "orchestrator").strip().lower()
REPLY_VIA = (
    "via Agent Bricks DurableAgentServer" if MAIN_AGENT == "agentbricks"
    else "via Anthropic Tool Runner"
)


_MOTION_SETTLED_JS = """() => {
    const choreographed = document.querySelectorAll(
        '.codaf-workbench > *, .codaf-workbench > .codaf-section > *, '
        + '.codaf-palette-backdrop, .codaf-palette, .codaf-palette-item, .codaf-stepup-card'
    );
    for (const el of choreographed) {
        if ((el.style.opacity !== '' && el.style.opacity !== '1') || el.style.transform !== '') {
            return false;
        }
    }
    const active = document.querySelector('.codaf-nav-btn.is-active');
    const pill = document.querySelector('.codaf-nav[data-indicator="ready"] .codaf-nav-indicator');
    if (!active || !pill) return true;
    const a = active.getBoundingClientRect();
    const p = pill.getBoundingClientRect();
    return Math.abs(a.left - p.left) < 0.5 && Math.abs(a.top - p.top) < 0.5;
}"""


def _capture(page: object, path: Path) -> None:
    """Take a full-page screenshot of a settled UI, from the top of the document.

    - Every GSAP tween clears its inline `opacity`/`transform` on completion, so "no
      choreographed element still carries either, and the nav pill sits on the active item"
      is an exact, sleep-free signal that view/overlay/nav motion has landed.
    - Playwright's click retries can leave the document scrolled; full-page captures of a
      scrolled page draw the sticky rail and top bar mid-document, so reset to the top first.
    """
    page.wait_for_function(_MOTION_SETTLED_JS)  # type: ignore[attr-defined]
    page.evaluate("() => window.scrollTo(0, 0)")  # type: ignore[attr-defined]
    page.screenshot(path=str(path), full_page=True)  # type: ignore[attr-defined]


# Every descendant of a card-like box must stay inside it horizontally (the PR #93 History rail
# shipped with titles spilling out of BOTH sides of their card), and the page must never scroll
# sideways. Returns human-readable violations; [] means the layout is contained.
_LAYOUT_VIOLATIONS_JS = """() => {
    const out = [];
    const boxes = document.querySelectorAll(
        '.codaf-history-item, .codaf-history-rail, .codaf-nav-btn, .codaf-item, .codaf-card, '
        + '.codaf-section, .codaf-untrusted, .codaf-check-step, .codaf-metric, .codaf-topbar, '
        + '.pf-page, .pf-bar');
    for (const box of boxes) {
        const b = box.getBoundingClientRect();
        if (b.width === 0) continue;
        for (const el of box.querySelectorAll('*')) {
            const r = el.getBoundingClientRect();
            // Scrolling and clipping boxes own their overflow (.pf-wedge: Home's half-detector)
            if (r.width === 0
                || el.closest('.codaf-table-wrap, pre, .codaf-xterm-host, .pf-wedge')) continue;
            if (r.left < b.left - 1 || r.right > b.right + 1) {
                out.push(`${el.className || el.tagName} spills out of ${box.className}: `
                    + `${(el.textContent || '').trim().slice(0, 50)}`);
            }
        }
    }
    const doc = document.documentElement;
    if (doc.scrollWidth > doc.clientWidth) {
        out.push(`page scrolls sideways: ${doc.scrollWidth} > ${doc.clientWidth}`);
    }
    return out;
}"""


def _assert_contained(page: object, where: str) -> None:
    violations = page.evaluate(_LAYOUT_VIOLATIONS_JS)  # type: ignore[attr-defined]
    assert violations == [], f"Layout overflow in {where}: {violations[:5]}"


def _github_issues_mock(request: httpx.Request) -> httpx.Response:
    """In-process GitHub REST stand-in for the browser "Sync GitHub Issues" CUJ."""
    if request.url.path == "/repos/datasciencemonkey/codaf/issues":
        return httpx.Response(
            200,
            json=[
                {"number": 11, "title": "Show Lakebase CU ceiling", "body": "## Goal\nShow it\n"},
                {"number": 12, "title": "Add autoscale alert", "body": "## Goal\nAlert\n"},
            ],
        )
    return httpx.Response(404, json={"message": "Not Found"})


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_full_codaf_cuj_in_real_chrome_with_csp_and_postgres(
    pg_dsn: str,
    tmp_path: Path,
) -> None:
    """Drives the complete CoDAF Control Plane CUJ in headless Google Chrome."""
    from playwright.sync_api import sync_playwright

    from codaf.db.migrations import run_migrations

    port = _free_port()
    sock_path = tmp_path / "sock" / "path-a.sock"
    run_folder = tmp_path / "runs" / "run-ask-cuj"
    run_folder.mkdir(parents=True)
    adversarial_q = "<script>window.__xss=1</script> [phish](https://evil.example/steal)"
    (run_folder / "input_request.json").write_text(
        json.dumps({"question": adversarial_q, "session_id": "sess-cuj-1"}),
        encoding="utf-8",
    )
    (run_folder / "events.jsonl").write_text(
        json.dumps({"type": "assistant", "text": "Analyzing Lakebase schema..."}) + "\n",
        encoding="utf-8",
    )

    screenshot_dir = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "screenshots")))
    screenshot_dir.mkdir(parents=True, exist_ok=True)

    # Seed real Postgres 16.2 and run real DualListenerServer on a background asyncio thread
    started = threading.Event()
    server_holder: dict[str, object] = {}

    async def _run_server() -> None:
        async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
            await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            await run_migrations(conn)

            # Seed Factory
            await FactoryRepo(conn).upsert_factory(
                factory_id="codaf-demo",
                team_id="default",
                launched_by="owner-42",
                owner="owner-42",
                name="CoDAF Demo Factory",
                config=FactoryConfig(
                    intent="Ship verified Databricks App PRs autonomously",
                    repo="datasciencemonkey/codaf",
                    default_branch="main",
                    skills=["superpowers", "databricks-apps-python"],
                    execution_target="in_app",
                ),
            )
            # Seed Unapproved Ticket
            await conn.execute(
                """
                INSERT INTO codaf.tickets
                  (factory_id, issue_number, team_id, launched_by, title, body_hash,
                   depends_on, paths, est_usd)
                VALUES ('codaf-demo', 1, 'default', 'owner-42',
                        'Add Lakebase health metric', 'hash-1', '{}', ARRAY['backend/'], 4.50)
                """
            )
            # Seed awaiting_input run with adversarial question
            await RunEventRepo(conn).create_run(
                run_id="run-ask-cuj",
                team_id="default",
                launched_by="owner-42",
                factory_id="codaf-demo",
                issue_number=2,
                target="in_app",
                base_sha="abc123",
            )
            await conn.execute(
                "UPDATE codaf.runs SET state = 'awaiting_input', run_folder = %s, "
                "report_json = %s::jsonb WHERE run_id = 'run-ask-cuj'",
                (
                    str(run_folder),
                    json.dumps(
                        {
                            "bundle_sha256": "9f2c4e1ab37d0c55e8a1f0b2c3d4e5f6" * 4,
                            "notes": "high-entropy-token-at:tests/fixtures/lakebase_fixture.txt"
                            "#L3/instance-7b.database.cloud.databricks.com/databricks_postgres",
                        }
                    ),
                ),
            )
            # Seed quarantined preference
            await PreferenceStore(conn).suggest_quarantined(
                principal="owner_browser",
                team_id="default",
                owner="owner-42",
                factory_id="codaf-demo",
                pref_key="test_harness",
                value_text="Always verify against real pgserver Postgres 16.2",
                raw_signal="no sqlite shims please",
                source_type="human_prefer",
            )

            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_OWNER_USER": "owner-42",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{port}",
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(sock_path),
                    "CODAF_ENABLE_OFFLINE_OAUTH": "true",
                    "CODAF_OAUTH_CLIENT_ID": "codaf-cuj-oauth",
                }
            )
            vault = GitHubTokenVault(client_id="Iv1.cuj")
            vault.set_token_for_testing(
                "gho_cuj_memory_only",
                identity=GitHubIdentity(
                    login="datasciencemonkey",
                    name="Sathish",
                    email="dev@example.com",
                ),
            )
            broker = FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=22000)
            srv = DualListenerServer(
                settings=settings,
                webauthn_store=PostgresWebAuthnStore(conn),
                broker=broker,
            )

            # Wire real Anthropic SDK Tool Runner Orchestrator into POST /api/a2ui/turn (or,
            # with CODAF_MAIN_AGENT=agentbricks, the embedded Agent Bricks main agent, #182)
            orch_turns: list[dict] = []

            def _anthropic_mock(request: httpx2.Request) -> httpx2.Response:
                body = json.loads(request.content.decode("utf-8"))
                orch_turns.append(body)
                if len(orch_turns) == 1:
                    return httpx2.Response(
                        200,
                        json={
                            "id": "msg_cuj_1",
                            "type": "message",
                            "role": "assistant",
                            "model": DEFAULT_ORCHESTRATOR_MODEL,
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": "toolu_cuj_1",
                                    "name": "list_factories",
                                    "input": {},
                                }
                            ],
                            "stop_reason": "tool_use",
                            "stop_sequence": None,
                            "usage": {"input_tokens": 90, "output_tokens": 25},
                        },
                    )
                # Parse real Postgres tool_result returned by @beta_async_tool list_factories
                msgs_dump = json.dumps(body["messages"])
                assert "datasciencemonkey/codaf" in msgs_dump
                return httpx2.Response(
                    200,
                    json={
                        "id": "msg_cuj_2",
                        "type": "message",
                        "role": "assistant",
                        "model": DEFAULT_ORCHESTRATOR_MODEL,
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    f"## Active Factories ({REPLY_VIA})\n"
                                    "CoDAF Demo Factory (datasciencemonkey/codaf) is active "
                                    "and verified from PostgreSQL 16.2."
                                ),
                            }
                        ],
                        "stop_reason": "end_turn",
                        "stop_sequence": None,
                        "usage": {"input_tokens": 140, "output_tokens": 35},
                    },
                )

            a2ui_engine = A2UIEngine(workspace_host=f"127.0.0.1:{port}")
            srv.main_app.state.db_conn = conn
            srv.path_a_app.state.db_conn = conn
            srv.main_app.state.github_vault = vault
            srv.main_app.state.github_transport = httpx.MockTransport(_github_issues_mock)
            srv.main_app.state.frontend_dist_dir = FRONTEND_DIST
            srv.main_app.state.a2ui_engine = a2ui_engine
            srv.main_app.state.orchestrator = AnthropicOrchestrator(
                conn=conn,
                workspace_host="https://ws.cloud.databricks.com",
                a2ui_engine=a2ui_engine,
                broker=broker,
                transport=httpx2.MockTransport(_anthropic_mock),
            )
            main_agent = None
            if MAIN_AGENT == "agentbricks":
                from tests.agentbricks_support import FakeGateway, text, tool_call

                from codaf.agentbricks.agent import AgentBricksMainAgent
                from codaf.agentbricks.store import AGENTBRICKS_SCHEMA, build_engine

                await conn.execute(f"DROP SCHEMA IF EXISTS {AGENTBRICKS_SCHEMA} CASCADE")
                gateway = FakeGateway(
                    [
                        tool_call("list_factories"),
                        text(
                            f"## Active Factories ({REPLY_VIA})\n"
                            "CoDAF Demo Factory (datasciencemonkey/codaf) is active "
                            "and verified from PostgreSQL 16.2."
                        ),
                    ]
                )
                main_agent = AgentBricksMainAgent(
                    conn=conn,
                    orchestrator=srv.main_app.state.orchestrator,
                    a2ui_engine=a2ui_engine,
                    workspace_host="https://ws.cloud.databricks.com",
                    engine=build_engine(pg_dsn),
                    transport=gateway.transport,
                )
                srv.main_app.state.main_agent = main_agent
                server_holder["gateway"] = gateway
            server_holder["orch_turns"] = gateway.requests if main_agent else orch_turns
            server_holder["server"] = srv
            server_holder["loop"] = asyncio.get_running_loop()

            serve_task = asyncio.create_task(srv.serve())
            await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
            started.set()
            try:
                await serve_task
            finally:
                if main_agent is not None:
                    await main_agent.aclose()

    thread = threading.Thread(target=lambda: asyncio.run(_run_server()), daemon=True)
    thread.start()
    assert started.wait(timeout=10.0), "DualListenerServer failed to become ready"

    console_errors: list[str] = []
    page_errors: list[str] = []
    csp_violations: list[dict[str, str]] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH,
                headless=True,
                # SwiftShader keeps WebGL2 available in headless Chrome builds that no longer fall
                # back to software GL on their own, so the live event strip's real scene is tested.
                args=["--no-sandbox", "--enable-unsafe-swiftshader"],
            )
            context = browser.new_context(viewport={"width": 1280, "height": 840})
            page = context.new_page()

            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            # 1. The bare URL opens PartyFact Home outside the workstation (#147); the Control
            # Plane SPA served by FastAPI is one hash away and opens exactly as before
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector('.pf-page[data-page="home"]')
            assert page.locator(".codaf-rail").count() == 0
            _assert_contained(page, "Home")
            page.goto(f"http://127.0.0.1:{port}/#attention", wait_until="networkidle")
            page.wait_for_selector('[data-testid="attention-awaiting_input"]')
            assert "Auth: RUNNING" in page.locator('[data-testid="status-bar"]').inner_text()
            assert (
                "GitHub: datasciencemonkey"
                in page.locator('[data-testid="status-bar"]').inner_text()
            )
            assert "Worker: ACTIVE" in page.locator('[data-testid="status-bar"]').inner_text()

            # Live event strip (#169): the seeded run is one dashed line, drawn by the lazy
            # Three.js chunk in real WebGL2 under strict CSP, and said in words beside it
            page.wait_for_function(
                "() => document.querySelector('[data-testid=\"live-event\"] .pf-det-box')"
                "?.dataset.renderer === 'webgl'"
            )
            live = page.locator('[data-testid="live-event"]')
            assert live.locator("canvas.pf-det-gl").count() == 1
            assert "1 waiting for your answer (dashed)" in (
                live.get_by_role("img").get_attribute("aria-label") or ""
            )
            assert "run-ask-cuj" in live.get_by_role("list").inner_text()
            assert "Waiting for your answer" in live.get_by_role("list").inner_text()

            # Verify zero XSS & zero links inside Untrusted Agent Question banner
            assert page.evaluate("() => window.__xss === undefined") is True
            assert page.locator('[data-testid="untrusted-agent-banner"]').is_visible()
            q_text = page.locator('[data-testid="agent-question-text"]').inner_text()
            assert "<script>window.__xss=1</script>" in q_text
            assert page.locator('[data-testid="attention-awaiting_input"] a').count() == 0

            # Screenshot 1: Attention Queue
            _assert_contained(page, "Attention Queue")
            _capture(page, screenshot_dir / "01-attention-queue.png")

            # 2. Approve & Launch a ticket, then answer the agent (real FastAPI + CSRF + PG 16.2).
            # The card links the GitHub issue being signed, built from the trusted factory repo.
            issue_link = page.get_by_role("link", name="View issue #1 on GitHub ↗")
            assert (
                issue_link.get_attribute("href")
                == "https://github.com/datasciencemonkey/codaf/issues/1"
            )
            assert issue_link.get_attribute("rel") == "noopener noreferrer"
            page.get_by_role("button", name="Approve & Launch").click()
            page.wait_for_function(
                "() => (document.querySelector('[data-testid=\"action-banner\"]')"
                "?.textContent || '').includes('queued for the 6-check Gate')"
            )
            launch_banner = page.locator('[data-testid="action-banner"]').inner_text()
            launched = re.search(r"Approved #1 — run (run_[0-9a-f]{12}) queued", launch_banner)
            assert launched, launch_banner
            launched_run_id = launched.group(1)

            page.get_by_label("Answer for run-ask-cuj").fill("Use Option A with pgserver")
            page.get_by_role("button", name="Send Answer").click()
            page.wait_for_function(
                "() => (document.querySelector('[data-testid=\"action-banner\"]')"
                "?.textContent || '').includes('run-ask-cuj')"
            )

            # 3. Chat CUJ -> live POST /api/a2ui/turn -> Anthropic SDK Tool Runner (or the
            # Agent Bricks main agent with CODAF_MAIN_AGENT=agentbricks)
            long_prompt = (
                "Summarize active Databricks factories and every Lakebase autoscaling signal "
                "you can find for the Marketplace listing review"
            )
            page.get_by_role("button", name="Chat", exact=True).click()
            page.get_by_role("button", name="Ask Genie (Non-Code)").click()
            # #114: the empty Chat offers one-tap Ask Genie starters that stay inside the card
            page.wait_for_selector('[data-testid="chat-starters"][data-mode="ask_genie"]')
            _assert_contained(page, "Chat starters")
            page.get_by_label("Unified PartyFact Prompt").fill(long_prompt)
            page.get_by_role("button", name="Submit").click()
            page.wait_for_selector('[data-testid="a2ui-surface"]')
            # The surface first renders an interim "Inspecting factories…" state while the
            # turn streams; wait for the finished card before reading it (CI race, PR #178).
            page.wait_for_function(
                "() => (document.querySelector('[data-testid=\"a2ui-surface\"]')"
                f"?.textContent || '').includes('{REPLY_VIA}')",
                timeout=15000,
            )
            a2ui_text = page.locator('[data-testid="a2ui-surface"]').inner_text()
            assert REPLY_VIA in a2ui_text
            assert "CoDAF Demo Factory (datasciencemonkey/codaf)" in a2ui_text
            assert len(server_holder["orch_turns"]) == 2  # type: ignore[arg-type]
            if MAIN_AGENT == "agentbricks":
                # The real list_factories tool result (PostgreSQL) reached the second model call
                gateway = server_holder["gateway"]
                assert "datasciencemonkey/codaf" in gateway.messages_dump(1)  # type: ignore[attr-defined]

            # Lakebase History rail: a long title is ellipsized INSIDE its card (regression for
            # the global `button { align-items: center }` rule blowing titles out both sides)
            page.wait_for_selector(".codaf-history-item.is-active")
            history_item = page.locator(".codaf-history-item.is-active")
            full_title = history_item.get_attribute("title") or ""
            assert len(full_title) > 60 and long_prompt.startswith(full_title), full_title
            fit = page.evaluate(
                """() => {
                    const item = document.querySelector('.codaf-history-item.is-active');
                    const title = item.querySelector('.codaf-history-title');
                    const a = item.getBoundingClientRect();
                    const t = title.getBoundingClientRect();
                    return {inside: t.left >= a.left && t.right <= a.right,
                            truncated: title.scrollWidth > title.clientWidth,
                            align: getComputedStyle(item).alignItems};
                }"""
            )
            assert fit == {"inside": True, "truncated": True, "align": "stretch"}, fit
            _assert_contained(page, "Chat")
            _capture(page, screenshot_dir / "02-chat-history.png")

            # 4. Factories & Live Runs CUJ: create new factory + stream real SSE run transcript!
            page.get_by_role("button", name="Factories & Runs").click()
            page.wait_for_selector('[data-testid="factory-codaf-demo"]')
            assert (
                "datasciencemonkey/codaf"
                in page.locator('[data-testid="factory-codaf-demo"]').inner_text()
            )
            # #108: runs come first, above the fold, and once a factory exists the register
            # form waits behind its header disclosure
            page.wait_for_selector(".codaf-run-card")
            first_run_top = page.evaluate(
                "() => document.querySelector('.codaf-run-card').getBoundingClientRect().top"
            )
            assert first_run_top < page.evaluate("() => window.innerHeight"), first_run_top
            assert page.locator('[data-testid="create-factory-form"]').count() == 0
            register = page.get_by_role("button", name="+ Register a factory")
            assert register.get_attribute("aria-expanded") == "false"
            register.click()
            assert register.get_attribute("aria-expanded") == "true"
            page.get_by_label("Factory ID").fill("analytics-factory")
            page.get_by_label("Factory Name").fill("Analytics Factory")
            page.get_by_label("Factory Repo").fill("datasciencemonkey/analytics")
            page.get_by_label("Factory Intent").fill("Automate DBSQL metric views")
            page.get_by_role("button", name="Create Factory").click()
            page.wait_for_selector('[data-testid="factory-analytics-factory"]')
            # The new factory card replaces the form
            page.wait_for_selector('[data-testid="create-factory-form"]', state="detached")

            # Approve & Launch put a queued run on the board for the 6-check Gate
            launched_card = page.locator(f'[data-testid="run-{launched_run_id}"]')
            launched_card.wait_for()
            assert "queued" in launched_card.inner_text()

            # Sync GitHub Issues pulls open issues (mock GitHub API) into the Attention Queue
            page.locator('[data-testid="factory-codaf-demo"]').get_by_role(
                "button", name="Sync GitHub Issues"
            ).click()
            page.wait_for_function(
                "() => (document.querySelector('[data-testid=\"action-banner\"]')"
                "?.textContent || '').includes('Synced 2 open issues')"
            )
            assert (
                page.locator('[data-testid="action-banner"]').inner_text()
                == "Synced 2 open issues from datasciencemonkey/codaf — 2 need approval"
            )

            # #101: the transcript opens INSIDE its run card as readable `type · text` rows
            ask_card = page.locator('[data-testid="run-run-ask-cuj"]')
            ask_card.get_by_role("button", name="View transcript").click()
            transcript = ask_card.locator('[data-testid="run-sse-transcript"]')
            transcript.wait_for()
            page.wait_for_function(
                "() => (document.querySelector("
                "'[data-testid=\"run-sse-transcript\"] [role=status]')"
                "?.textContent || '').startsWith('Ended (')"
            )
            assert "assistant · Analyzing Lakebase schema..." in transcript.inner_text()
            assert ask_card.get_by_role("button", name="Hide transcript").is_visible()
            # The untrusted run report stays collapsed; opened, its long unbroken tokens wrap
            report = page.locator('[data-testid="run-report-run-ask-cuj"]')
            assert not report.is_visible()
            ask_card.get_by_text("Raw untrusted report").click()
            report.wait_for()
            _assert_contained(page, "Factories & Runs")
            _capture(page, screenshot_dir / "05-factories-live-sse.png")

            # #108: the Command Palette does daily-driver work. "Sync" lists one GitHub sync per
            # factory; "genie" + Enter starts a fresh Ask Genie thread with the caret in the
            # composer; "Open thread" + Enter reopens the newest History thread.
            palette_filter = page.get_by_label("Filter commands")
            page.keyboard.press("Control+k")
            palette_filter.fill("Sync")
            assert sorted(
                page.locator(".codaf-palette-item .codaf-palette-text").all_inner_texts()
            ) == [
                "Sync GitHub Issues: Analytics Factory",
                "Sync GitHub Issues: CoDAF Demo Factory",
            ]
            _assert_contained(page, "Command Palette: Sync")
            palette_filter.fill("genie")
            page.keyboard.press("Enter")
            page.wait_for_selector('[data-testid="command-palette"]', state="detached")
            ask_genie = page.get_by_role("button", name="Ask Genie (Non-Code)")
            assert ask_genie.get_attribute("aria-pressed") == "true"
            assert page.locator(".codaf-history-item.is-active").count() == 0
            page.wait_for_function(
                "() => document.activeElement?.getAttribute('aria-label')"
                " === 'Unified PartyFact Prompt'"
            )
            page.keyboard.press("Control+k")
            palette_filter.fill("Open thread")
            page.keyboard.press("Enter")
            page.wait_for_selector(".codaf-history-item.is-active")
            assert long_prompt.startswith(
                page.locator(".codaf-history-item.is-active").get_attribute("title") or "-"
            )
            page.wait_for_selector('[data-testid="a2ui-surface"]')

            # 5. Preferences CUJ: quarantined verbatim + raw_signal -> Activate -> Promote Global
            page.get_by_role("button", name="Settings", exact=True).click()
            page.get_by_role("tab", name="Learned Preferences").click()
            page.wait_for_selector('[data-testid="pref-quarantined"]')
            assert (
                page.locator('[data-testid="pref-raw-signal"]').inner_text()
                == "no sqlite shims please"
            )
            _assert_contained(page, "Settings: Learned Preferences")
            _capture(page, screenshot_dir / "03-preferences-quarantine.png")

            page.get_by_role("button", name="Confirm & Activate").click()
            page.wait_for_selector('[data-testid="pref-active"]')
            page.get_by_role("button", name="Promote to Global").click()
            # Cards carry plain-English badges, never raw `[global active human_prefer]` (#114)
            page.wait_for_function(
                "() => (document.querySelector("
                "'[data-testid=\"pref-active\"] [data-testid=\"pref-scope\"]')"
                "?.textContent || '') === 'Global'"
            )
            assert (
                page.locator('[data-testid="pref-active"] [data-testid="pref-source"]').inner_text()
                == "From your chat"
            )
            assert "human_prefer" not in page.locator('[aria-label="Preferences"]').inner_text()

            # 6. Browser Terminal CUJ: spawn real PTY AND run real command over live WebSocket!
            page.get_by_role("button", name="Browser Terminal").click()
            page.get_by_role("button", name="New Terminal Tab").click()
            page.wait_for_selector('[data-testid="terminal-output"]')
            page.get_by_label("Terminal Command").fill("echo CODAF_PTY_LIVE_OK")
            page.get_by_role("button", name="Run Command").click()
            page.wait_for_function(
                "() => (document.querySelector('[data-testid=\"terminal-output\"]')"
                "?.textContent || '').includes('CODAF_PTY_LIVE_OK')"
            )
            _capture(page, screenshot_dir / "04-browser-terminal.png")

            # 7. Worker Pause/Resume CUJ
            page.get_by_role("button", name="Pause Worker").click()
            page.wait_for_function(
                "() => (document.querySelector('[data-testid=\"status-bar\"]')"
                "?.textContent || '').includes('Worker: PAUSED')"
            )
            page.get_by_role("button", name="Resume Worker").click()
            page.wait_for_function(
                "() => (document.querySelector('[data-testid=\"status-bar\"]')"
                "?.textContent || '').includes('Worker: ACTIVE')"
            )

            # 7b. Setup & Auth onboarding CUJ + Dark Mode + Cmd/Ctrl+K Command Palette
            page.get_by_role("button", name="Settings", exact=True).click()
            page.get_by_role("tab", name="Connections & Auth").click()
            page.wait_for_selector('[data-testid="setup-checklist"]')
            page.wait_for_selector('[data-testid="setup-databricks-card"]')
            page.wait_for_selector('[data-testid="setup-tools-card"]')
            page.get_by_role("button", name="Start Device-Code Login").click()
            page.wait_for_function(
                "() => (document.querySelector('[data-testid=\"action-banner\"]')"
                "?.textContent || '').includes('Device-Code')"
            )
            _assert_contained(page, "Settings: Connections & Auth")
            _capture(page, screenshot_dir / "06-setup-and-auth.png")

            # Dark theme toggle + Command Palette visual check
            page.locator('[data-testid="theme-toggle"]').click()
            assert page.evaluate("() => document.documentElement.dataset.theme") == "dark"
            page.keyboard.press("Control+k")
            page.wait_for_selector('[data-testid="command-palette"]')
            _capture(page, screenshot_dir / "07-dark-command-palette.png")
            page.keyboard.press("Escape")
            page.wait_for_selector('[data-testid="command-palette"]', state="detached")

            # Collapsed icon rail in dark mode: Chat + History still contained
            page.locator('[data-testid="sidebar-toggle"]').click()
            page.wait_for_selector(".codaf-shell.is-rail-collapsed")
            page.get_by_role("button", name="Chat", exact=True).click()
            page.wait_for_selector(".codaf-history-item.is-active")
            # The rail's grid column eases to 60px; capture once the transition has landed
            page.wait_for_function(
                "() => document.querySelector('.codaf-rail').getBoundingClientRect().width === 60"
            )
            _assert_contained(page, "Chat (dark, collapsed rail)")
            _capture(page, screenshot_dir / "08-dark-collapsed-chat.png")
            page.locator('[data-testid="sidebar-toggle"]').click()
            page.wait_for_selector(".codaf-shell:not(.is-rail-collapsed)")
            page.get_by_role("button", name="Settings", exact=True).click()
            page.locator('[data-testid="theme-toggle"]').click()

            # Zero horizontal overflow at desktop and laptop widths, with the WebGL strip live
            for viewport_width in (1440, 1024):
                page.set_viewport_size({"width": viewport_width, "height": 840})
                live.locator('.pf-det-box[data-renderer="webgl"]').wait_for()
                assert page.evaluate(
                    "() => document.documentElement.scrollWidth"
                    " <= document.documentElement.clientWidth"
                ), f"Horizontal overflow at {viewport_width}px"
            page.set_viewport_size({"width": 1280, "height": 840})

            # Confirm ZERO console errors & ZERO page errors across entire CUJ!
            assert page_errors == [], f"Unexpected browser page errors: {page_errors}"
            assert console_errors == [], f"Unexpected browser console errors: {console_errors}"

            # 8. Real Browser CSP Proof: remote tracking pixel MUST be blocked by Chrome CSP
            violation = page.evaluate(
                """() => new Promise((resolve) => {
                    window.addEventListener('securitypolicyviolation', (e) => {
                        resolve({
                            violatedDirective: e.violatedDirective,
                            blockedURI: e.blockedURI,
                        });
                    }, { once: true });
                    const img = document.createElement('img');
                    img.src = 'https://evil.example/tracking-pixel.gif';
                    document.body.appendChild(img);
                    setTimeout(() => resolve(null), 1500);
                })"""
            )
            assert violation is not None, "Chrome CSP did not block remote tracking pixel!"
            csp_violations.append(violation)
            assert "img-src" in violation["violatedDirective"]
            assert "evil.example" in violation["blockedURI"]

            browser.close()

        # 9. Verify Path A Unix-socket CLI returns live Postgres factories created from Chrome!
        path_a_res = asyncio.run(run_cli(["--socket", str(sock_path), "factories", "list"]))
        assert path_a_res["principal"] == "loopback_cli"
        fac_ids = {f["factory_id"] for f in path_a_res["factories"]}
        assert {"codaf-demo", "analytics-factory"}.issubset(fac_ids)

        # 10. Verify DB persistence in real PostgreSQL 16.2!
        async def _check_db() -> tuple[str | None, str | None, int]:
            async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as c:
                r1 = await (
                    await c.execute(
                        "SELECT approved_by FROM codaf.tickets "
                        "WHERE factory_id = 'codaf-demo' AND issue_number = 1"
                    )
                ).fetchone()
                r2 = await (
                    await c.execute(
                        "SELECT scope FROM codaf.preferences WHERE pref_key = 'test_harness'"
                    )
                ).fetchone()
                r3 = await (
                    await c.execute(
                        "SELECT COUNT(*) FROM codaf.messages WHERE run_id = 'run-ask-cuj'"
                    )
                ).fetchone()
                return (
                    None if r1 is None else r1[0],
                    None if r2 is None else r2[0],
                    0 if r3 is None else int(r3[0]),
                )

        approved_by, pref_scope, msg_count = asyncio.run(_check_db())
        assert approved_by == "owner-42"
        assert pref_scope == "global"
        assert msg_count == 1
    finally:
        srv = server_holder.get("server")
        loop = server_holder.get("loop")
        if srv is not None and loop is not None:
            loop.call_soon_threadsafe(srv.request_shutdown)  # type: ignore[union-attr]
        thread.join(timeout=5.0)
