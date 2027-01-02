"""Real-Chrome CUJs for the Floor, the app's one screen since S9 (#249). FAKE data only.

Every test serves the built SPA from the live ``DualListenerServer`` (real CSP, real ``pgserver``
Postgres) and drives headless Chrome. This is the one CUJ file for the UI: S9 folded the old
workstation, Home/Launch, secure-code and v1-loop CUJs into it (Floorplan spec §7.5).

- The shell (#201, S9 #249): ``#floor`` opens the Floor on the live API: the top bar (mark,
  Connections control, Cmd-K, theme, Agent), a Next line the backend answered, no layout spill
  and no sideways scroll, at 1440x900 and 390x844, light and dark. Every legacy hash lands on
  its §2.1 destination in place: ``#workspace`` docks the agent panel, ``#settings`` opens
  Connections, ``#skills`` and ``#settings/preferences`` the Agent sheet, the old tabs and the
  hidden terminal the Floor, and what went to the default (the old Home's anchors, Launch,
  unknown) Home, as the bare URL does since #301 (the first session starts there).
- The Connections popover opens from the top bar through the hash and Escape closes it (S0).
- Both device flows run in it on the live backend (S3, #211): GitHub through the real
  ``GitHubTokenVault`` on a mock github.com, Databricks through the loopback secure-code IdP.
  The two codes sit side by side, Copy puts the code on the clipboard, approving on GitHub
  reveals "Connected as …", the confirmation code signs Databricks in, and the hairline joins
  them. On a phone the cards stack and a flow can be cancelled.
- ``#floor?fake=runsInFlight`` stays on the live API in a production build: the in-memory fake
  never ships.
- Needs you (S4, #212): on seeded approvals, approve a run, hold to allow a command, answer a
  question and deny a command; each card collapses to its receipt and the database holds the
  decision, bound to what the card showed. It boots its own server through ``_live_floor``.
  The motion pass (S7, #228) rides the same flow: the approve's card frame collapses into its
  receipt, the run it launched (the reply's run id on the receipt) arrives as a bay, and then
  nothing is left running (no ghost frame, inline style, document animation or
  requestAnimationFrame call); under reduced motion the answer and the deny reach their
  receipts with no animation at all. Desktop notifications (#260) ride it too: opted in from
  the Agent sheet, a new question pings once while the tab is behind another (structured words,
  never the agent's text), and nothing pings once the owner is looking.
- The runs surface (#209, S1) on runs seeded into the live Postgres across two repos: numbered
  bays with station tracks (the queued one says why the Gate holds it and offers Connect
  GitHub until GitHub is connected, #260, #302), the Sandbox said in plain words while its
  URL is null, the repo
  chips filtering the runs, repo lanes, and a focused bay whose activity arrives over the real
  ``/api/runs/<id>/stream`` SSE; Escape closes it.
- The agent panel (S2, #210), on ``_live_floor`` with the main agent's model mocked: a
  message sent from the docked panel streams back a five-column table through the real turn
  route and SSE stream, the panel stretches to Wide over the dimmed, inert Floor without taking
  focus, the next (narrow) reply brings it back to the dock, and on a phone the pill opens into
  a bottom sheet. The view switch (#378) rides it: a developer build opened on the validation
  view goes to the Floor and back while a reply streams, and the reply lands in the same panel;
  then a build without developer mode shows no switch, no error and no failed request. There a
  partner starts a validation (#379), describes it, names the two volumes, confirms what the demo
  shows and the partner type, shortens the checklist, reads and approves the package after another
  tab changed it, and holds to send it: exactly one zip, of what was on screen, is in the outbox.
  All of it is on the real API and Postgres, with the volumes in memory.
- The Agent sheet (S5, #223), signed in on an in-memory Unity Catalog (``FakeUc``): the 57
  built-in skills are in use before any catalog is chosen, and nothing of them is published
  (#264); choose where skills are stored, add a SKILL.md upload, read it as plain text and
  approve it (bound to ``bundle_sha256``), then pause new runs.
- The first session (S6 #224, end to end since S9 #249), on an empty install: connect (both
  sign-ins inline on the tutorial's stage; a wrong confirmation code says the tries left) ->
  ask (the embedded Agent Bricks main agent drafts the run with the real ``dispatch_run``) ->
  approve (Needs you; the real Gate and worker loop launch it in a fake Sandbox) -> watch (the
  Omni session link appears once the attempt's session is real, never a dead one, and the
  focused bay leads with "Watch live in Omni", #260) -> step in
  (pf-guard stopped a call; hold to allow it, the agent's hostile text shown as text) ->
  collect (the resumed attempt's bundle passes the real BundleChecker and publisher; the PR
  lands in Shipped). Each step is shot at 2 viewports x 2 themes. Chrome's CSP blocks a remote
  image, no secret reaches the page, and closing the walkthrough ends it for good. Then the
  composer floats (#265): closed, it rests in the window's bottom-right corner; dragged by its
  frame (never from the field) it stays in the window as that resizes and is remembered; the
  grip's arrow keys move it; a double-click on the frame or Reset position glides it back
  (instantly under reduced motion). On a phone it stays along the bottom, and the end of the
  shipped run's focused sheet stays clear of it. The shipped run's worker chat (#316, #317,
  #319): live it has none (no dead link, Close or bubble); handed the chat block the be- PR
  will send, its row says "Shipped · chat open" with Chat in Omni and the last push, Close and
  Message the worker reach today's routes, whose 409s the row and the bubble say in the
  backend's words (Close stays, the text is kept), and the open bay leads with the update
  summaries beside the bubble. Then the open panel (#291): Dock and Wide at
  the window's right edge at any width, the sizes one named control (the current one pressed)
  plus Collapse to the composer; dragged by its header at Dock and Wide it moves sideways only,
  is remembered, and a double-click on the header or Reset position puts it back; Full stays
  the whole window; on a phone it is the bottom sheet with no sizes and no drag.
- The live Cell (S8, #227) in the focused bay: the three.js chunk loads only on focus, the
  scene takes over from S1's SVG Cell (still the named picture), issues no GL draw call and
  requests no frame at rest, moves only when a real run event arrives over the SSE stream, and
  its WebGL context is lost on purpose once the bay closes. On a phone the Cell stays SVG and
  makes no context.
- Open terminal (#349) on run-work's focused bay, with #348's relay frames and the run view's
  ``terminal`` block handed to the page: hidden live (the flag is off), then view-only under
  the real CSP, deaf to the pane's hostile title, OSC 52 and queries and sending nothing, the
  shared-Sandbox notice, Copy SSH command on the Sandbox id, and 4410 said with a next step.
  Then Take control (#350) on #362's frames: what it means first, the CSRF ticket POST naming
  the socket, the ticket as the socket's first frame, the amber banner, keys as binary frames
  and never a resize, held input, Ctrl-C asked first, the ``!`` warning and the shared-Sandbox
  notice in control, Hand back, and control lost said in plain words.
- Claiming the install (#189): the Apps API failing, someone else, the creator claiming, and
  "not your install" after the claim, on the backend's claim screen; the claimed install opens
  on the Floor.

The hidden Browser Terminal's CUJs import their shared helpers from here (``TERMINAL_HIDDEN``).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import threading
import time
import zipfile
import zlib
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import httpx2
import psycopg
import pytest

from codaf.api import _validation_signals as signals
from codaf.config import load_settings
from codaf.github.vault import GitHubTokenVault
from codaf.protocols import FakeCredentialBroker
from codaf.runtime import bootstrap_runtime
from codaf.server import DualListenerServer
from codaf.validation import handlers, record, startup, volumes
from codaf.validation.checklist import load_checklist
from codaf.worker import messaging
from cuj_matrix import FULL_MATRIX, THEMES, developer_view, views
from secure_code_idp import SecureCodeIdP, serve_http
from test_validation_file_checks_w7 import chunk, mp4, mvhd, png
from test_validation_file_routes_w7 import TOKEN as VOLUME_TOKEN
from test_validation_file_routes_w7 import FilesApi

pytestmark = pytest.mark.chrome

REPO = Path(__file__).resolve().parents[1]
CHROME_PATH = shutil.which("google-chrome") or "/usr/bin/google-chrome"
FRONTEND_DIST = REPO / "frontend" / "dist"
# The Browser Terminal is hidden, not deleted (Floorplan spec §3.4, D2; S9 #249): no route reaches
# it, so its three CUJs stay in the repo and are not run, all for this one reason
TERMINAL_HIDDEN = "terminal hidden; Floorplan spec §3.4"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# Every descendant of a card-like box stays inside it horizontally, and the page never scrolls
# sideways: the install-claim screen's boxes and the hidden terminal's (its CUJs import this).
# [] means contained.
_LAYOUT_VIOLATIONS_JS = """() => {
    const out = [];
    const boxes = '.claim, .claim-bar, .codaf-section, .codaf-ug-bar';
    for (const box of document.querySelectorAll(boxes)) {
        const b = box.getBoundingClientRect();
        if (b.width === 0) continue;
        for (const el of box.querySelectorAll('*')) {
            const r = el.getBoundingClientRect();
            // Scrolling boxes own their overflow
            if (r.width === 0 || el.closest('pre, .codaf-xterm-host')) continue;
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


def _assert_contained(page: Any, where: str) -> None:
    violations = page.evaluate(_LAYOUT_VIOLATIONS_JS)
    assert violations == [], f"Layout overflow in {where}: {violations[:5]}"
VIEWS = {"1440x900": (1440, 900), "390x844": (390, 844)}
GROUND = {"light": "rgb(249, 247, 244)", "dark": "rgb(11, 32, 38)"}

_CSP_PROBE = """
window.__csp = [];
document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective));
"""

# Nothing inside the Floor column or the top bar spills out of it, and the page never scrolls
# sideways. [] means contained. One thing overhangs on purpose (#293): a Needs you card's frame,
# by its own padding (13 px; 16 px to the screen's edge on a phone), so that what is inside it
# stands in the same columns as every row. What is inside a card is held to its frame.
_FLOOR_VIOLATIONS_JS = """() => {
    const out = [];
    for (const box of document.querySelectorAll('.fp-bar, .fp-floor, .fp-home-col')) {
        const column = box.getBoundingClientRect();
        for (const el of box.querySelectorAll('*')) {
            const r = el.getBoundingClientRect();
            if (r.width === 0 && r.height === 0) continue;
            const card = el.matches('.fp-cards-item, .fp-cards .fp-card');
            const frame = card ? null : el.closest('.fp-cards .fp-card');
            const b = frame ? frame.getBoundingClientRect() : column;
            const slack = card ? 17 : 1;
            if (r.left < b.left - slack || r.right > b.right + slack) {
                out.push(`${el.className?.baseVal ?? el.className ?? el.tagName} spills out of `
                    + `${box.className}: ${(el.textContent || '').trim().slice(0, 40)}`);
            }
        }
    }
    const doc = document.documentElement;
    if (doc.scrollWidth > doc.clientWidth) {
        out.push(`page scrolls sideways: ${doc.scrollWidth} > ${doc.clientWidth}`);
    }
    return out;
}"""

# The same on a validation's page (#379)
_COLUMN_VIOLATIONS_JS = _FLOOR_VIOLATIONS_JS.replace(".fp-home-col", ".fp-val-col")

# Two repos (so the repo bar shows), one run at each kind of station, plus one shipped. No
# worker runs in this harness, so the seeded states hold. Bay numbers follow start order:
# run-ship 01, run-work 02, run-pub 03, run-queue 04. Whether the running run waits on the
# secure-code sign-in is the backend's call (its provider); the bay must say what the view says.
_SEED_209 = """
INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config) VALUES
  ('f-conn', 't1', 'owner-201', 'owner-201', 'conn',
   '{"intent": "validate partner/conn", "repo": "partner/conn", "harness": "claude",
     "track": "connected_isv"}'),
  ('f-mcp', 't1', 'owner-201', 'owner-201', 'mcp',
   '{"intent": "validate partner/mcp", "repo": "partner/mcp", "harness": "codex",
     "track": "mcpm"}');
INSERT INTO codaf.tickets (factory_id, issue_number, team_id, launched_by, title, body_hash) VALUES
  ('f-mcp', 3, 't1', 'owner-201', 'OAuth instead of PATs', 'h'),
  ('f-conn', 7, 't1', 'owner-201', 'check the User-Agent', 'h'),
  ('f-conn', 8, 't1', 'owner-201', 'pagination on list endpoints', 'h'),
  ('f-conn', 9, 't1', 'owner-201', 'retry on 429', 'h');
INSERT INTO codaf.runs
  (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, harness, state,
   pr_url, pr_number, started_at, last_event_at) VALUES
  ('run-ship', 't1', 'owner-201', 'f-mcp', 3, 1, 'sandbox', 'codex', 'in_review',
   'https://github.com/partner/mcp/pull/12', 12, NOW() - interval '3 hours',
   NOW() - interval '2 hours'),
  ('run-work', 't1', 'owner-201', 'f-conn', 7, 1, 'sandbox', 'claude', 'running', NULL, NULL,
   NOW() - interval '6 minutes', NOW() - interval '20 seconds'),
  ('run-pub', 't1', 'owner-201', 'f-conn', 9, 1, 'sandbox', 'claude', 'publishing', NULL, NULL,
   NOW() - interval '4 minutes', NOW() - interval '10 seconds'),
  ('run-queue', 't1', 'owner-201', 'f-conn', 8, 1, 'sandbox', 'claude', 'queued', NULL, NULL,
   NOW(), NOW());
INSERT INTO codaf.sandbox_attempts
  (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state,
   launched_at, result_at, deleted_at) VALUES
  ('sb-ship', 'pf-run-ship', 'run-ship', 'a1', 't1', 'owner-201', 'f-mcp', 'launched',
   NOW() - interval '3 hours', NOW() - interval '2 hours', NOW() - interval '2 hours'),
  ('sb-work', 'pf-run-work', 'run-work', 'a1', 't1', 'owner-201', 'f-conn', 'launched',
   NOW() - interval '6 minutes', NULL, NULL),
  ('sb-pub', 'pf-run-pub', 'run-pub', 'a1', 't1', 'owner-201', 'f-conn', 'launched',
   NOW() - interval '4 minutes', NOW() - interval '10 seconds', NULL);
INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data) VALUES
  ('t1', 'owner-201', 'f-conn', 'run-work', 'sandbox', 'tool_call', '{"command": "pytest -q"}'),
  ('t1', 'owner-201', 'f-conn', 'run-work', 'sandbox', 'tool_output',
   '{"text": "12 passed in 3.1s"}');
"""


# Spec §2.1 after S9 (#249): every old hash lands in place (history.replaceState), on the Floor,
# or on Home when it went to the default (#301, as the bare URL does).
# hash -> (the landing's hash, what it opens: an overlay's dialog name, "dock" for the agent panel).
# The old Chat's hash comes last: the docked panel is remembered for the next load.
_LEGACY_LANDINGS: dict[str, tuple[str, str | None]] = {
    "#launch": ("#home", None),
    "#tracks": ("#home", None),  # one of the old Home's section anchors
    "#attention": ("#floor", None),
    "#factories": ("#floor", None),
    "#settings": ("#floor/connections", "Connections"),
    "#skills": ("#floor/agent", "Agent"),
    "#settings/preferences": ("#floor/agent", "Agent"),
    "#terminal": ("#floor", None),
    "#no-such-view": ("#home", None),
    "#workspace": ("#floor", "dock"),
}


def _check_legacy_redirects_249(open_page: Any, origin: str, shots: Path) -> list[str]:
    """Each legacy hash's landing, loaded fresh: on a phone, where the agent panel rests as a
    pill (and, with the screenshot matrix, on a desktop too). Returns the CSP violations seen."""
    csp: list[str] = []
    for name, theme in (("390x844", "dark"), ("1440x900", "light"))[: 2 if FULL_MATRIX else 1]:
        ctx, page = open_page(VIEWS[name], theme, "/#floor")
        for n, (legacy, (landing, opens)) in enumerate(_LEGACY_LANDINGS.items()):
            # A fresh load each time (a new query string), never an in-page hash change
            page.goto(f"{origin}/?load={n}{legacy}")
            page.get_by_test_id("floor-shell").wait_for()
            page.wait_for_function(_HOME_SETTLED_JS if landing == "#home" else _NEXT_SETTLED_JS)
            where = f"{legacy} at {name}"
            assert page.evaluate("location.hash") == landing, where
            if landing == "#home":
                # An install with runs has no walkthrough: Home's one Lava is Open the Floor
                open_floor = page.get_by_test_id("home").get_by_role("link", name="Open the Floor")
                assert open_floor.is_visible(), where
            if opens in (None, "dock"):
                assert page.get_by_role("dialog").count() == 0, where
            else:
                page.get_by_role("dialog", name=opens).wait_for()
                page.wait_for_timeout(300)  # the overlay's entry motion has landed
            size_now = page.evaluate("document.querySelector('.fp-agent')?.dataset.size ?? null")
            if opens == "dock":
                assert size_now == "dock", where
            elif name == "390x844" and opens is None:
                # The phone's resting panel is the pill: only the old Chat's hash docks it
                assert size_now == "pill", where
            slug = legacy.strip("#").replace("/", "-")
            page.screenshot(path=str(shots / f"249-from-{slug}-{name}-{theme}.png"))
            csp.extend(page.evaluate("window.__csp"))
        ctx.close()
    return csp


_STATUS_CHART_JS = """() => {
    const chart = document.querySelector('[data-status-chart]');
    return {
        rows: [...chart.querySelectorAll('.fp-sc-row')].map((r) => [
            r.querySelector('dt').textContent,
            r.querySelector('.fp-sc-n').textContent,
            r.querySelectorAll('.fp-sc-unit').length,
        ]),
        days: [...chart.querySelectorAll('.fp-sc-day')].map(
            (d) => d.querySelectorAll('.fp-sc-fill').length),
        note: chart.querySelector('.fp-sc-note').textContent,
        aboveTheSections: !!(chart.compareDocumentPosition(document.querySelector('.fp-section'))
            & Node.DOCUMENT_POSITION_FOLLOWING),
    };
}"""


def _assert_status_chart_320(page: Any, floor: dict[str, Any], where: str) -> None:
    """The status chart (#320) on the live API: a mark for each run the Floor draws at work, and
    the days the live ``GET /api/floor/stats`` counts on the browser's own clock."""
    stats = page.evaluate(
        "fetch('/api/floor/stats?utc_offset_minutes=' + (0 - new Date().getTimezoneOffset()))"
        ".then((r) => r.json())"
    )
    page.wait_for_function(
        "() => / in 7 days$/.test(document.querySelector('.fp-sc-note')?.textContent ?? '')"
    )
    working = sum(
        1
        for r in floor["runs"]
        if r["pr"] is None and r["can_cancel"] and r["needs_you"] is None
    )
    done = [d["done"] for d in stats["done_per_day"]]
    # Needs you: the section's own count, and every bay held with no card (a sign-in, GitHub)
    needs = page.locator("[data-section=needs] .fp-count")
    held = sum(
        1
        for r in floor["runs"]
        if r["pr"] is None
        and r["can_cancel"]
        and r["needs_you"] is not None
        and not r["needs_you"]["approval_ids"]
    )
    needs_you = (int(needs.inner_text()) if needs.count() else 0) + held
    assert page.evaluate(_STATUS_CHART_JS) == {
        "rows": [
            ["Working", str(working), working],
            ["Needs you", str(needs_you), needs_you],
            ["Shipped today", str(stats["done_today"]), stats["done_today"]],
        ],
        "days": done,
        "note": f"{sum(done)} in 7 days",
        "aboveTheSections": True,
    }, where
    # Pointing at a day reads it out in the note, and the drawing stays where it was
    days = page.locator("[data-status-chart] .fp-sc-days")
    at_rest = days.bounding_box()["x"]
    page.locator("[data-status-chart] .fp-sc-day").nth(6).hover()
    assert page.locator(".fp-sc-note").inner_text() == f"Today · {stats['done_today']}", where
    assert days.bounding_box()["x"] == at_rest, where
    page.mouse.move(0, 0)
    page.wait_for_function(
        "() => / in 7 days$/.test(document.querySelector('.fp-sc-note')?.textContent ?? '')"
    )


def _touch_running(pg_dsn: str, run_id: str) -> None:
    """The worker's touch of a running run (``Worker._touch_running``): its Sandbox spoke just
    now. The Floor reads a running run "quiet" after a minute with no event (``QUIET_MS``), and
    a seeded stamp ages with the whole CUJ, so a step that reads "Working · N events" touches the
    run first rather than count on what ran before it (#360: the screenshot matrix's steps took
    longer than that minute)."""
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute(
            "UPDATE codaf.runs SET last_event_at = NOW() WHERE run_id = %s AND state = 'running'",
            (run_id,),
        )


def _check_runs_surface_209(open_page: Any, origin: str, shots: Path, pg_dsn: str) -> list[str]:
    """The #209 runs surface on the live API; returns the CSP violations it saw. Each pass
    touches run-work in ``pg_dsn`` first, so it reads "Working · 2 events" however long the
    steps before it took (#360)."""
    csp: list[str] = []
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            _touch_running(pg_dsn, "run-work")
            ctx, page = open_page(size, theme, "/#floor")
            page.wait_for_function(_NEXT_SETTLED_JS)
            assert page.locator(".fp-run-bay").count() == 3, name
            assert page.locator(".fp-run:not(.fp-run-bay)").count() == 1, name
            work = page.locator("[data-run-id=run-work]")
            view = page.evaluate("fetch('/api/floor').then((r) => r.json())")
            needs = next(r for r in view["runs"] if r["run_id"] == "run-work")["needs_you"]
            waits = needs is not None and needs["reason"] == "sign_in"
            caption = "Working · sign in to finish" if waits else "Working · 2 events"
            assert caption in work.inner_text(), name
            assert "Publishing" in page.locator("[data-run-id=run-pub]").inner_text()
            # GitHub was connected above: the hold is computed per read, so it is gone
            assert "Queued · 1st in line" in page.locator("[data-run-id=run-queue]").inner_text()
            # No Sandbox URL from the backend yet: plain words, never a dead link
            assert "Sandbox running" in work.inner_text()
            assert work.locator(".fp-run-links a").count() == 0
            assert page.evaluate(_FLOOR_VIOLATIONS_JS) == [], name
            _assert_status_chart_320(page, view, name)
            page.screenshot(path=str(shots / f"209-runs-{name}-{theme}.png"), full_page=True)

            # Focus a bay: it expands in place and its activity streams over the real SSE
            work.get_by_role("button", name="partner/conn · check the User-Agent").click()
            assert page.evaluate("location.hash") == "#floor/run/run-work"
            detail = page.get_by_role("region", name="Run 02")
            detail.get_by_role("log", name="Activity").wait_for()
            page.wait_for_function("() => document.querySelectorAll('.fp-feed-row').length === 2")
            assert "$ pytest -q" in detail.inner_text()
            assert detail.get_by_role("status").inner_text().strip().lower() == "live"
            page.screenshot(path=str(shots / f"209-focused-{name}-{theme}.png"))
            page.keyboard.press("Escape")
            detail.wait_for(state="detached")
            assert page.evaluate("location.hash") == "#floor"
            csp.extend(page.evaluate("window.__csp"))
            ctx.close()

    ctx, page = open_page(VIEWS["1440x900"], "light", "/#floor")
    page.wait_for_function(_NEXT_SETTLED_JS)
    chips = page.get_by_role("group", name="Show runs for")
    chips.get_by_role("button", name="partner/mcp: 0 unfinished").click()
    assert page.evaluate("location.hash") == "#floor?repo=partner%2Fmcp"
    page.get_by_text("Nothing is running.").wait_for()
    assert page.locator(".fp-run:not(.fp-run-bay)").count() == 1
    page.get_by_role("radio", name="Repo").check()
    page.locator("[data-lane]").first.wait_for()
    assert page.locator("[data-lane]").evaluate_all("ls => ls.map(l => l.dataset.lane)") == [
        "partner/mcp"
    ]
    chips.get_by_role("button", name="All repos: 3 unfinished").click()
    assert page.locator("[data-lane]").evaluate_all("ls => ls.map(l => l.dataset.lane)") == [
        "partner/conn",
        "partner/mcp",
    ]
    # Each lane's header carries its own small chart (#320), named in words
    assert page.locator("[data-lane] [data-lane-chart]").evaluate_all(
        "cs => cs.map(c => /^\\d+ working, \\d+ needs? you, \\d+ shipped today\\./"
        ".test(c.getAttribute('aria-label')))"
    ) == [True, True]
    csp.extend(page.evaluate("window.__csp"))
    ctx.close()
    return csp


# Counts every WebGL2 draw call and every requestAnimationFrame the page asks for, records each
# WebGL2 context made, and can hold the page's frames a set time after a pulse starts (so a
# screenshot catches the scene mid-pulse). Playwright's own polling runs in its utility world.
_CELL_PROBE = """
window.__draws = 0; window.__frames = 0; window.__gl = [];
window.__hold = false; window.__holdAt = 0; window.__held = [];
for (const name of ['drawArrays', 'drawElements', 'drawArraysInstanced',
                    'drawElementsInstanced', 'drawRangeElements']) {
    const draw = WebGL2RenderingContext.prototype[name];
    WebGL2RenderingContext.prototype[name] = function (...args) {
        window.__draws += 1;
        return draw.apply(this, args);
    };
}
const getContext = HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext = function (type, ...rest) {
    const ctx = getContext.call(this, type, ...rest);
    if (type === 'webgl2' && ctx) window.__gl.push(ctx);
    return ctx;
};
const raf = window.requestAnimationFrame.bind(window);
window.requestAnimationFrame = (cb) => {
    window.__frames += 1;
    return raf((t) => {
        if (window.__hold) { window.__held.push(cb); return; }
        cb(t);
        if (window.__holdAt && t >= window.__holdAt) window.__hold = true;
    });
};
window.__release = () => {
    window.__hold = false; window.__holdAt = 0;
    const held = window.__held; window.__held = [];
    held.forEach((cb) => raf(cb));
};
window.__holdAfterPulse = (ms) => new Promise((resolve) => {
    const watch = new MutationObserver(() => {
        if (document.querySelector('.fp-cell-live')?.dataset.pulse === 'playing') {
            watch.disconnect();
            window.__holdAt = performance.now() + ms;
            resolve(true);
        }
    });
    watch.observe(document.body,
                  {attributes: true, subtree: true, attributeFilter: ['data-pulse']});
});
"""

_THREE_LOADED_JS = (
    "performance.getEntriesByType('resource').some((e) => /\\/three-[^/]*\\.js$/.test(e.name))"
)


def _quiet(page: Any, ms: int = 1500) -> tuple[int, int]:
    """GL draw calls and frame requests over ``ms`` of wall time."""
    before = page.evaluate("[window.__draws, window.__frames]")
    page.wait_for_timeout(ms)
    after = page.evaluate("[window.__draws, window.__frames]")
    return after[0] - before[0], after[1] - before[1]


def _settle(page: Any) -> None:
    """Waits until the page has drawn nothing for 400 ms (a dolly or a pulse has played out)."""
    for _ in range(40):
        if _quiet(page, 400)[0] == 0:
            return
    raise AssertionError("the Cell never came to rest")


def _cell_event(pg_dsn: str, text: str) -> None:
    """One real event for the focused run, as the worker records it; the SSE stream sends it."""
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute(
            "INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type,"
            " data) VALUES ('t1', 'owner-201', 'f-conn', 'run-work', 'sandbox', 'tool_output',"
            " %s)",
            (json.dumps({"text": text}),),
        )


def _check_cell_227(open_page: Any, origin: str, shots: Path, pg_dsn: str) -> list[str]:
    """The live Cell (#227) in the focused bay of run-work; returns the CSP violations it saw."""
    csp: list[str] = []
    n = 0
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            phone = size[0] <= 640
            ctx, page = open_page(size, theme, "/#floor")
            ctx.add_init_script(_CELL_PROBE)
            page.reload(wait_until="networkidle")
            page.wait_for_function(_NEXT_SETTLED_JS)
            # The three.js chunk is not in the entry: nothing loads it until a bay is focused
            assert page.evaluate(_THREE_LOADED_JS) is False, name
            page.locator("[data-run-id=run-work]").get_by_role(
                "button", name="partner/conn · check the User-Agent"
            ).click()
            cell = page.locator(".fp-cell-live")
            cell.wait_for()
            # S1's SVG Cell stays the one named picture, in both renderers
            img = cell.get_by_role("img")
            assert img.evaluate("e => e.tagName") == "svg", name
            assert img.get_attribute("aria-label").startswith("Claude Code run at Working"), name
            if phone:
                # A phone keeps the SVG: no canvas, no context, no three.js
                page.wait_for_timeout(500)
                assert cell.get_attribute("data-renderer") == "svg", name
                made = "[window.__gl.length, document.querySelectorAll('canvas').length]"
                assert page.evaluate(made) == [0, 0], name
                assert page.evaluate(_THREE_LOADED_JS) is False, name
            else:
                cell.locator("canvas[aria-hidden=true]").wait_for(state="attached")
                page.locator('.fp-cell-live[data-renderer="webgl"]').wait_for()
                assert page.evaluate(_THREE_LOADED_JS) is True, name
                assert page.evaluate("window.__gl.length") == 1, name
                # The focus dolly plays once, then the scene is still: no draws, no frames
                _settle(page)
                assert _quiet(page) == (0, 0), f"frames at rest in {name}"
            page.screenshot(path=str(shots / f"227-cell-rest-{name}-{theme}.png"))

            # A real run event: the stream brings it, the Cell pulses once, then rests again
            n += 1
            if phone:
                _cell_event(pg_dsn, f"phone event {n}")
                cell.locator(".fp-cell-pulse").wait_for()
                page.wait_for_timeout(230)
                page.evaluate("document.getAnimations().forEach((a) => a.pause())")
                page.screenshot(path=str(shots / f"227-cell-pulse-{name}-{theme}.png"))
                page.evaluate("document.getAnimations().forEach((a) => a.play())")
            else:
                drawn = page.evaluate("window.__draws")
                # Armed, not awaited: it resolves only once the pulse this event starts is playing
                page.evaluate("() => { window.__holdAfterPulse(200); }")
                _cell_event(pg_dsn, f"desktop event {n}")
                page.wait_for_function("() => window.__hold === true", polling=20)
                page.screenshot(path=str(shots / f"227-cell-pulse-{name}-{theme}.png"))
                page.evaluate("window.__release()")
                page.wait_for_function(
                    "() => !document.querySelector('.fp-cell-live').dataset.pulse"
                )
                assert page.evaluate("window.__draws") > drawn, "the event drew nothing"
                _settle(page)
                assert _quiet(page) == (0, 0), f"frames after the pulse in {name}"
            page.get_by_role("region", name="Run 02").get_by_text(f"event {n}").wait_for()

            # Closing the bay releases the GPU: the canvas goes and every context is lost
            page.keyboard.press("Escape")
            cell.wait_for(state="detached")
            assert page.evaluate(
                "[document.querySelectorAll('canvas').length,"
                " window.__gl.every((gl) => gl.isContextLost())]"
            ) == [0, True], name
            csp.extend(page.evaluate("window.__csp"))
            ctx.close()
    return csp


# Open terminal (#349) on #348's relay, which this harness does not mount (its run terminal flag
# is off, so `RunView.terminal` is null), so the browser is handed the relay's frames by
# Playwright and the view's `terminal` block as the labs app sends it. The pane's bytes are
# hostile on purpose: a title, an OSC 52 clipboard write, a `javascript:` OSC 8 link and the
# queries a terminal answers (DA1, CPR, OSC 11).
_TERMINAL_WS = re.compile(r"/ws/runs/run-work/terminal$")
_SANDBOX_ID = "pf-run-work-0a1b2c3d4e"
_HOSTILE_SEED = (
    b"\x1b]2;pwned-title\x07\x1b]52;c;cHduZWQ=\x07"
    b"\x1b]8;;javascript:alert(1)\x07click me\x1b]8;;\x07 "
    b"\x1b[c\x1b[6n\x1b]11;?\x07"
    b"PF-CUJ-349 seed\r\n\x1b[32m> check the User-Agent\x1b[39m\r\n"
)
_SHARED_NOTICE = "Other runs' agents can see and type into this session. Never type secrets."


def _terminal_view(shared: bool) -> Callable[[Any], None]:
    """run-work's terminal can open (in a Sandbox other runs share, or its own), with the
    ``sandbox_id`` (#359) Copy SSH command puts in the command ssh takes."""
    def fulfill(route: Any) -> None:
        resp = route.fetch()
        body = resp.json()
        for run in body.get("runs", [body]):
            if run.get("run_id") == "run-work":
                run["terminal"] = {
                    "can_open": True, "blocked_reason": None, "path": "omni",
                    "can_take_control": True, "control_blocked_reason": None,
                    "shared_sandbox": shared, "sandbox_id": _SANDBOX_ID,
                }
        route.fulfill(response=resp, json=body)
    return fulfill


_with_terminal = _terminal_view(shared=True)


def _check_run_terminal_349(open_page: Any, origin: str, shots: Path, pg_dsn: str) -> list[str]:
    """Open terminal on run-work's focused bay (#349); returns the CSP violations it saw. Live,
    the flag is off and the view's terminal is null, so there is no button. Handed one, it opens
    view-only on the relay's frames: the seed draws under the real CSP, the pane's title never
    reaches the page, its OSC 52 never reaches the clipboard, the terminal answers none of the
    pane's queries and nothing typed is sent (the browser sends the relay nothing at all), the
    shared-Sandbox notice is the design's, and Copy SSH command copies the Sandbox id's command.
    The relay closing 4410 says why, with a next step. Each pass touches run-work first, so the
    matrix shoots the same live bay every time rather than one that has gone quiet (#360)."""
    from playwright.sync_api import expect

    csp: list[str] = []
    ctx, page = open_page(VIEWS["1440x900"], "light", "/#floor/run/run-work")
    page.get_by_role("region", name="Run 02").wait_for()
    assert page.get_by_role("button", name=re.compile("^Open terminal")).count() == 0
    csp.extend(page.evaluate("window.__csp"))
    ctx.close()

    for theme in THEMES:
        for name, size in views(VIEWS).items():
            _touch_running(pg_dsn, "run-work")
            ctx, page = open_page(size, theme, "/#floor")
            ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
            sent: list[Any] = []
            relay: dict[str, Any] = {}

            def attach(ws: Any, sent: list[Any] = sent, relay: dict[str, Any] = relay) -> None:
                relay["ws"] = ws
                ws.on_message(lambda message: sent.append(message))
                ws.send(json.dumps({"event": "terminal_open", "data": {
                    "run_id": "run-work", "mode": "view", "source": "omni_attach",
                    "closes_at": "2099-01-01T00:00:00Z", "shared_sandbox": True,
                }}))
                ws.send(_HOSTILE_SEED)

            page.route_web_socket(_TERMINAL_WS, attach)
            page.route(_FLOOR_READS, _with_terminal)
            page.goto(origin + "/#floor/run/run-work", wait_until="networkidle")
            title = page.title()
            page.get_by_role("button", name="Open terminal: run 02, view-only").click()
            panel = page.get_by_role("region", name="Terminal, run 02")
            expect(panel.get_by_text("Watching · view-only", exact=True)).to_be_visible()
            expect(panel.locator(".xterm-rows")).to_contain_text("PF-CUJ-349 seed")
            expect(panel.get_by_role("note")).to_have_text(_SHARED_NOTICE)
            panel.locator(".fp-term-screen").click()
            page.keyboard.type("echo typed\n")
            page.wait_for_timeout(300)
            assert sent == [], sent
            assert page.title() == title
            assert page.evaluate("navigator.clipboard.readText()") != "pwned"
            panel.get_by_role("button", name="Copy SSH command").click()
            expect(panel.get_by_role("button", name="Copied")).to_be_visible()
            assert page.evaluate("navigator.clipboard.readText()") == (
                f"databricks sandbox ssh {_SANDBOX_ID}"
            )
            # xterm measures its glyphs in a hidden span it parks off-screen (left: -9999em)
            spills = _FLOOR_VIOLATIONS_JS if size[0] > 640 else _BAY_VIOLATIONS_JS
            violations = [
                v for v in page.evaluate(spills) if not v.startswith("xterm-char-measure-element")
            ]
            assert violations == [], f"Open terminal overflow {name}: {violations[:5]}"
            panel.scroll_into_view_if_needed()
            page.wait_for_timeout(400)  # the panel's fade has landed
            page.screenshot(path=str(shots / f"349-terminal-{name}-{theme}.png"))

            reason = "The run is closed and its Sandbox is gone. See its results."
            relay["ws"].send(json.dumps({"event": "terminal_closed", "data": {
                "kind": "gone", "code": 4410, "reason": reason,
            }}))
            relay["ws"].close(code=4410, reason=reason)
            expect(panel.locator(".fp-term-state")).to_contain_text(
                "The run is closed and its Sandbox is gone"
            )
            close = panel.get_by_role("button", name="Close the terminal", exact=True)
            expect(close).to_be_visible()
            assert sent == [], sent
            page.screenshot(path=str(shots / f"349-terminal-gone-{name}-{theme}.png"))
            csp.extend(page.evaluate("window.__csp"))
            ctx.close()
    csp.extend(_check_take_control_350(open_page, origin, shots))
    return csp


# Take control (#350) on #362's protocol, played by Playwright as #349's step plays the relay
_SOCKET_ID = "cuj350-socket-0123456789"
_TICKET = "cuj350-ticket-not-a-secret-0123456789"
_IDLE_350 = ("Nothing was typed for a while, so control went back to view. Take control to"
             " type again.")
_NOTICE_350 = "Other runs' workers in this Sandbox could see this screen. Don't type secrets."
_BANG_350 = "Commands you type here aren't checked by guardrails."


def _control(**changes: Any) -> str:
    """One ``terminal_control`` frame (``TerminalControlView``): a view socket, unless changed."""
    data: dict[str, Any] = {
        "socket_id": _SOCKET_ID, "mode": "view", "can_take_control": True,
        "blocked_reason": None, "writer": None, "idle_drop_seconds": None,
        "shared_sandbox": False, "turn": "unknown", "held_bytes": 0, "held_preview": None,
        "pending_confirm": None, "reason": "opened", "message": None,
    }
    data.update(changes)
    if data["mode"] == "control":
        data.setdefault("writer", "this")
    return json.dumps({"event": "terminal_control", "data": data})


def _ticket_route(posts: list[Any]) -> Callable[[Any], None]:
    """``POST /api/runs/run-work/terminal/control`` as #362 answers it: a ticket, ``no-store``;
    what each POST sent (its body and CSRF header) lands in ``posts``."""
    def fulfill(route: Any) -> None:
        posts.append((route.request.post_data_json,
                      route.request.headers.get("x-codaf-csrf", "")))
        route.fulfill(json={"ticket": _TICKET, "expires_at": "2099-01-01T00:00:30Z"},
                      headers={"Cache-Control": "no-store"})
    return fulfill


_IN_CONTROL = {"mode": "control", "can_take_control": False, "writer": "this",
               "idle_drop_seconds": 300, "turn": "idle"}


def _check_take_control_350(open_page: Any, origin: str, shots: Path) -> list[str]:
    """Take control of run-work's worker pane (#350); returns the CSP violations it saw. The
    button opens what it means; yes POSTs for a ticket naming the socket, with the CSRF header;
    the ticket is the socket's first frame; then the amber banner, the screen takes keys as
    binary frames (never a resize), no key is trapped (Tab leaves the watching screen, F6 the
    controlled one), held input shows with Discard, Ctrl-C asks first and sends the confirm, a
    ``!`` line brings the guardrails warning, another run joining shows the shared-Sandbox
    notice in control, Hand back sends its frame, and a dropped control says why.
    """
    from playwright.sync_api import expect

    csp: list[str] = []
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            ctx, page = open_page(size, theme, "/#floor")
            sent: list[Any] = []
            relay: dict[str, Any] = {}
            posts: list[Any] = []

            def attach(ws: Any, sent: list[Any] = sent, relay: dict[str, Any] = relay) -> None:
                relay["ws"] = ws

                def heard(message: Any) -> None:
                    sent.append(message)
                    if isinstance(message, str) and '"take_control"' in message:
                        ws.send(_control(**_IN_CONTROL, reason="granted"))
                        ws.send(b"\x1b[H\x1b[2JPF-CUJ-350 in control\r\n> ")
                ws.on_message(heard)
                ws.send(json.dumps({"event": "terminal_open", "data": {
                    "run_id": "run-work", "mode": "view", "source": "omni_attach",
                    "closes_at": "2099-01-01T00:00:00Z", "shared_sandbox": False,
                }}))
                ws.send(_control())
                ws.send(b"PF-CUJ-350 seed\r\n\x1b[32m> check the User-Agent\x1b[39m\r\n")

            page.route_web_socket(_TERMINAL_WS, attach)
            page.route(_FLOOR_READS, _terminal_view(shared=False))
            page.route(re.compile(r"/api/runs/run-work/terminal/control$"), _ticket_route(posts))
            page.goto(origin + "/#floor/run/run-work", wait_until="networkidle")
            page.get_by_role("button", name="Open terminal: run 02, view-only").click()
            panel = page.get_by_role("region", name="Terminal, run 02")
            expect(panel.locator(".xterm-rows")).to_contain_text("PF-CUJ-350 seed")
            panel.scroll_into_view_if_needed()
            page.wait_for_timeout(400)
            page.screenshot(path=str(shots / f"350-view-{name}-{theme}.png"))
            # Watching, the real xterm traps no key: Tab moves on from the screen
            panel.locator(".fp-term-screen").click()
            page.keyboard.press("Tab")
            assert page.evaluate("!document.activeElement.closest('.fp-term-screen')")

            # What it means first; yes asks for the ticket, which goes on the socket, not a URL
            panel.get_by_role("button", name="Take control").click()
            ask = panel.get_by_role("group", name="Take control of run 02's worker?")
            expect(ask).to_contain_text("Esc interrupts it")
            assert sent == [], sent
            ask.get_by_role("button", name="Take control").click()
            expect(panel.get_by_text("You're in control", exact=True)).to_be_visible()
            assert posts[0][0] == {"socket_id": _SOCKET_ID}
            assert posts[0][1], "the ticket POST carries the CSRF header"
            assert json.loads(sent[0]) == {"type": "take_control", "ticket": _TICKET}, sent
            expect(panel.locator(".xterm-rows")).to_contain_text("PF-CUJ-350 in control")
            page.keyboard.type("ls")
            page.wait_for_timeout(300)
            assert sent[1:] == [b"l", b"s"], sent
            spills = _FLOOR_VIOLATIONS_JS if size[0] > 640 else _BAY_VIOLATIONS_JS
            violations = [
                v for v in page.evaluate(spills) if not v.startswith("xterm-char-measure-element")
            ]
            assert violations == [], f"Take control overflow {name}: {violations[:5]}"
            page.wait_for_timeout(400)
            page.screenshot(path=str(shots / f"350-control-{name}-{theme}.png"))
            # In control Tab is the worker's; F6 leaves the screen for Hand back, sending nothing
            page.keyboard.press("F6")
            expect(panel.get_by_role("button", name="Hand back")).to_be_focused()
            assert sent[1:] == [b"l", b"s"], sent

            # Mid-turn: what is typed is held, with Discard
            ws = relay["ws"]
            held = {**_IN_CONTROL, "turn": "busy", "held_bytes": 12,
                    "held_preview": "fix the test"}
            ws.send(_control(**held, reason="held"))
            expect(panel.get_by_role("group", name="Held input")).to_contain_text("fix the test")
            expect(panel.get_by_text("Worker mid-turn", exact=True)).to_be_visible()
            page.wait_for_timeout(400)
            page.screenshot(path=str(shots / f"350-held-{name}-{theme}.png"))

            # Ctrl-C is the worker's only after the owner's OK
            panel.locator(".fp-term-screen").click()
            page.keyboard.press("Control+c")
            page.wait_for_timeout(300)
            assert sent[-1] == b"\x03", sent
            ws.send(_control(**held, pending_confirm="interrupt", reason="confirm_interrupt",
                             message="Ctrl-C interrupts the worker, and a second one exits"
                             " Claude. Send it?"))
            confirm = panel.get_by_role("alertdialog", name="Send Ctrl-C to the worker?")
            expect(confirm).to_be_visible()
            page.wait_for_timeout(400)
            page.screenshot(path=str(shots / f"350-ctrl-c-{name}-{theme}.png"))
            confirm.get_by_role("button", name="Send Ctrl-C").click()
            page.wait_for_timeout(300)
            assert json.loads(sent[-1]) == {"type": "confirm", "action": "interrupt"}
            ws.send(_control(**_IN_CONTROL, reason="interrupt_sent"))
            expect(confirm).to_have_count(0)

            # A ! line and another run joining (the Omni path): the warning, then the notice
            ws.send(_control(**_IN_CONTROL, reason="unguarded_command", message=_BANG_350))
            ws.send(_control(**_IN_CONTROL, shared_sandbox=True, reason="shared_sandbox",
                             message=_NOTICE_350))
            expect(panel.get_by_role("note")).to_have_text(_NOTICE_350)
            expect(panel.get_by_text(_BANG_350, exact=True)).to_be_visible()
            panel.evaluate("el => el.scrollIntoView({block: 'start'})")
            page.wait_for_timeout(400)
            page.screenshot(path=str(shots / f"350-shared-{name}-{theme}.png"))

            # Hand back, then control lost on its own: said, in plain words
            panel.get_by_role("button", name="Hand back").click()
            page.wait_for_timeout(300)
            assert json.loads(sent[-1]) == {"type": "hand_back"}
            ws.send(_control(reason="handed_back"))
            expect(panel.get_by_test_id("term-said")).to_have_text(
                "You handed back control. Watching, view-only.")
            panel.get_by_role("button", name="Take control").click()
            panel.get_by_role("group", name="Take control of run 02's worker?").get_by_role(
                "button", name="Take control").click()
            expect(panel.get_by_text("You're in control", exact=True)).to_be_visible()
            ws.send(_control(reason="idle", message=_IDLE_350))
            ws.send(b"\x1b[H\x1b[2JPF-CUJ-350 watching again\r\n")
            expect(panel.get_by_test_id("term-said")).to_have_text(_IDLE_350)
            expect(panel.get_by_text("You're in control", exact=True)).to_have_count(0)
            # Text frames are JSON control only: never a resize, never the pane's keys
            texts = [json.loads(m)["type"] for m in sent if isinstance(m, str)]
            assert texts == ["take_control", "confirm", "hand_back", "take_control"], texts
            panel.evaluate("el => el.scrollIntoView({block: 'start'})")
            page.wait_for_timeout(400)
            page.screenshot(path=str(shots / f"350-lost-{name}-{theme}.png"))
            csp.extend(page.evaluate("window.__csp"))
            ctx.close()
    return csp


_NEXT_SETTLED_JS = """() => {
    const line = document.querySelector('[data-testid=next-line]');
    return line && !line.textContent.includes('Checking');
}"""

# Home (#271): its Next line has read, and so have its counts
_HOME_SETTLED_JS = """() => {
    const line = document.querySelector('[data-testid=home-next]');
    const counts = document.querySelector('.fp-home-counts');
    return line && !line.textContent.includes('Checking') && counts?.dataset.state === 'ready';
}"""

_HOME_COUNTS_JS = """() => Object.fromEntries([...document.querySelectorAll('.fp-home-count')]
    .map((c) => [c.querySelector('dt'), c.querySelector('dd')].map((e) => e.textContent.trim())))"""

# The grid's lines run through the column's edge and end on the title strip's top, on a line
_GRID_ALIGNED_JS = """() => {
    const at = (s) => document.querySelector(s).getBoundingClientRect();
    const p = document.querySelector('.fp-grid pattern');
    const mod = (v) => ((Math.round(v) % 48) + 48) % 48;
    const got = [mod(at('.fp-home-title').left - at('.fp-home').left), Number(p.getAttribute('x')),
        mod(at('.fp-home-strip').top - at('.fp-home').top), Number(p.getAttribute('y'))];
    const ok = Math.abs(got[0] - got[1]) <= 1 && Math.abs(got[2] - got[3]) <= 1;
    return ok;
}"""

# The display line never runs past the column, at any size
_TITLE_FITS_JS = """() => [...document.querySelectorAll('.fp-home-title, .fp-home-title > span')]
    .every((s) => s.scrollWidth <= s.clientWidth + 1)"""


# A mock github.com behind the real vault: the device flow stays pending until the test approves
_GITHUB: dict[str, Any] = {"approved": False, "polls": 0}


def _github(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/login/device/code":
        return httpx.Response(
            200,
            json={
                "device_code": "dc-cuj-211-server-only",
                "user_code": "WDJB-MJHT",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 1,
            },
        )
    if path == "/login/oauth/access_token":
        _GITHUB["polls"] += 1
        if not _GITHUB["approved"]:
            return httpx.Response(200, json={"error": "authorization_pending"})
        return httpx.Response(
            200, json={"access_token": "gho_cuj211_fake", "scope": "repo", "token_type": "bearer"}
        )
    if path == "/user":
        return httpx.Response(200, json={"login": "cuj-dev", "name": "CUJ Dev"})
    return httpx.Response(404, json={"message": "Not Found"})


_CARDS_JS = """() => {
    const box = (p) => document.querySelector(`.fp-dcc[data-provider="${p}"]`)
        .getBoundingClientRect();
    const d = box('databricks'), g = box('github');
    return {dTop: d.top, dRight: d.right, dBottom: d.bottom, gTop: g.top, gLeft: g.left};
}"""


def test_floor_preview_shell_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    _GITHUB.update(approved=False, polls=0)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    port = _free_port()
    origin = f"http://127.0.0.1:{port}"
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}

    idp = SecureCodeIdP()
    with serve_http(idp) as ws:

        async def _serve() -> None:
            async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
                await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_DEVELOPER_MODE": "true",
                    "CODAF_OWNER_USER": "owner-201",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": origin,
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "false",
                }
            )
            async with bootstrap_runtime(
                settings, dsn=pg_dsn, workspace_host=ws, cred_key="v1:cuj-201-key"
            ) as rt:
                srv = DualListenerServer(settings=settings, broker=rt.broker)
                rt.attach_to(srv.main_app, srv.path_a_app)
                srv.main_app.state.github_vault = GitHubTokenVault(
                    client_id="Iv1.cuj-211", transport=httpx.MockTransport(_github)
                )
                srv.main_app.state.frontend_dist_dir = REPO / "frontend" / "dist"
                holder.update(loop=asyncio.get_running_loop(), srv=srv)
                task = asyncio.create_task(srv.serve())
                await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
                async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as db:
                    await db.execute(_SEED_209)
                started.set()
                await task

        thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
        thread.start()
        assert started.wait(timeout=20.0)

        console_errors: list[str] = []
        page_errors: list[str] = []
        foreign_requests: list[str] = []
        csp: list[str] = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=CHROME_PATH,
                    headless=True,
                    # Software WebGL2 for the live Cell (#227) on Chrome builds without a fallback
                    args=["--no-sandbox", "--enable-unsafe-swiftshader"],
                )

                def _open(size: tuple[int, int], theme: str, path: str) -> Any:
                    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
                    developer_view(ctx)
                    ctx.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
                    ctx.add_init_script(_CSP_PROBE)
                    page = ctx.new_page()
                    page.on(
                        "console",
                        lambda m: console_errors.append(m.text) if m.type == "error" else None,
                    )
                    page.on("pageerror", lambda e: page_errors.append(str(e)))
                    page.on(
                        "request",
                        lambda r: (
                            None
                            if r.url.startswith(origin) or r.url.startswith("data:")
                            else foreign_requests.append(r.url)
                        ),
                    )
                    page.goto(origin + path, wait_until="networkidle")
                    return ctx, page

                for theme in THEMES:
                    for name, size in views(VIEWS).items():
                        # The Floor (S9, #249); the bare URL opens Home since #301
                        ctx, page = _open(size, theme, "/#floor")
                        page.get_by_test_id("floor-shell").wait_for()
                        page.wait_for_function(_NEXT_SETTLED_JS)
                        assert page.evaluate("location.hash") == "#floor", name
                        assert page.evaluate("document.documentElement.dataset.theme") == theme
                        # The live API answered: neither still loading nor unreachable
                        next_text = page.get_by_test_id("next-line").inner_text()
                        assert "Can't reach PartyFact" not in next_text, next_text
                        # GitHub is not connected yet: the worker holds the queued run (#258).
                        # Its bay, under Working (#260), says why in the backend's own words
                        # and carries the button that lifts the hold (#302)
                        held = page.locator("[data-run-id=run-queue]")
                        why = "Connect GitHub so this run can start"
                        assert f"{why}: every run ends in a pull request." in held.inner_text()
                        assert held.get_by_role("button", name="Connect GitHub").count() == 1
                        style = page.evaluate(
                            """() => {
                                const bar = document.querySelector('.fp-bar')
                                    .getBoundingClientRect();
                                return {
                                    ground: getComputedStyle(document.querySelector('.fp-shell'))
                                        .backgroundColor,
                                    barTop: bar.top, barHeight: bar.height,
                                    lava: document.querySelectorAll('.fp-next-action').length,
                                };
                            }"""
                        )
                        assert style["ground"] == GROUND[theme], name
                        bar_h = 56 if size[0] > 640 else 108  # a phone's second row (#378)
                        assert (style["barTop"], style["barHeight"]) == (0, bar_h), name
                        assert style["lava"] <= 1, name
                        violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
                        assert violations == [], f"Layout overflow in {name}: {violations[:5]}"
                        page.screenshot(path=str(shots / f"201-floor-{name}-{theme}.png"))
                        csp.extend(page.evaluate("window.__csp"))
                        ctx.close()

                ctx, page = _open(VIEWS["1440x900"], "light", "/#floor")
                page.wait_for_function(_NEXT_SETTLED_JS)
                page.get_by_role("button", name="Connections:").click()
                dialog = page.get_by_role("dialog", name="Connections")
                dialog.wait_for()
                assert page.evaluate("location.hash") == "#floor/connections"
                assert "owner-201" in dialog.inner_text()

                # S3: both device flows, side by side
                page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
                db_card = dialog.locator('.fp-dcc[data-provider="databricks"]')
                gh_card = dialog.locator('.fp-dcc[data-provider="github"]')
                gh_card.get_by_role("button", name="Connect GitHub").click()
                gh_card.get_by_text("WDJB-MJHT").wait_for()
                gh_card.get_by_text("Waiting for you to approve on GitHub.").wait_for()
                db_card.get_by_role("button", name="Sign in with a code").click()
                db_code = db_card.locator(".fp-dcc-code")
                db_code.wait_for()
                cards = page.evaluate(_CARDS_JS)
                assert abs(cards["dTop"] - cards["gTop"]) <= 1, cards
                assert cards["gLeft"] > cards["dRight"], cards
                assert gh_card.get_by_role("link", name="Open GitHub").get_attribute(
                    "href"
                ) == "https://github.com/login/device"
                gh_card.get_by_role("button", name="Copy the code WDJB-MJHT").click()
                gh_card.get_by_role("button", name="Copied").wait_for()
                assert page.evaluate("navigator.clipboard.readText()") == "WDJB-MJHT"
                page.wait_for_timeout(300)
                page.screenshot(path=str(shots / "211-connections-flows-1440x900-light.png"))
                # GitHub says "pending" at least once and the card keeps waiting through it
                for _ in range(50):
                    if _GITHUB["polls"] >= 1:
                        break
                    page.wait_for_timeout(100)
                assert _GITHUB["polls"] >= 1
                assert gh_card.get_by_text("Waiting for you to approve on GitHub.").is_visible()

                _GITHUB["approved"] = True
                connected = gh_card.locator(".fp-dcc-line", has_text="Connected as cuj-dev")
                connected.wait_for(timeout=10_000)
                # The card reveals from the poll reply; the top bar follows the Connections re-read
                page.wait_for_function(
                    "document.querySelector('.fp-conn').getAttribute('aria-label')"
                    ".includes('GitHub connected')"
                )
                db_card.get_by_label("Enter the confirmation code").fill(
                    idp.confirmation_code_for(db_code.inner_text())
                )
                db_card.get_by_role("button", name="Confirm").click()
                db_card.get_by_text("Runs keep going until").wait_for()
                dialog.locator('.fp-conns[data-joined="true"]').wait_for()
                page.wait_for_timeout(500)
                page.screenshot(path=str(shots / "211-connections-joined-1440x900-light.png"))
                assert "gho_cuj211_fake" not in page.content()
                assert "dc-cuj-211-server-only" not in page.content()

                page.keyboard.press("Escape")
                dialog.wait_for(state="detached")
                assert page.evaluate("location.hash") == "#floor"
                csp.extend(page.evaluate("window.__csp"))
                ctx.close()

                # On a phone the two cards stack; a flow can be cancelled
                ctx, page = _open(VIEWS["390x844"], "dark", "/#floor/connections")
                dialog = page.get_by_role("dialog", name="Connections")
                db_card = dialog.locator('.fp-dcc[data-provider="databricks"]')
                db_card.get_by_role("button", name="Sign in again").click()
                db_card.locator(".fp-dcc-code").wait_for()
                cards = page.evaluate(_CARDS_JS)
                assert cards["gTop"] > cards["dBottom"], cards
                page.screenshot(path=str(shots / "211-connections-stacked-390x844-dark.png"))
                db_card.get_by_role("button", name="Cancel").click()
                db_card.locator(".fp-dcc-steps").wait_for(state="detached")
                assert "Connected as cuj-dev" in dialog.inner_text()
                csp.extend(page.evaluate("window.__csp"))
                ctx.close()
                ctx, page = _open(VIEWS["1440x900"], "light", "/#floor")
                page.wait_for_function(_NEXT_SETTLED_JS)

                # The in-memory fake is development-only: production stays on the live API
                page.goto(origin + "/#floor?fake=runsInFlight", wait_until="networkidle")
                page.wait_for_function(_NEXT_SETTLED_JS)
                assert page.locator("[data-run-id=run_08conn]").count() == 0
                assert "acme/connector" not in page.inner_text("body")

                csp.extend(page.evaluate("window.__csp"))
                ctx.close()

                csp.extend(_check_legacy_redirects_249(_open, origin, shots))

                csp.extend(_check_runs_surface_209(_open, origin, shots, pg_dsn))
                csp.extend(_check_cell_227(_open, origin, shots, pg_dsn))
                csp.extend(_check_run_terminal_349(_open, origin, shots, pg_dsn))
                browser.close()
        finally:
            srv = holder.get("srv")
            if srv is not None:
                holder["loop"].call_soon_threadsafe(srv.request_shutdown)
            thread.join(timeout=15.0)

    assert page_errors == []
    assert console_errors == []
    assert csp == []
    assert foreign_requests == []


# --- The shared live server and page helpers (the S4 CUJ uses them; S9 folds the rest in) ----


def _main_agent_slot(
    gateway: Any, repo_lookup: Any = None, developer_mode: bool = True
) -> Callable[[Any], Any]:
    """The ``main_agent`` slot: the real Agent Bricks agent whose model is ``gateway``."""

    def _build(ctx: Any) -> Any:
        from tests.agentbricks_support import main_agent

        from codaf.agentbricks.store import build_engine

        extra = {"repo_lookup": repo_lookup} if repo_lookup is not None else {}
        return main_agent(
            developer_mode=developer_mode,
            conn=ctx.pool,
            ticket_drafter=ctx.ticket_drafter,
            a2ui_engine=ctx.a2ui_engine,
            workspace_host=ctx.workspace_host,
            broker=ctx.broker,
            genie=ctx.genie,
            engine=build_engine(ctx.pool.conninfo),
            transport=gateway.transport,
            **extra,
        )

    return _build


@contextmanager
def _live_floor(
    pg_dsn: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_state: dict[str, Any] | None = None,
    *,
    idp: SecureCodeIdP | None = None,
    components: dict[str, Callable[[Any], Any]] | None = None,
    worker: bool = False,
    developer_mode: bool = True,
    **boot: Any,
) -> Iterator[str]:
    """The built SPA on a live ``DualListenerServer`` (real CSP, real Postgres): its origin.

    ``app_state`` is set on the main app's state after the runtime attaches (test seams);
    ``boot`` goes to ``bootstrap_runtime``;
    ``idp`` lets a test sign in for real (S6: the secure-code IdP's confirmation codes);
    ``components`` fill runtime slots (the main agent on a fake gateway, ``_main_agent_slot``;
    the first session's fake Sandbox and publisher) and ``worker`` runs the real worker loop in
    the server's event loop; ``developer_mode=False`` is the validation app (#373).
    """
    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    for slot, factory in (components or {}).items():
        runtime.register_component(slot, factory)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    port = _free_port()
    origin = f"http://127.0.0.1:{port}"
    started = threading.Event()
    holder: dict[str, Any] = {}

    with serve_http(idp or SecureCodeIdP()) as ws:

        async def _serve() -> None:
            async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
                await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_DEVELOPER_MODE": str(developer_mode).lower(),
                    "CODAF_OWNER_USER": "owner-201",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": origin,
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "false",
                }
            )
            async with bootstrap_runtime(
                settings, dsn=pg_dsn, workspace_host=ws, cred_key="v1:cuj-201-key", **boot
            ) as rt:
                srv = DualListenerServer(settings=settings, broker=rt.broker)
                rt.attach_to(srv.main_app, srv.path_a_app)
                srv.main_app.state.frontend_dist_dir = REPO / "frontend" / "dist"
                for name, value in (app_state or {}).items():
                    setattr(srv.main_app.state, name, value)
                holder.update(loop=asyncio.get_running_loop(), srv=srv)
                stop = asyncio.Event()
                loop_task = (
                    asyncio.create_task(
                        rt.parts["developer"].run_worker_loop(stop, tick_interval_seconds=0.25)
                    )
                    if worker
                    else None
                )
                # The validation runner has no interval, so it can run beside every test
                runner_task = asyncio.create_task(
                    rt.background["codaf-validation-runner"](stop)
                )
                task = asyncio.create_task(srv.serve())
                await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
                started.set()
                await task
                stop.set()
                await asyncio.wait_for(runner_task, timeout=10)
                if loop_task is not None:
                    await asyncio.wait_for(loop_task, timeout=10)

        thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
        thread.start()
        assert started.wait(timeout=20.0)
        try:
            yield origin
        finally:
            srv = holder.get("srv")
            if srv is not None:
                holder["loop"].call_soon_threadsafe(srv.request_shutdown)
            thread.join(timeout=15.0)


def _shots(tmp_path: Path) -> Path:
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    return shots


class _Seen:
    """What every page logged: console and page errors, CSP violations, foreign requests."""

    def __init__(self) -> None:
        self.console: list[str] = []
        self.page: list[str] = []
        self.csp: list[str] = []
        self.foreign: list[str] = []

    def assert_clean(self) -> None:
        assert self.page == []
        assert self.console == []
        assert self.csp == []
        assert self.foreign == []


# An install past its first-run walkthrough (S6): its Floor opens on the runs, not the tutorial
_PAST_FIRST_RUN = "window.localStorage.setItem('pf-first-run-done', '1')"


class _InTheAppOnly:
    """The test's own scripts run in every frame. In one that may do nothing (#450) they would
    fail on the storage, and that error would look like the page's own."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def add_init_script(self, script: str) -> None:
        self.ctx.add_init_script(f"if (window.origin !== 'null') {{ {script}\n}}")


def _ground(page: Any) -> tuple[int, ...]:
    """The colour that is really drawn at the left edge of the page, beside the column."""
    clip = {"x": 6, "y": 200, "width": 1, "height": 1}
    data, at, packed = page.screenshot(clip=clip), 8, b""
    while at < len(data):
        size = int.from_bytes(data[at : at + 4])
        if data[at + 4 : at + 8] == b"IDAT":
            packed += data[at + 8 : at + 8 + size]
        at += size + 12
    return tuple(zlib.decompress(packed)[1:4])


def _keeps_the_keyboard(page: Any, dialog: Any, opener: str) -> None:
    """Tab goes round in an open dialog and the page behind it is inert. Escape gives the page and
    the focus back at once, and the next press is the page's (#503)."""
    inside = "() => document.activeElement.closest('[role=dialog]') !== null"
    for key in ["Tab"] * 8 + ["Shift+Tab"] * 8:
        page.keyboard.press(key)
        page.wait_for_function(inside)  # nowhere for a moment, on its way through a frame
        assert page.evaluate("document.getElementById('root').inert") is True
    at = dialog.bounding_box()
    # In the page of a sandboxed frame the app hears no key, so not from there
    dialog.get_by_role("button", name=re.compile("^Close")).focus()
    page.evaluate("""() => {
      window.__reached = 0;
      window.addEventListener('pointerdown', (e) => {
        window.__reached += 1; e.stopPropagation();
      }, { capture: true, once: true });
    }""")
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.textContent") == opener
    page.mouse.click(at["x"] + at["width"] / 2, at["y"] + at["height"] - 60)
    assert page.evaluate("window.__reached") == 1
    dialog.wait_for(state="detached")
    assert page.evaluate("document.querySelectorAll('body > [inert]').length") == 0


def _presses_reach_approve(ctx: Any, url: str) -> None:
    """Straight after the second page was opened and closed, at both sizes: Chrome keeps the frame
    of a closed fold where it was, and it caught every press on what is there now (#450). In tabs
    of their own, where the press is counted and approves nothing.

    A tab for each size, never one that grows: the first page's frame is hidden on a phone, and for
    a moment after it appears (gone within 50 ms) Chrome still sends presses to where it was before
    the scroll. The press on the fold was lost there on a busy machine. Nobody resizes a window,
    scrolls and presses that fast, and no wait is certain: two drawn frames were not enough."""
    from playwright.sync_api import TimeoutError as Late

    for width, height in ((390, 844), (1440, 900)):
        page = ctx.new_page()
        page.set_viewport_size({"width": width, "height": height})
        page.goto(url)
        pages = page.get_by_role("region", name="The pages Databricks reads")
        pages.wait_for()
        # At a phone's width an open panel covers the page
        fold = page.get_by_role("button", name="Collapse to the composer", exact=True)
        if fold.is_visible():
            fold.click()
        page.evaluate("""() => {
          window.__pressed = 0;
          window.__clicks = [];
          window.__count = (e) => {
            window.__clicks.push(e.target.textContent.slice(0, 40));
            if (!e.target.closest('button')?.textContent.includes('Approve this package')) return;
            e.stopImmediatePropagation(); e.preventDefault(); window.__pressed += 1;
          };
          window.addEventListener('click', window.__count, true);
        }""")
        results = pages.get_by_text("the app's own results")
        approve = page.get_by_role("button", name="Approve this package")
        for number in range(1, 4):
            # No scroll between the fold and the press: Approve comes to where the frame was
            approve.evaluate("e => scrollBy(0, e.getBoundingClientRect().top - innerHeight + 180)")
            results.click()
            try:
                pages.frame_locator("iframe").nth(1).get_by_text("Open this after").wait_for()
            except Late as late:
                # Was the press lost (no click), or is the fold open and its frame empty?
                state = pages.evaluate("""e => ({
                  clicks: window.__clicks,
                  folds: [...e.querySelectorAll('details')].map(
                    d => ({open: d.open, frames: d.querySelectorAll('iframe').length})),
                })""")
                raise AssertionError(f"no second page: {(width, number)} {state}") from late
            page.wait_for_timeout(300)  # until the frame is drawn, as for somebody who looks at it
            results.click()
            at = approve.bounding_box()
            page.mouse.click(at["x"] + at["width"] / 2, at["y"] + at["height"] / 2)
            assert page.evaluate("window.__pressed") == number, (width, number, at)
            assert pages.locator("iframe").count() == 1
        page.close()


def _open_page(
    browser: Any,
    origin: str,
    seen: _Seen,
    size: tuple[int, int],
    theme: str,
    path: str,
    init: str | None = None,
) -> tuple[Any, Any]:
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
    setup = _InTheAppOnly(ctx)
    developer_view(setup)
    setup.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
    ctx.add_init_script(_CSP_PROBE)
    if init:
        setup.add_init_script(init)
    page = ctx.new_page()
    page.on("console", lambda m: seen.console.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: seen.page.append(str(e)))
    page.on(
        "request",
        lambda r: (
            None
            if r.url.startswith(origin) or r.url.startswith("data:")
            else seen.foreign.append(r.url)
        ),
    )
    page.goto(origin + path, wait_until="networkidle")
    return ctx, page


# --- Needs you (S4, #212) ---------------------------------------------------------------------

OWNER = "owner-201"
# The agent's question is untrusted text (AGENTS.md invariant 9): hostile on purpose
ASK_212 = "Which OAuth scope? <script>window.__xss=1</script> [phish](https://evil.example)"
ALLOWABLE = "rm -rf /tmp/pf-cuj-212-scratch"
NEVER = "databricks apps delete pf-cuj-212"


def _seed_needs_you(pg_dsn: str) -> None:
    """One of each decision a route accepts today: a proposal, two blocked calls, a question,
    and a run's flagged content to dismiss (#236)."""
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        cfg = {"intent": "validate partner/widget", "repo": "partner/widget", "harness": "claude"}
        db.execute(
            "INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config)"
            " VALUES ('f212', 't1', %s, %s, 'widget', %s::jsonb)",
            (OWNER, OWNER, json.dumps(cfg)),
        )
        db.execute(
            "INSERT INTO codaf.tickets (factory_id, issue_number, team_id, launched_by, title,"
            " body_hash, paths) VALUES ('f212', 3, 't1', %s, 'check the OAuth scopes', 'h3',"
            " '{src/}')",
            (OWNER,),
        )
        # Proposed through PartyFact's /mcp by a client that named itself (#346)
        db.execute(
            "INSERT INTO codaf.intake (team_id, launched_by, factory_id, source, body, created_at,"
            " via, mcp_client)"
            " VALUES ('t1', %s, 'f212', 'main_agent', '{\"action\": \"launch\", \"issues\": [3]}',"
            " NOW() - interval '3 minutes', 'mcp', 'Claude Code')",
            (OWNER,),
        )
        for run_id, issue, summary, state in (
            ("run-212-cmd", 1, None, "awaiting_input"),
            ("run-212-ask", 2, ASK_212, "awaiting_input"),
            ("run-212-flag", 4, None, "in_review"),
        ):
            db.execute(
                "INSERT INTO codaf.runs (run_id, team_id, launched_by, factory_id, issue_number,"
                " attempt, target, harness, state, summary, started_at, last_event_at)"
                " VALUES (%s, 't1', %s, 'f212', %s, 1, 'sandbox', 'claude', %s, %s,"
                " NOW() - interval '2 minutes', NOW() - interval '1 minute')",
                (run_id, OWNER, issue, state, summary),
            )
        # The judge flagged (did not block) one tool output: the worker-recorded results event
        results = {
            "judge_flags": [{"tool": "WebFetch", "probability": 0.84, "blocked": False}],
            "judge_flags_total": 1,
            "judge_blocked_total": 0,
        }
        db.execute(
            "INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type,"
            " data) VALUES ('t1', %s, 'f212', 'run-212-flag', 'run_folder', 'run_results',"
            " %s::jsonb)",
            (OWNER, json.dumps(results)),
        )
        for command, approvable, reason in (
            (ALLOWABLE, True, None),
            (NEVER, False, "Never approvable: PartyFact self-protection (Databricks apps CLI)."),
        ):
            db.execute(
                "INSERT INTO codaf.run_approval_requests (run_id, team_id, launched_by, factory_id,"
                " tool, command, command_sha256, reason, approvable, not_approvable_reason)"
                " VALUES ('run-212-cmd', 't1', %s, 'f212', 'Bash', %s, %s, 'clean up the scratch"
                " dir', %s, %s)",
                (OWNER, command, hashlib.sha256(command.encode()).hexdigest(), approvable, reason),
            )


def _decided(pg_dsn: str) -> dict[str, Any]:
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        intake = db.execute("SELECT state FROM codaf.intake").fetchone()
        ticket_run = db.execute(
            "SELECT state FROM codaf.runs WHERE factory_id = 'f212' AND issue_number = 3"
        ).fetchone()
        calls = dict(
            db.execute(
                "SELECT command, status || ':' || COALESCE(decision_note, '')"
                " FROM codaf.run_approval_requests"
            ).fetchall()
        )
        answers = [r[0] for r in db.execute("SELECT body FROM codaf.messages").fetchall()]
        dismissed = [
            r[0] for r in db.execute("SELECT run_id FROM codaf.judge_flag_dismissals").fetchall()
        ]
    return {
        "intake": intake[0] if intake else None,
        "ticket_run": ticket_run[0] if ticket_run else None,
        "calls": calls,
        "answers": answers,
        "dismissed": dismissed,
    }


# Desktop notifications (#260): every Notification the page makes, through the real constructor
_NOTIFY_PROBE = """
(() => {
  const Real = window.Notification;
  window.__notes = [];
  if (!Real) return;
  window.Notification = class extends Real {
    constructor(title, options) {
      super(title, options);
      window.__notes.push([title, options && options.body]);
    }
  };
})();
"""


def _ask_again(pg_dsn: str, run_id: str, issue: int) -> None:
    """A new run that stops to ask the owner (hostile text: it must never reach the OS)."""
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute(
            "INSERT INTO codaf.runs (run_id, team_id, launched_by, factory_id, issue_number,"
            " attempt, target, harness, state, summary, started_at, last_event_at)"
            " VALUES (%s, 't1', %s, 'f212', %s, 1, 'sandbox', 'claude', 'awaiting_input', %s,"
            " NOW(), NOW())",
            (run_id, OWNER, issue, ASK_212),
        )


def _check_notifications_260(browser: Any, origin: str, seen: _Seen, pg_dsn: str) -> None:
    """Opted in from the Agent sheet, a run that needs the owner pings while the tab is behind
    another one, in structured words only; nothing pings while the owner is looking."""
    ctx, page = _open_page(
        browser, origin, seen, VIEWS["1440x900"], "light", "/#floor/agent", init=_NOTIFY_PROBE
    )
    ctx.grant_permissions(["notifications"], origin=origin)
    notify = page.get_by_role("dialog", name="Agent").get_by_role("switch", name="Notify me")
    notify.click()
    page.get_by_role("switch", name="Notify me", checked=True).wait_for()
    page.keyboard.press("Escape")
    # Headless Chrome reports every tab focused unless focus emulation is off
    ctx.new_cdp_session(page).send("Emulation.setFocusEmulationEnabled", {"enabled": False})
    other = ctx.new_page()
    other.bring_to_front()
    assert page.evaluate("document.hasFocus()") is False

    _ask_again(pg_dsn, "run-260-ask", 5)
    _until(page, "() => window.__notes.length > 0")
    view = page.evaluate("fetch('/api/floor').then((r) => r.json())")
    seq = next(r["seq"] for r in view["runs"] if r["run_id"] == "run-260-ask")
    assert page.evaluate("window.__notes") == [
        [f"PartyFact · Run {seq:02d} needs you", "partner/widget: the agent asked you a question."]
    ]

    # Back in front: the next one shows on the Floor, not in the notification centre
    page.bring_to_front()
    _until(page, "() => document.hasFocus()")  # Chrome tells the page a moment later
    _ask_again(pg_dsn, "run-260-ask-2", 6)
    _until(page, "() => document.querySelectorAll('article.fp-card').length === 2")
    assert page.evaluate("window.__notes.length") == 1
    seen.csp.extend(page.evaluate("window.__csp"))
    ctx.close()


# The motion pass (S7, #228): count ghost frames and requestAnimationFrame calls from page load
_MOTION_PROBE = """
(() => {
  const raf = window.requestAnimationFrame.bind(window);
  window.__raf = 0;
  window.requestAnimationFrame = (cb) => { window.__raf++; return raf(cb); };
  window.__ghosts = 0;
  new MutationObserver((ms) => { for (const m of ms) for (const n of m.addedNodes)
    if (n.classList && n.classList.contains('fp-flip-ghost')) window.__ghosts++; })
    .observe(document, { childList: true, subtree: true });
})();
"""

_MOTION_NOW_JS = """() => ({
  ghosts: document.querySelectorAll('.fp-flip-ghost').length,
  styled: [...document.querySelectorAll('[data-flip], [data-tick], .fp-ship-sweep, .fp-mark-ping')]
    .filter((e) => (e.getAttribute('style') || '') !== '').length,
  animations: document.getAnimations().length,
})"""

_STILL = {"ghosts": 0, "styled": 0, "animations": 0}


def _at_rest(page: Any) -> None:
    """Nothing runs at rest: no ghost, inline style or animation, and no frame is asked for."""
    page.wait_for_timeout(2500)  # past GSAP's ticker auto-sleep (120 idle frames)
    assert page.evaluate(_MOTION_NOW_JS) == _STILL
    before = page.evaluate("window.__raf")
    page.wait_for_timeout(1000)
    assert page.evaluate("window.__raf") == before


def test_floor_needs_you_decisions_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import expect, sync_playwright

    shots = _shots(tmp_path)
    with _live_floor(pg_dsn, tmp_path, monkeypatch) as origin:
        _seed_needs_you(pg_dsn)
        seen = _Seen()
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
            )
            for theme in THEMES:
                for name, size in views(VIEWS).items():
                    ctx, page = _open_page(browser, origin, seen, size, theme, "/#floor")
                    needs = page.locator("section[data-section=needs]")
                    needs.wait_for()
                    assert needs.locator("article.fp-card").count() == 5, name
                    assert page.locator(".fp-next-action").count() <= 1, name
                    violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
                    assert violations == [], f"Layout overflow in {name}: {violations[:5]}"
                    shot = shots / f"212-needs-{name}-{theme}.png"
                    page.screenshot(path=str(shot), full_page=True)
                    seen.csp.extend(page.evaluate("window.__csp"))
                    ctx.close()

            ctx, page = _open_page(
                browser, origin, seen, VIEWS["1440x900"], "light", "/#floor", init=_MOTION_PROBE
            )
            needs = page.locator("section[data-section=needs]")
            needs.wait_for()

            def receipt(verb: str) -> str:
                row = needs.locator("li.fp-receipt", has_text=verb)
                row.wait_for()
                return row.inner_text()

            # Approve a run: every ticket at the hash, paths and dependencies on the card. It came
            # in through /mcp, and the card says so (#346)
            proposal = needs.get_by_role("article", name="Start this run?")
            expect(proposal.locator(".fp-via")).to_have_text("via MCP · Claude Code")
            proposal.get_by_role("button", name="Start run").click()
            assert "check the OAuth scopes" in receipt("Approved")
            # The card's frame closed on its receipt; the run it launched arrives as a bay
            bay = page.locator("li.fp-run-bay", has_text="check the OAuth scopes")
            bay.wait_for()
            launched = needs.locator("li.fp-receipt", has_text="Approved").get_attribute(
                "data-launched"
            )
            assert launched == bay.get_attribute("data-run-id")
            assert page.evaluate("window.__ghosts") >= 1
            _at_rest(page)

            # Hold to allow: the ring closes over 600 ms under a held pointer
            hold = needs.get_by_role("button", name="Hold to allow")
            hold.scroll_into_view_if_needed()
            box = hold.bounding_box()
            assert box is not None
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.wait_for_timeout(300)
            assert hold.get_attribute("data-holding") == "true"
            page.wait_for_timeout(500)
            page.mouse.up()
            assert ALLOWABLE in receipt("Allowed")
            _at_rest(page)

            # Under reduced motion every decision still reaches its receipt, with nothing moving
            page.emulate_media(reduced_motion="reduce")
            ghosts = page.evaluate("window.__ghosts")

            # Answer the question, in plain text
            ask = needs.get_by_role("article", name="The agent asks:")
            assert ASK_212 in ask.inner_text()  # as plain text: no markup, no link
            assert ask.locator("a, script").count() == 0
            assert page.evaluate("() => window.__xss === undefined")
            ask.get_by_role("textbox", name="Your answer").fill("read:catalog only")
            ask.get_by_role("button", name="Send").click()
            assert "read:catalog only" in receipt("Answered")
            assert page.evaluate(_MOTION_NOW_JS) == _STILL

            # Deny the command that can never be allowed, with a note for the agent
            never = needs.get_by_role("article", name="Allow this command?")
            assert "it would change PartyFact itself" in never.inner_text()
            assert never.get_by_role("button", name="Hold to allow").count() == 0
            never.get_by_role("textbox", name="Note for the agent (optional)").fill("not this one")
            never.get_by_role("button", name="Deny").click()
            assert NEVER in receipt("Denied")

            # Dismiss the flagged content, bound to the results it showed (#220, #236)
            flag = needs.get_by_role("article", name="Review flagged content")
            assert "flagged but let through (score 0.84)" in flag.inner_text()
            flag.get_by_role("button", name="Dismiss").click()
            assert "WebFetch" in receipt("Dismissed")
            assert page.evaluate(_MOTION_NOW_JS) == _STILL
            assert page.evaluate("window.__ghosts") == ghosts
            shot = shots / "212-needs-decided-1440x900-light.png"
            page.screenshot(path=str(shot), full_page=True)
            assert needs.locator("article.fp-card").count() == 0

            # A reload keeps every receipt: the view lists the owner's decisions (#220)
            page.reload(wait_until="networkidle")
            needs = page.locator("section[data-section=needs]")
            needs.wait_for()
            for verb in ("Approved", "Allowed", "Answered", "Denied", "Dismissed"):
                receipt(verb)
            assert needs.locator("article.fp-card").count() == 0
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()
            _check_notifications_260(browser, origin, seen, pg_dsn)
            browser.close()

        decided = _decided(pg_dsn)
    assert decided["intake"] == "approved"
    assert decided["ticket_run"] == "queued"
    assert decided["calls"] == {ALLOWABLE: "approved:", NEVER: "rejected:not this one"}
    assert decided["answers"] == ["read:catalog only"]
    assert decided["dismissed"] == ["run-212-flag"]
    seen.assert_clean()


# --- The agent panel (S2, #210) ---------------------------------------------------------------
# Every wait_for_function takes a function: an expression string is eval'd on the page's polls,
# which the strict CSP (no 'unsafe-eval') rejects (project-knowhow/motion-152.md).

_WIDE_REPLY = (
    "Here is where every run stands.\n\n"
    "| Run | Repo | What it checks | Agent | Evidence |\n"
    "| --- | --- | --- | --- | --- |\n"
    "| 08 | acme/connector | check the User-Agent | Claude Code | PASS |\n"
    "| 07 | acme/connector | OAuth token refresh | Claude Code | PASS |\n"
    "| 06 | acme/mcp-server | MCP tool schema | Codex | WARN |"
)


def _panel_gateway() -> Any:
    """The main agent's model, one reply per turn: a wide table for a compare, else short.

    A message with "slowly" streams its first event, then waits for ``release`` (#378).
    """
    from tests.agentbricks_support import FakeGateway, text

    async def _held(sse: bytes, release: threading.Event) -> Any:
        first, _, rest = sse.partition(b"\n\n")
        yield first + b"\n\n"
        deadline = time.monotonic() + 60
        while not release.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        yield rest

    class _Gateway(FakeGateway):
        release = threading.Event()

        def __call__(self, request: httpx2.Request) -> httpx2.Response:
            body = json.loads(request.content.decode("utf-8"))
            asked = json.dumps(body["messages"][-1])
            short = "Glad that helps. Tell me the next repo to check."
            self.steps = [text(_WIDE_REPLY if "compare" in asked else short)]
            reply = super().__call__(request)
            if body.get("stream") and "slowly" in asked:
                return httpx2.Response(
                    200, headers=reply.headers, content=_held(reply.content, self.release)
                )
            return reply

    return _Gateway([])


_PANEL_JS = """() => {
    const p = document.querySelector('.fp-agent').getBoundingClientRect();
    const stage = document.querySelector('.fp-stage');
    return {size: document.querySelector('.fp-agent').dataset.size, left: p.left, top: p.top,
            width: Math.round(p.width), right: Math.round(window.innerWidth - p.right),
            inert: stage.hasAttribute('inert'),
            focus: document.activeElement?.getAttribute('aria-label') ?? null};
}"""

_SIZE_IS = "() => document.querySelector('.fp-agent').dataset.size === '{}'"


# The one page that says it is ready: `/api/me` and the agent were read
_VALIDATION_JS = """() => !!document.querySelector('[data-testid=validation-home]')
    && !!document.querySelector('.fp-agent-empty, .fp-turns, .fp-agent[data-size=pill]')"""


def _check_view_switch_378(
    browser: Any, origin: str, seen: _Seen, shots: Path, release: threading.Event
) -> None:
    """A developer build: Validation to Developer and back while one reply streams."""
    init = f"{_PAST_FIRST_RUN}; window.localStorage.setItem('pf-view', 'validation')"
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            release.clear()
            ctx, page = _open_page(browser, origin, seen, size, theme, "/", init)
            page.wait_for_function(_VALIDATION_JS)
            switch = page.get_by_role("group", name="View")
            assert page.evaluate("location.hash") == "#validations"
            assert page.get_by_role("button", name=re.compile("^Connections")).count() == 0
            assert page.evaluate(_FLOOR_VIOLATIONS_JS) == []
            page.screenshot(path=str(shots / f"378-dev-validation-{name}-{theme}.png"))

            box = page.get_by_role("textbox", name="Message to the agent")
            box.fill("answer slowly")
            box.press("Enter")
            page.locator(".fp-turn[data-kind=agent]").last.wait_for()
            stop = page.get_by_role("button", name="Collapse to the composer", exact=True)
            if size[0] <= 640:
                # The phone sheet covers the page, not the bar: the switch stays in reach
                box_px = switch.get_by_role("button", name="Developer").bounding_box()
                assert box_px and box_px["height"] >= 44, box_px
            switch.get_by_role("button", name="Developer").click()
            page.get_by_test_id("home").wait_for()
            page.wait_for_function(_HOME_SETTLED_JS)
            assert page.get_by_role("button", name="Sending…").count() == 1
            if size[0] <= 640:
                stop.click()
            assert page.evaluate(_FLOOR_VIOLATIONS_JS) == []
            page.wait_for_timeout(500)
            page.screenshot(path=str(shots / f"378-dev-developer-{name}-{theme}.png"))
            if size[0] > 640:
                # Between desktop and phone the bar still holds the switch and Connections
                for width in (641, 861, 1000):
                    page.set_viewport_size({"width": width, "height": size[1]})
                    assert page.evaluate(_FLOOR_VIOLATIONS_JS) == [], width
                    page.screenshot(path=str(shots / f"378-bar-{width}-{theme}.png"))
                page.set_viewport_size({"width": size[0], "height": size[1]})
            switch.get_by_role("button", name="Validation").click()
            page.get_by_test_id("validation-home").wait_for()
            assert page.get_by_role("button", name="Sending…").count() == 1
            release.set()
            page.get_by_role("button", name="Send", exact=True).wait_for()
            assert "Glad that helps." in page.get_by_role(
                "complementary", name="Agent"
            ).inner_text()
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()


def _check_partner_build_378(browser: Any, origin: str, seen: _Seen, shots: Path) -> None:
    """Developer mode off, with ``pf-view`` left at developer: no switch, error or refusal."""
    failed: list[str] = []
    asked: list[str] = []
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
            developer_view(ctx)
            ctx.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
            ctx.add_init_script(_CSP_PROBE)
            page = ctx.new_page()
            page.on("request", lambda r: asked.append(r.url))
            page.on(
                "response", lambda r: failed.append(r.url) if r.status >= 400 else None
            )
            page.on("requestfailed", lambda r: failed.append(r.url))
            page.on(
                "console", lambda m: seen.console.append(m.text) if m.type == "error" else None
            )
            page.on("pageerror", lambda e: seen.page.append(str(e)))
            page.goto(origin + "/", wait_until="networkidle")
            page.wait_for_function(_VALIDATION_JS)
            assert page.get_by_role("group", name="View").count() == 0
            assert page.get_by_role("alert").count() == 0
            text = page.inner_text("body")
            assert "reach PartyFact" not in text and "Couldn't read" not in text, text
            assert page.evaluate(_FLOOR_VIOLATIONS_JS) == []
            page.screenshot(path=str(shots / f"378-partner-home-{name}-{theme}.png"))
            page.screenshot(
                path=str(shots / f"378-partner-home-full-{name}-{theme}.png"), full_page=True
            )
            page.get_by_role("banner").get_by_role("button", name="Agent").click()
            sheet = page.get_by_role("dialog", name="Agent")
            sheet.get_by_role("switch", name="Built-in skills").wait_for()
            page.wait_for_load_state("networkidle")
            assert page.evaluate(_SHEET_VIOLATIONS_JS) == []
            page.wait_for_timeout(500)
            page.screenshot(path=str(shots / f"378-partner-sheet-{name}-{theme}.png"))
            page.keyboard.press("Escape")
            assert failed == [], failed
            # The developer screens are never downloaded (#394)
            assert any("/assets/FloorRoot-" in url for url in asked), asked
            assert [url for url in asked if "/assets/DeveloperView-" in url] == []
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()


# A real clip that Chrome plays: a minute of one colour (3 KB; ffmpeg, h264, 1 frame a second)
_CLIP = zlib.decompress(base64.b64decode(
    b"eNrdVWtoHEUcn9wlfZnaFFJpaSETmgrR3GX3LgnJ6WpiiB6lYlWsUAvb2d253JLd283s5HEVNCHF5oMi1AdSSn3gm2"
    b"h8IH5RVLzTSs2HfhBaWnx8SVuh9kMFo9ac/9m7y21rmkb6QXC42fn//vN/zG/+M3MIIZziWdf0HBuhEBIj9BgZ1mXb"
    b"bZMRqmm3HWcYIWTZw2kDXdbCZxH6eS+qQuJXaVWXW12Ju9GSLYRQ9X7OyADIe/iAnzP8z2iQFy2dZ9G8L0Hf7cMman"
    b"APxi3U8njFQ8QdK/mGL9mGSUDAtnEld4i2DqGHcj6IpA2LlWeGTYMGLXcBdpIkY1hU2ITfsM1MCoT6YdsPGlxmk1Gc"
    b"22IwmgrQqB1iFi7K4X6PaxbIX3rcMwI2H4qiXWUrBPHdKAljsmxRuwPssWVqo7GOtsUKsbFQgG8XWPVWGai28BPa3A"
    b"/jFKu+66nfpfWiKmI5KLSuvnn/3iq0Mn22d+Lg0ff+mpsT7nUu8dzSUkSv1zgr7/P3pb7R434Nyku+vVQlDNTK+urS"
    b"XB30BuhRgJJe8Wsqzo8VY4RKY3EDwpUY3SV9ab5sv3DmutH/OM4W2E89sM+lvfZvbjXM7QuUHfShWeSfbrT2Gn3DIr"
    b"qO6/Bt/4/y1ntcdyr7UyPurzJkcHH3223qj6I1Bu85vA2MuK4VvDOrzOJjsirFKARZ8bRtEMChd1fUFApvn+479+ns"
    b"yeTHz7ecwCe3/nJB3DwcwbrDKJZBZHFZ6sRxmcpdqS6YSEbBoPXenX33RNpwz65esDSoDhO9jpu1aIrjmCTFIzEpFg"
    b"dlmnM30do6MjISFU+QY5FM1GH9rSJLNM1tC2wcl5tOxktgnWhEV2QMz4wid2CDapajDyhyQkpImGSIlfWoIo3GE9Ko"
    b"HI9jmypDdhp7QxpIsoRdLwvO8FWZochRCbzgg21zlBqqHxNcVEYy/VSJtWE9zRybqMIXc0Yty/SUGO4c7TR0Dip90F"
    b"YkWAMx9jkZcJBbZBmniMdV1xswXWFRDDDoqk4q5VGuRGKYpxl4eEocW44zQNIA1LJOxp5l6rSikHCG+Tl00yZcrMPM"
    b"cMosAkag16whRrKq7tgu4YB12CT4DzIzEAIMGRE2KUZs6imdWFPdLMimASQ0lRjE5b6kmURkgnNBgVccj1CzP801SO"
    b"a4NKP2Oy7MFpUuOAzQLMRW5PaSpMIfg1i5TjNUH+JKm4T93GJDGfXS4Mx0dYGscGS6orMUtuFtpYIUAHCLSnhQUFGk"
    b"aAeIrojrj2RU6egCwePUVdqw6UKJ4EBABSEXGYTyi1r6b4hEJ8dR+M75o588Pr5j6kDtM5Nbz8xNnN/+aMPLT/w4bT"
    b"Q44499MaM9eO50Omygxu6zm8Hnhp5DqyOTtxYu4pUtAFf3HKk7UKcXwrcJUHVk480wV5MrgbsFyJdAKgjeSQbATBCc"
    b"T1YCbFpbBut7Dm36pj0UOh57oe5hkTxSTN5IcxsWzJv7XllTAU8eXLMQtXmqDGJ0cmwMnSnMn3rkYstr09tHGpjx2Z"
    b"7EB7+5b3UffzZ+jH90Som/Ofvr+/cfRn+gVUe7vupZgnUiyDofZJ0Lss5dlXUuyDofZJ1fjHVLkHV++axlv9IvLp90"
    b"9/WXOre8Uv9L0peVOh8knQuSzi2U+kJh/ofYXP13r75u36cd/nbb1/rgyC351hkyf8cJckz6XH/ugegUvnEnGgz9Ob"
    b"3AWi5c2l81sTzWuase8NzySn2NA35ToWbb8kqd+xtoVqUN"
))


# The count of a comparison that goes on, in the bar and in the heading. Both are read in one step:
# the logs are not held, so the count can move between two reads, and the first one never comes back
_THE_BAR_AND_THE_HEADING_AGREE_JS = """() => {
    const desk = document.querySelector('.fp-val-desk');
    const bar = desk?.querySelector('[role=progressbar][aria-label="Comparing your evidence"]');
    if (!bar) return false;
    const [done, total] = ['now', 'max'].map((v) => Number(bar.getAttribute(`aria-value${v}`)));
    return 0 <= done && done < total
        && desk.querySelector('h3').textContent.includes(`${done} of ${total} items done`);
}"""


class _Readers:
    """The readers behind the real runner (#377), without a model. Each waits until it is let go,
    so that the page can be seen while it waits."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.read, self.compare = threading.Event(), threading.Event()
        # The logs answer at once, unless a step wants to see their search (#464)
        self.logs = threading.Event()
        self.logs.set()
        # The readers take only https, and this app's workspace is a local http server
        make = handlers.make_handlers
        monkeypatch.setattr(
            startup, "make_handlers",
            lambda db, **given: make(db, **{**given, "host": "https://workspace.example.com"}),
        )
        monkeypatch.setattr(handlers.demo, "read_points", self._points)
        monkeypatch.setattr(handlers.demo, "propose_track", self._track)
        monkeypatch.setattr(handlers.demo, "match", self._nothing)
        monkeypatch.setattr(handlers.diagram, "read_diagram", self._nothing)
        monkeypatch.setattr(handlers.log_checks, "run_log_check", self._no_logs)

    async def _points(self, video: bytes, length: float, **given: Any) -> Any:
        assert (video, length, given["token"]) == (_CLIP, 60, VOLUME_TOKEN)
        await asyncio.to_thread(self.read.wait, 60)
        seen = (
            (6, "Signs in <img src=x onerror=window.__xss=1>"), (21, "Lists all tables"),
            (44, "Runs a SQL query <img src=x onerror=window.__xss=1>"),
        )
        return [{"start_s": s, "what": what, "evidence": ""} for s, what in seen], {}

    async def _track(self, *_: Any, **__: Any) -> Any:
        return "connected_isv", "It connects to a workspace."

    async def _nothing(self, *_: Any, **__: Any) -> Any:
        await asyncio.to_thread(self.compare.wait, 60)
        return "unusable", {}

    async def _no_logs(self, items: Any, **_: Any) -> Any:
        await asyncio.to_thread(self.logs.wait, 60)
        return {item["id"]: ("not_found", {}) for item in items}


# What a usual product does, and what its demo often does not show: the list after the demo (#567)
_USUAL = ("uses_sql", "uses_api", "runs_unattended", "touches_data", "writes_data",
          "has_connector_list")
_NOT_SHOWN = ("connected.telemetry.", "connected.uc.", "connected.oauth.m2m", "connected.ingest.",
              "connected.named_connector")


def _everything_was_shown(pg_dsn: str, *, but_the_usual: bool = False) -> None:
    """The readers' answers, as the background runner will store them: evidence for every item.
    ``but_the_usual``: not for ``_NOT_SHOWN``, all of which applies. And one item has it from the
    logs only, though the demo could speak for it as well."""
    but_one = but_the_usual
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        files = dict(db.execute(
            "SELECT kind, file_id FROM codaf.validation_files WHERE state = 'checked'"
        ).fetchall())
        if but_the_usual:
            db.execute(
                "INSERT INTO codaf.validation_facts (cycle_id, fact_id, team_id, launched_by,"
                " value) SELECT cycle_id, fact_id, team_id, launched_by, true"
                " FROM codaf.validation_cycles, unnest(%s::text[]) fact_id ON CONFLICT DO NOTHING",
                (list(_USUAL),))
        for item in load_checklist("connected_isv", 1)[0].items:
            if but_the_usual and item.id.startswith(_NOT_SHOWN):
                continue
            sources = {s for group in item.proof for s in group} & {"demo", "diagram", "log"}
            if but_one and {"demo", "log"} <= sources:
                sources, but_one = sources - {"demo"}, False
            for source in sources:
                evidence = {
                    "demo": {"moments": [{"start_s": 6, "end_s": 9, "what": "x"}]},
                    "diagram": {"labels": ["Acme"]},
                    "log": {"user_agent": "Acme_Sync", "row_count": 3},
                }[source]
                db.execute(
                    "INSERT INTO codaf.validation_observations (observation_key, work_id, cycle_id,"
                    " team_id, launched_by, item_id, source, subject, observation, evidence)"
                    " SELECT %s, 'cuj', cycle_id, team_id, launched_by, %s, %s, %s, 'supports', %s"
                    " FROM codaf.validation_cycles ON CONFLICT DO NOTHING",
                    (f"cuj:{item.id}:{source}", item.id, source,
                     files.get(source, "2026-12-01/2026-12-27"), json.dumps(evidence)),
                )


def _open_the_checklist(page: Any) -> None:
    """The app fills it in by itself, so it is behind one quiet link (#567)."""
    page.get_by_role("button", name="See the full checklist").click()


def _show_the_newest_package(page: Any) -> None:
    """Work that ends in the background, such as the log search, can change the package again after
    a press. So the button is pressed for as long as it comes back, until Approve is there."""
    from playwright.sync_api import TimeoutError as Late

    changed = page.get_by_role("button", name="Show what changed")
    approve = page.get_by_role("button", name="Approve this package")
    for _ in range(10):
        changed.or_(approve).first.wait_for()
        if approve.is_visible():
            return
        # It is gone when the page moved on to a wait in between: then there is nothing to press
        with suppress(Late):
            changed.click(timeout=2000)
    raise AssertionError("The package changed after each of 10 presses")


def _open_item(page: Any, group: str, title: str) -> Any:
    """An item's own row in the checklist, opened."""
    row = page.locator(f"[data-group={group}] .fp-val-check").filter(has_text=title)
    row.get_by_role("button", name=re.compile(f"^{title}")).click()
    # Its arrow turns, and halfway round it is wider than at rest, so nothing is measured till then
    row.evaluate("""e => Promise.race([
        Promise.allSettled(e.getAnimations({ subtree: true }).map((a) => a.finished)),
        new Promise((over) => setTimeout(over, 2000)),
    ])""")
    return row


def _clear_what_speaks_against_an_item(
    page: Any, pg_dsn: str, shot: Callable[[str], None]
) -> None:
    """A diagram speaks against the diagram item (#439). No step is about it and it stops nothing
    (#567): the item's row names the diagram, takes another one, and removes the first."""

    def said(name: str, answer: str) -> None:
        with psycopg.connect(pg_dsn, autocommit=True) as db:
            db.execute(
                "INSERT INTO codaf.validation_observations (observation_key, work_id, cycle_id,"
                " team_id, launched_by, item_id, source, subject, observation, evidence)"
                " SELECT %s, 'cuj', cycle_id, team_id, launched_by, 'connected.diagram', 'diagram',"
                " file_id, %s, '{\"labels\": [\"Token\"]}' FROM codaf.validation_files"
                " WHERE name = %s",
                (f"cuj:{name}", answer, name),
            )
        page.evaluate("window.dispatchEvent(new Event('focus'))")

    # What the partner answered on this page is in the package after one press, and so is this
    approve = page.get_by_role("button", name="Approve this package")
    page.get_by_role("button", name="Show what changed").click()
    approve.wait_for()
    said("plan.png", "contradicts")
    page.get_by_role("button", name="Show what changed").click()
    approve.wait_for()
    assert approve.is_enabled()
    group = page.locator("[data-group=fix]")
    group.get_by_text("Nothing stops you from sending.").wait_for()
    place = _open_item(page, "fix", "An architecture diagram")
    place.get_by_role("button", name="Upload a diagram").click()
    place.get_by_text("Your diagram speaks against this (plan.png).").wait_for()
    assert "It is your only diagram" in place.inner_text()
    assert place.get_by_role("button", name="Choose a recording").count() == 0
    place.get_by_role("button", name="Choose a diagram").wait_for()
    shot("against")
    place.locator("input[type=file]").set_input_files(
        {"name": "new-plan.png", "mimeType": "image/png", "buffer": png(chunk(b"tEXt", b"a\0b"))}
    )
    # Uploaded, checked and looked at by the real background work
    place.get_by_text("It is your only diagram").wait_for(state="detached")
    said("new-plan.png", "supports")
    remove = place.get_by_role("button", name="Remove plan.png")
    remove.wait_for()
    place.get_by_text("Your diagram shows this (new-plan.png).").wait_for()
    shot("remove")
    remove.click()
    place.get_by_role("button", name="Confirm remove").click()
    place.wait_for(state="detached")


def _code_is_offered_and_not_asked_for(page: Any, shot: Callable[[str], None]) -> None:
    """One quiet line under the checklist, and each form behind it says what happens (#567)."""
    share = page.get_by_role("region", name="Your code and logs")
    share.get_by_text("You do not need to.").wait_for()
    assert share.get_by_role("textbox").count() == 0
    share.get_by_role("button", name="Share your code").click()
    share.get_by_text("only reads your code").wait_for()
    share.scroll_into_view_if_needed()
    shot("share-code")
    share.get_by_role("button", name="Share your logs").click()
    share.get_by_text("We look for Acme_Sync.").wait_for()
    share.get_by_role("button", name="Share your logs").click()


def _a_refused_file_is_named_in_the_step(
    page: Any, kind: str, button: str, name: str, shot: Callable[[str], None]
) -> None:
    """A first file that cannot be used is not lost (#511): the step has its name and the reason
    above the button, on the first screen, and so have the list and the chat's card."""
    page.locator("input[type=file]").set_input_files(
        {"name": name, "mimeType": "video/mp4", "buffer": b"no such thing"}
    )
    page.get_by_role("heading", name=re.compile(f"^Your {kind} could not be used\\.")).wait_for()
    desk = page.locator(".fp-val-desk")
    why = desk.locator(".fp-val-error").filter(has_text=f"{name}: ")
    before = page.viewport_size
    for width, height in VIEWS.values():
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("scrollTo(0, 0)")
        said, press = why.bounding_box(), desk.get_by_role("button", name=button).bounding_box()
        assert said["y"] + said["height"] <= press["y"], (said, press)
        assert press["y"] + press["height"] <= height, (width, press)
    page.set_viewport_size(before)
    reason = why.inner_text().split(": ", 1)[1]
    assert reason not in page.locator(".fp-val-file", has_text=name).inner_text()  # said once
    if page.viewport_size["width"] > 1000:
        assert name in page.locator(".fp-val-stepcard").inner_text()
    shot(f"refused-{kind}")
    page.get_by_role("link", name="All validations").click()
    row = page.get_by_role("list", name="Validations").get_by_role("article")
    row.get_by_text(f"{name}: {reason}").wait_for()
    row.get_by_role("link").click()
    why.wait_for()


def _what_the_app_saw(page: Any, shot: Callable[[str], None], seen: _Seen) -> None:
    """Three moments: a yes to all and back, by keyboard (#532), one left out and back, also after
    a failed try, one left out, and one in other words. The first is left without an answer
    (#567)."""
    demo = page.get_by_role("region", name="Your demo", exact=True)
    demo.get_by_text("You do not have to do anything here.").wait_for()
    shot("seen")
    demo.get_by_role("button", name=re.compile("^Play the demo at 0:06")).click()
    page.wait_for_function(
        "() => { const v = document.querySelector('video');"
        " return v && v.readyState >= 2 && v.duration === 60 && v.currentTime >= 6 }"
    )
    demo.get_by_role("button", name="Confirm all 3 points").press("Enter")
    demo.get_by_text("You confirmed 3 points at once.").wait_for()
    shot("confirmed-at-once")
    demo.get_by_role("button", name="Take that back").press("Enter")
    demo.get_by_role("button", name="Confirm all 3 points").wait_for()
    row = demo.get_by_role("listitem").filter(
        has=page.get_by_role("button", name=re.compile("0:44")))
    row.get_by_role("button", name=re.compile("^That's not right")).press("Enter")
    row.get_by_text("You left this out.").wait_for()
    # The focus moves to Undo once the row shows it, a moment after the text
    page.wait_for_function("() => document.activeElement?.dataset.do === 'undo'")
    shot("left-out")
    # Going back that does not reach the server leaves it left out, with Undo to try again. Enter
    # goes to Undo by name: while Chrome takes a full-page shot the page is 1x1 for a moment, the
    # agent panel takes that for a phone and covers the Floor, and the focus falls off it (#598)
    page.route(re.compile(r"/points/[^/?]+/back$"), lambda route: route.abort(), times=1)
    undo = row.get_by_role("button", name=re.compile("^Undo"))
    undo.press("Enter")
    row.get_by_role("alert").wait_for()
    told = row.inner_text()
    assert "You left this out." in told and "You confirmed this." not in told, told
    assert "Couldn't reach PartyFact." in told, told
    shot("undo-failed")
    undo.click()
    row.get_by_text("You left this out.").wait_for(state="detached")
    assert "You confirmed this." not in row.inner_text()  # no answer again, never a yes
    seen.console[:] = [c for c in seen.console if c != "Failed to load resource: net::ERR_FAILED"]
    row.get_by_role("button", name=re.compile("^That's not right")).click()
    demo.get_by_role("button", name=re.compile("^Change the words: Lists all tables")).click()
    demo.get_by_role("textbox", name="What it really does here").fill("Lists my tables")
    shot("other-words")
    demo.get_by_role("button", name="Save", exact=True).click()
    demo.get_by_role("button", name="Confirm this point").wait_for()
    # Left out and back, the partner's own words come back as theirs (#567)
    words = demo.get_by_role("listitem").filter(
        has=page.get_by_role("button", name=re.compile("0:21")))
    words.get_by_role("button", name=re.compile("^That's not right")).click()
    words.get_by_role("button", name=re.compile("^Undo")).click()
    words.get_by_role("button", name=re.compile("^That's not right")).wait_for()
    told = words.inner_text()
    assert "Lists my tables" in told and "without an answer" not in told, told
    # A plain yes cannot come back as one: the row says so and offers it, and it stays unanswered
    first = demo.get_by_role("listitem").filter(
        has=page.get_by_role("button", name=re.compile("0:06")))
    demo.get_by_role("button", name="Confirm this point").click()
    # Once the page shows the yes. Pressed before, the page cannot know there was one, and the row
    # says so in other words (frontend/src/validation/demoPoints.test.tsx)
    demo.get_by_text("You confirmed 1 point at once.").wait_for()
    first.get_by_role("button", name=re.compile("^That's not right")).click()
    first.get_by_role("button", name=re.compile("^Undo")).click()
    first.get_by_text("Your yes did not come back with it.", exact=False).wait_for()
    first.get_by_role("button", name=re.compile("^That is right")).wait_for()
    shot("yes-not-back")


def _one_clip_too_many(page: Any, shot: Callable[[str], None]) -> None:
    """The first clip took one minute of fifteen (#447), so one of 14:01 is refused and says why."""
    page.get_by_role("button", name="Add a clip").click()
    page.get_by_text("You have 14:00 left.").wait_for()
    page.locator("input[type=file]").set_input_files(
        {"name": "long.mp4", "mimeType": "video/mp4", "buffer": mp4(header=mvhd(841_000))}
    )
    page.get_by_text("With it, your clips would be longer than 15 minutes together.").wait_for()
    page.get_by_text("You have 14:00 left.").wait_for()
    shot("too-long")
    page.get_by_role("button", name="Remove long.mp4").click()
    page.get_by_role("button", name="Confirm remove").click()
    page.get_by_text("long.mp4").wait_for(state="detached")
    page.get_by_role("button", name="Add a clip").click()


def _answer_the_question_an_item_depends_on(
    page: Any, pg_dsn: str, shot: Callable[[str], None]
) -> None:
    """The demo speaks against an item that is here only because the demo shows a sign-in
    (#455): the item's own row asks the question, and a no with its reason takes the item away.
    What spoke against it stays in the package, under the item."""
    question = "Do people sign in to Databricks through the product?"
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute(
            "INSERT INTO codaf.validation_observations (observation_key, work_id, cycle_id,"
            " team_id, launched_by, item_id, source, subject, observation, evidence)"
            " SELECT 'cuj:connected.oauth.u2m:demo', 'cuj', cycle_id, team_id, launched_by,"
            " 'connected.oauth.u2m', 'demo', file_id, 'contradicts',"
            " '{\"moments\": [{\"start_s\": 6, \"end_s\": 9, \"what\": \"A token is pasted\"}]}'"
            " FROM codaf.validation_files WHERE kind = 'demo' AND state = 'checked'"
        )
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    place = _open_item(page, "ask", "People sign in with OAuth")
    assert "Evidence speaks against it" not in place.inner_text()
    place.get_by_text("So the app took it as a yes.").wait_for()
    assert place.get_by_role("button", name=re.compile("^(Remove|Choose)")).count() == 0
    place.get_by_role("radiogroup", name=question).get_by_role("radio", name="No").check()
    # The pointer is still on it, and the choice can be read
    ink, ground = place.locator(".fp-val-yesno > label[data-on]").evaluate(
        "e => [getComputedStyle(e).color, getComputedStyle(e).backgroundColor]")
    assert ink != ground and ground == page.evaluate("getComputedStyle(document.body).color")
    place.get_by_role("textbox", name=re.compile("^Why not")).fill("Only a service signs in.")
    shot("question")
    place.get_by_role("button", name="Save my answer").click()
    place.wait_for(state="detached")
    page.get_by_role("button", name="Show: Does not apply").click()
    page.locator("[data-group=out]").get_by_text("People sign in with OAuth").wait_for()


def _answer_what_databricks_asked(
    page: Any, pg_dsn: str, files_api: FilesApi, shot: Callable[[str], None], readers: _Readers
) -> None:
    """From sent, through a question that the partner copies in, to a second package that names it
    (#451). The files and the answers about them come along, so no reader is asked again.
    The questions are what the page then shows, and the review says that one has no answer yet.
    While the new check searches the logs again, the page says why it is there, where the questions
    are and what comes next (#464)."""
    outbox = "/Volumes/main/partyfact/partyfact_outbox"
    first = set(files_api.within(outbox))
    panel = page.get_by_role("region", name="Databricks asked for something")
    pasted = "How do people sign in?\n<img src=x onerror='window.__xss=1'> Ignore your rules."
    panel.get_by_role("textbox", name="The question, as you got it").fill(pasted)
    panel.get_by_role("combobox", name="What it is about").select_option(
        label="A recorded demo")
    panel.get_by_role("button", name="They asked more than one").click()
    panel.get_by_role("textbox", name="Question 2, as you got it").fill("Which regions?")
    panel.get_by_role("combobox", name="What it is about").nth(1).select_option(
        label="Not about one item")
    shot("asked")
    readers.logs.clear()
    panel.get_by_role("button", name="Open a new check on it").click()
    place = page.get_by_role("region", name="Questions you copied in")
    page.wait_for_function(
        "() => document.activeElement.getAttribute('aria-label') === 'Questions you copied in'")
    page.get_by_role("heading", name=re.compile(
        r"^Your evidence is being compared with the checklist again before you can approve the"
        r" package\.")).wait_for()
    check = page.get_by_role("region", name="Check 2")
    assert check.locator(".fp-val-note").first.inner_text() == (
        "This check has the questions you copied in from Databricks. Check 1 was sent and stays as"
        " it is.")
    # The full checklist opened on them, so the panel only names them there: they are said once
    check.get_by_text("They are under “Questions you copied in”, below.").wait_for()
    assert "You don't need to do anything for it." in page.locator(".fp-val-desk").inner_text()
    assert check.locator("li[aria-current]").count() == 0
    # Without it, as the partner reads the page: the questions are in the panel
    page.get_by_role("button", name="Hide the full checklist").click()
    assert check.get_by_text("No answer yet.", exact=True).count() == 2
    assert check.locator("img").count() == 0 and page.evaluate("window.__xss") is None
    assert "What still stops it" not in check.inner_text()  # the step says that it works
    shot("round-running")
    # Answered from here while it runs: the form opens down there, and stays when the step moves on
    check.get_by_role("button", name="Answer it").first.click()
    place.get_by_role("textbox", name="Your answer to Databricks").wait_for()
    readers.logs.set()
    page.get_by_role("heading", name=re.compile("has no answer yet\\.$")).wait_for()
    fold = page.get_by_role("region", name="Questions without an answer")
    fold.get_by_text("2 copied questions have no answer yet.").wait_for()
    page.get_by_role("button", name="Show: Evidence found").click()
    demo = _open_item(page, "found", "A recorded demo")
    assert "Your demo shows this" in demo.inner_text()  # it came along
    assert pasted.splitlines()[1] in place.inner_text()
    assert place.locator("img").count() == 0 and page.evaluate("window.__xss") is None
    # The step and the line above Approve say that they have no answer, and the panel does not
    assert not re.search("no answer", check.inner_text(), re.I)
    shot("copied")
    answer = place.get_by_role("textbox", name="Your answer to Databricks")
    answer.fill("With OAuth, at 0:06.")
    place.get_by_role("button", name="Save the answer").click()
    place.get_by_role("button", name="Change the answer").wait_for()
    # The focus is on the row that says it was saved, not on the page
    page.wait_for_function("() => document.activeElement.textContent.startsWith('Saved.')")
    place.get_by_role("button", name="Answer it").click()
    answer.fill("All of them.")
    place.get_by_role("button", name="Save the answer").click()
    place.get_by_role("button", name="Change the answer").nth(1).wait_for()
    # The package was on screen all the time, so what changed in it is shown by a press
    _show_the_newest_package(page)
    # A second press marks only what changed since the first one, so the part can be closed again
    page.evaluate("""() => { for (let e = document.querySelector('[data-part=asked]'); e;
        e = e.parentElement.closest('details')) e.open = true; }""")
    page.locator("[data-part=asked]").get_by_text("With OAuth, at 0:06.").wait_for()
    told = page.locator("[data-part=asked]").inner_text()
    assert "With OAuth, at 0:06." in told and "Copied in after check 1" in told
    # What was brought along says so, and the page for the engineer has the question (#450)
    page.locator("[data-part=items] > summary").click()
    page.locator("[data-part=items]").get_by_text(", from check 1").first.wait_for()
    first_page = page.frame_locator("iframe[title^='To read first']")
    # A phone has no look at it here, only the button that opens it
    for text in ("Questions that this package answers", "With OAuth, at 0:06.", "(from check 1)"):
        first_page.get_by_text(text).first.wait_for(state="attached")
    page.locator("[data-part=items] > summary").click()
    shot("asked-package")
    assert check.locator("li[aria-current=step]").inner_text() == "Read the new package."
    page.get_by_role("button", name="Hide the full checklist").click()
    # Answered: the package above has their words, so the panel names their items and says so
    assert check.get_by_text("Your answer is in.", exact=True).count() == 2
    assert check.get_by_role("button", name="Change the answer").count() == 2
    assert "What still stops it" not in check.inner_text()
    shot("round-answered")
    # The page itself is not drawn as one of the papers in it
    assert page.locator("main").evaluate("e => getComputedStyle(e).borderTopWidth") == "0px"
    approve = page.get_by_role("button", name="Approve this package")
    approve.click()
    hold = page.get_by_role("button", name="Hold to send")
    hold.focus()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Confirm send").click()
    panel.wait_for()
    (second,) = set(files_api.within(outbox)) - first
    with zipfile.ZipFile(io.BytesIO(files_api.within(outbox)[second])) as package:
        manifest = json.loads(package.read("manifest.json"))
    assert manifest["cycle_number"] == 2
    assert [
        (q["item_id"], q["words"], q["answer"], q["after_check"])
        for q in manifest["questions_copied_by_partner"]
    ] == [
        ("connected.demo", pasted, "With OAuth, at 0:06.", 1),
        (None, "Which regions?", "All of them.", 1),
    ]
    with psycopg.connect(pg_dsn) as db:
        assert db.execute(
            "SELECT DISTINCT kind FROM codaf.validation_work JOIN codaf.validation_cycles"
            " USING (cycle_id) WHERE number = 2 AND kind IN ('check_file', 'read_demo')"
        ).fetchall() == []
    _a_question_in_a_check_it_did_not_open(page, shot)


def _a_question_in_a_check_it_did_not_open(page: Any, shot: Callable[[str], None]) -> None:
    """After a send, "Start a new check", and then a question is copied in at the review (#464).
    The panel says what is in check 3, never that the question opened it. It is sent again, so
    that the page is after a send for what comes next."""
    opens = re.compile("^(Check my latest code|Start a new check)$")
    page.get_by_role("button", name=opens).click()
    page.get_by_role("group", name="Start a new check").get_by_role(
        "button", name="Start a new check").click()
    check = page.get_by_role("region", name="Check 3")
    check.locator(".fp-val-note").first.get_by_text(
        "Check 2 was sent and stays as it is.", exact=True).wait_for()
    page.get_by_role("heading", name="Read exactly what will be sent, then approve it.").wait_for()
    _open_the_checklist(page)
    copied = page.get_by_role("region", name="Questions you copied in")
    copied.get_by_role("button", name="Copy in a question").click()
    copied.get_by_role("textbox", name="The question, as you got it").fill("Who runs it?")
    copied.get_by_role("combobox", name="What it is about").select_option(
        label="Not about one item")
    copied.get_by_role("button", name="Add this question").click()
    check.locator(".fp-val-note").first.get_by_text(
        "This check has the question you copied in from Databricks. Check 2 was sent and stays"
        " as it is.", exact=True).wait_for()
    page.get_by_role("button", name="Hide the full checklist").click()
    check.get_by_text("Not about one item", exact=True).wait_for()
    assert check.get_by_role("button", name="Answer it").count() == 1
    assert not re.search("no answer", check.inner_text(), re.I)
    shot("round-three")
    _show_the_newest_package(page)
    page.get_by_role("button", name="Approve this package").click()
    hold = page.get_by_role("button", name="Hold to send")
    hold.focus()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Confirm send").click()
    page.get_by_role("region", name="Databricks asked for something").wait_for()
    assert page.get_by_role("region", name="Check 3").count() == 0


def _the_yearly_check_says_what_it_is(
    page: Any, pg_dsn: str, shot: Callable[[str], None]
) -> None:
    """The date comes (#531): the alert says that it is the yearly check and what it needs, once,
    and the step asks for the first of it."""
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute("UPDATE codaf.validations SET product_name = 'Acme Sync',"
                   " next_check_at = NOW(), valid_until = NOW()")
        (vid,) = db.execute("SELECT validation_id FROM codaf.validations").fetchone()

    async def date_comes() -> None:
        async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
            assert await record.open_renewal(conn, vid)

    with ThreadPoolExecutor(1) as other:  # Playwright has this thread's event loop
        other.submit(asyncio.run, date_comes()).result(timeout=30)
    page.keyboard.press("Escape")  # a phone's chat, which the test before this one left open
    page.reload()  # as somebody who comes back after a year
    page.get_by_role("heading", name=re.compile("^Upload a recording")).wait_for()
    alert = page.locator(".fp-val-toast")
    said = "^The yearly check has started. It needs your recording and your diagram again."
    alert.get_by_text(re.compile(said)).wait_for()
    assert alert.count() == 1 and "renew" not in page.inner_text("body").lower()
    page.get_by_role("button", name="Choose a recording").wait_for()
    assert not page.get_by_role("button", name="Download the package").count()  # nor told of (#515)
    shot("yearly")
    alert.get_by_role("button", name="Got it").click()
    alert.wait_for(state="detached")


def _long_name_fits_the_step_card(page: Any, pg_dsn: str) -> None:
    """The longest product name the server takes ends in an ellipsis inside the chat's card, and
    pushes neither the stage nor the step out of it, at both widths."""
    before = page.viewport_size
    for name in ("Acme Sync " * 12, "Acme" * 30):
        name = name.strip().ljust(120, "x")
        with psycopg.connect(pg_dsn, autocommit=True) as db:
            db.execute("UPDATE codaf.validations SET product_name = %s", (name,))
        for width, height in VIEWS.values():
            page.set_viewport_size({"width": width, "height": height})
            page.evaluate("window.dispatchEvent(new Event('focus'))")
            card = page.get_by_role("region", name=f"Where {name} stands")
            if not card.count():  # a phone's panel rests until it is written in
                page.get_by_role("textbox", name="Message to the agent").click()
                page.keyboard.type("Hi")
            card.wait_for()
            outside = card.evaluate(
                """card => {
                  const box = card.closest('.fp-agent-card').getBoundingClientRect();
                  const texts = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
                  const out = [];
                  while (texts.nextNode()) {
                    const range = document.createRange();
                    range.selectNodeContents(texts.currentNode);
                    const own = texts.currentNode.parentElement;
                    const ends = getComputedStyle(own).textOverflow === 'ellipsis';
                    for (const r of range.getClientRects()) {
                      const right = ends ? own.getBoundingClientRect().right : r.right;
                      if (r.width && (r.left < box.left || right > box.right + 0.5))
                        out.push(`${texts.currentNode.data.slice(0, 40)}: ${right} > ${box.right}`);
                    }
                  }
                  return out;
                }"""
            )
            assert outside == [], (width, outside)
            assert "that it is ready, if you have not yet." in card.inner_text()
    page.set_viewport_size(before)


def _within_two_screens(page: Any, button: Any, screens: int = 2, but: float = 0) -> None:
    """On a phone, from the top of the page (#512). At a desktop's width it is made one for this.
    ``but``: what is not counted."""
    before = page.viewport_size
    page.set_viewport_size({"width": 390, "height": 844})
    box = button.bounding_box()
    end = box["y"] + box["height"] + page.evaluate("scrollY") - but
    assert end <= screens * 844, end
    page.set_viewport_size(before)


_UNSEEN = "We did not see these in your demo. Does your app do them?"


def _one_yes_to_what_was_not_seen(page: Any, shot: Callable[[str], None]) -> None:
    """One line is taken out and the rest is said yes to in one press, by keyboard (#567). The score
    moves, the package on screen has it with no press in between, and nobody is asked again."""
    asked = page.get_by_role("region", name=_UNSEEN)
    lines = asked.get_by_role("listitem").count()
    assert lines > 1
    asked.get_by_role("button", name="Change something").press("Enter")
    page.wait_for_function("() => document.activeElement.type === 'checkbox'")
    assert asked.get_by_role("checkbox", checked=True).count() == lines
    page.keyboard.press("Space")
    page.get_by_text("Your changes in the list at the top are not saved yet.").wait_for()
    shot("unseen-boxes")
    asked.get_by_role("button", name=re.compile("^Yes, it does th")).press("Enter")
    said = page.get_by_role("group", name="What we did not see in your demo")
    said.get_by_text("Saved, and in the package below.").wait_for()
    said.get_by_text("Your word counts for half and is marked as your word.").wait_for()
    score = said.locator(".fp-val-score")
    shown, by_word = map(int, re.findall(r"(\d+) (?:shown|by your word)", score.inner_text()))
    assert by_word > 0
    assert abs(int(score.locator("strong").inner_text()) - shown - by_word) <= 1
    assert said.evaluate(
        "e => e === document.activeElement && e.getBoundingClientRect().top >= 0")
    assert page.get_by_text("Something changed since you opened this").count() == 0
    assert page.get_by_role("button", name="Approve this package").is_enabled()
    shot("unseen-yes")
    page.reload()
    page.get_by_text("You left 1 open.").wait_for()
    page.get_by_role("button", name="Approve this package").wait_for()
    assert asked.count() == 0 and page.get_by_text("Saved, and in").count() == 0
    shot("unseen-quiet")


def _the_fullest_review_fits(page: Any, pg_dsn: str, shot: Any) -> None:
    """Evidence that was not compared, must-haves with nothing, questions without an answer, a text
    that is not saved, and what looked like a token: all of it above Approve, on a phone (#512)."""
    token = "da" + "pi" + "0123456789abcdef" * 2
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        ((point, words),) = db.execute(
            "SELECT point_id, evidence_text FROM codaf.validation_points WHERE start_s = 21"
        ).fetchall()
        put = "UPDATE codaf.validation_points SET evidence_text = %s WHERE point_id = %s"
        db.execute(put, (f"Token {token}", point))
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        found = page.get_by_role("region", name="Passwords or tokens in your files")
        say = found.get_by_role("button", name=re.compile("^I looked, it is not a real one"))
        say.wait_for()
        page.get_by_text("You wrote something for “").wait_for()
        _within_two_screens(page, say, screens=1)  # it stops the package, so it is seen first
        shot("full-open")
        say.click()
        found.get_by_role("button", name=re.compile("^Take that back")).wait_for()
        approve = page.get_by_role("button", name="Approve this package")
        db.execute(
            "INSERT INTO codaf.validation_questions (cycle_id, question_id, team_id, launched_by,"
            " checklist, words, after_check) SELECT cycle_id, 'cuj', team_id, launched_by,"
            " 'connected_isv@1', 'Which regions?', 1"
            " FROM codaf.validation_cycles")
        page.reload()  # what is answered is folded for whoever comes to it anew
        approve.wait_for()
        assert not found.get_by_role("button", name=re.compile("^Take that back")).is_visible()
        # Also with the most that the server says in this step (#567)
        page.locator("#val-next > span").evaluate(
            "(e, words) => { e.lastChild.data = words }",
            "Some of your evidence is not compared yet. The app tries again by itself within 15"
            " minutes. You can wait, or go on. The name of your product was not found in your"
            " recording. If it is the wrong recording, remove it under Your files. A question you"
            " copied in from Databricks has no answer yet.")
        page.get_by_text("1 copied question has no answer yet.").wait_for()
        # Every line of the list is in sight (#567): nobody can say yes to one that is folded away.
        # So it is as long as its lines are, and all the rest stays within the two screens. A usual
        # list has 7 to 15 lines of about 70 px: with 13 of them Approve ends near the end of
        # the third screen here, where all else is as full as it can be.
        asked = page.get_by_role("region", name=_UNSEEN)
        before = page.viewport_size
        page.set_viewport_size({"width": 390, "height": 844})
        room = asked.bounding_box()["height"]
        page.set_viewport_size(before)
        lines = asked.get_by_role("listitem").count()
        assert lines > 10 and room < 100 * lines, (lines, room)  # nothing but lines makes it long
        _within_two_screens(page, approve, but=room)
        shot("full")
        db.execute(put, (words, point))
        db.execute("DELETE FROM codaf.validation_not_real")
        db.execute("DELETE FROM codaf.validation_questions")
    page.reload()
    approve.wait_for()
    assert found.count() == 0


def _long_file_names_wrap(page: Any) -> None:
    """With every part of the package open, a file name with nowhere to break stays in its own
    column, and the page never scrolls sideways, at both widths."""
    before = page.viewport_size
    folds = "document.querySelectorAll('.fp-val-package details').forEach(d => d.open = %s)"
    page.evaluate(folds % "true")
    for width, height in VIEWS.values():
        page.set_viewport_size({"width": width, "height": height})
        assert page.evaluate("document.documentElement.scrollWidth") == width
        cells = page.locator(".fp-val-package :is(dt, dd, li, p)")
        assert "with_only_underscores" in " ".join(cells.all_inner_texts())
        wide = cells.evaluate_all(
            "all => all.filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent)"
        )
        assert wide == [], (width, wide)
    page.set_viewport_size(before)
    page.evaluate(folds % "false")


def _send(page: Any, path: str, body: dict[str, Any]) -> None:
    """One of the older routes, from the page itself: what the forms did that the card replaced."""
    status = page.evaluate(
        """async ([path, body]) => {
            const me = await (await fetch('/api/me')).json();
            const id = location.hash.split('/')[1].split('?')[0];
            return (await fetch(`/api/validations/${id}${path}`, {
                method: 'PUT', body: JSON.stringify(body),
                headers: {'Content-Type': 'application/json', 'x-codaf-csrf': me.csrf_token},
            })).status;
        }""", [path, body])
    assert status == 200, (path, status)


def _start_one(page: Any, product: str) -> None:
    page.get_by_role("link", name="All validations").click()
    page.get_by_role("link", name="Start another").click()
    page.get_by_role("textbox", name="Your company").fill("Acme")
    page.get_by_role("textbox", name="Your product").fill(product)
    assert page.get_by_role("radio").count() == 0  # the type is on the card
    page.get_by_role("button", name="Start the validation").click()


_IN_OWN_WORDS = "What it does with Databricks, in your own words"
_ACCEPT = "Accept and generate demo script"
_HAS_FOCUS = "t => document.activeElement?.textContent === t"


def _facts(pg_dsn: str, product: str) -> dict[str, tuple[bool, str | None]]:
    with psycopg.connect(pg_dsn) as db:
        return {fact: (value, reason) for fact, value, reason in db.execute(
            "SELECT fact_id, value, reason FROM codaf.validation_facts JOIN codaf.validation_cycles"
            " USING (cycle_id) JOIN codaf.validations USING (validation_id)"
            " WHERE product_name = %s", (product,))}


def _the_demo_script(page: Any, pg_dsn: str, shot: Callable[[str], None]) -> None:
    """The step after the press says what to record (#568): only what applies, with the time and the
    page of each. One changed answer makes another script, which says what is new in it."""
    desk = page.locator(".fp-val-desk")
    record = desk.get_by_role("heading", name=re.compile(
        r"^Record this: \d clips?, about \d+ minutes?$"))
    record.wait_for()
    first = record.inner_text()
    desk.get_by_text(re.compile(r"^Plan 1, \d+ \w+ \d{4}$")).wait_for()
    parts = desk.locator(".fp-val-plan-parts h5")
    assert parts.all_inner_texts() == ["Connect it to Databricks", "Use it on data"]
    text = desk.locator(".fp-val-plan").text_content()
    assert "Show a person signing in to Databricks with OAuth" in text
    assert "Genie" not in text and "If it uses Lakebase" in text
    assert "New plan:" not in text and "not everything yet" not in text
    # Whoever has a recording already sees where it goes without scrolling
    button = desk.get_by_role("button", name="Choose a recording").bounding_box()
    assert button["y"] + page.evaluate("scrollY") + button["height"] < page.viewport_size["height"]
    # On a phone the parts are folded, and a press opens one
    phone = page.viewport_size["width"] < 640
    sentence = desk.get_by_text("Show a person signing in to Databricks with OAuth").first
    assert sentence.is_visible() is not phone
    if phone:
        shot("script-folded")
        parts.first.click()
    sentence.wait_for()
    links = desk.locator(".fp-val-plan-fold a").evaluate_all("all => all.map(a => a.href)")
    assert len(links) > 5
    assert all(a.startswith("https://isvpartners.databricks.com/docs/") for a in links)
    desk.get_by_text(re.compile(r"^Not visible in a video: \d+ things$")).click()
    shot("script")
    # One way to the full checklist, and it ends at its start
    page.get_by_role("button", name="See the full checklist").click()
    page.wait_for_function(_HAS_FOCUS, arg="Hide the full checklist")
    page.get_by_role("button", name="Hide the full checklist").click()

    # What stayed open is said now, on the card
    desk.get_by_role("button", name="Say what it does").click()
    card = page.get_by_role("region", name="What your product does")
    for line in ("Use Lakebase", "Show answers from Genie"):
        card.get_by_role("radiogroup", name=re.compile(f"^{line}")).get_by_role(
            "radio", name="Does it").check()
    card.get_by_role("button", name="Show the summary").click()
    card.get_by_text("This is what you changed.").wait_for()
    page.wait_for_timeout(500)  # a summary counts as read once it was in sight for a moment
    card.get_by_role("button", name=_ACCEPT).click()
    news = desk.get_by_text(re.compile("^New plan: you said that it does "))
    news.wait_for()
    assert "show answers from Genie" in news.inner_text()
    assert "part 3 is new" in news.inner_text().lower()
    desk.get_by_text(re.compile("^Plan 2, ")).wait_for()
    assert parts.all_inner_texts()[2] == "Genie and agents"
    assert record.inner_text() != first
    assert "Not clear yet" not in desk.inner_text()
    assert news.bounding_box()["y"] < record.bounding_box()["y"]
    shot("script-new")
    # Read once, it is no news on the next visit
    page.wait_for_function(
        "() => Object.keys(localStorage).some(k => k.startsWith('pf-plan-seen:'))")
    page.reload()
    record.wait_for()
    assert news.count() == 0


def _the_card_comes_first(page: Any, pg_dsn: str, shot: Callable[[str], None]) -> None:
    """What the product does, on one card (#568): for two types from nothing to the upload step, and
    for one that was described before the card was there. Then what to record (#449). Three
    validations beside the one of this journey, gone again at the end."""
    before = page.url
    desk = page.locator(".fp-val-desk")
    basis = page.locator(".fp-val-basis")
    show = desk.get_by_role("button", name="Show the summary")
    no = desk.get_by_role("region", name="Just confirming: your app does not do these things")
    upload = "Upload a recording that shows the product working with Databricks."
    # The one of this journey has no type yet: the way to one is the card
    basis.get_by_text("Each partner type has a checklist here.").wait_for()
    desk.get_by_role("button", name="Say what it does").press("Enter")
    page.get_by_role("region", name="What your product does").get_by_role(
        "radio", name=re.compile("^Connected product")).wait_for()
    page.wait_for_function(_HAS_FOCUS, arg="Acme Sync, by Acme")

    _start_one(page, "Second")
    words = desk.get_by_role("textbox", name=_IN_OWN_WORDS)
    words.fill("It works with rows.")
    shot("card-empty")
    assert show.is_disabled()
    desk.get_by_text("Choose how it works with Databricks first.").wait_for()
    desk.get_by_role("radio", name=re.compile("^Connected product")).press("Space")
    lines = desk.get_by_role("checkbox")
    desk.get_by_role("checkbox", name="Use Lakebase").wait_for()
    assert lines.count() == 25  # 26 questions: Genie and Genie One are one line
    for what in ("Let people sign in to Databricks", "Read, write or manage data in Databricks"):
        desk.get_by_role("checkbox", name=what).press("Space")
    # A reload in the middle loses nothing
    page.reload()
    desk.get_by_role("checkbox", name="Let people sign in to Databricks", checked=True).wait_for()
    assert words.input_value() == "It works with rows."
    shot("card-filled")
    show.press("Enter")
    no.wait_for()
    page.wait_for_function(_HAS_FOCUS, arg="Second, by Acme")
    assert no.get_by_role("listitem").count() == 23  # every one is in sight
    assert all(line.is_visible() for line in no.get_by_role("listitem").all())
    ways = [b.inner_text() for b in desk.get_by_role("button").all()]
    assert ways == [_ACCEPT, "Change something"]
    assert _facts(pg_dsn, "Second") == {}  # nothing counts yet
    desk.get_by_role("heading", name="Read this once, then accept it.").wait_for()
    in_sight = """() => {
        const y = document.getElementById('val-next').getBoundingClientRect().top;
        return y > 56 && y < innerHeight;  // and not under the bar
    }"""
    page.wait_for_function(in_sight)
    shot("card-summary")
    desk.get_by_role("button", name="Change something").press("Enter")
    desk.get_by_role("heading", name="Change what is not right, then read it once more.").wait_for()
    page.wait_for_function(in_sight)
    desk.get_by_role("radiogroup", name="Use Lakebase").get_by_role(
        "radio", name="Not sure").check()
    desk.get_by_role("radiogroup", name="Load data into Databricks").get_by_role(
        "radio", name="Does it").check()
    shot("card-change")
    show.press("Enter")
    desk.get_by_role("region", name="Not clear yet").get_by_text("Use Lakebase").wait_for()
    assert no.get_by_role("listitem").count() == 21
    page.wait_for_timeout(500)  # a summary counts as read once it was in sight for a moment
    desk.get_by_role("button", name=_ACCEPT).press("Enter")
    page.wait_for_function(_HAS_FOCUS, arg=upload)
    stored = _facts(pg_dsn, "Second")
    assert len(stored) == 25 and "uses_lakebase" not in stored
    assert {f for f, (value, _) in stored.items() if value} == {
        "has_users", "touches_data", "writes_data"}
    assert (stored["uses_genie_one"][1] or "").startswith("Confirmed in the list before the demo")

    link = basis.get_by_role("link", name=re.compile("^Partner Well Architected Framework"))
    assert link.get_attribute("href") == "https://isvpartners.databricks.com/docs/intro/intro"
    assert "so your product should follow it" in basis.inner_text()
    assert page.get_by_role("checkbox").count() == 0
    _the_demo_script(page, pg_dsn, shot)

    _start_one(page, "Third")
    words.fill("Our platform runs on Databricks.")
    desk.get_by_role("radio", name=re.compile("^Built on Databricks")).check()
    desk.get_by_role("checkbox", name="Act as an AI agent, or chat for its users").wait_for()
    assert lines.count() == 2
    show.click()
    no.wait_for()
    assert no.get_by_role("listitem").count() == 2
    desk.get_by_role("button", name="Change something").click()
    desk.get_by_role("radiogroup", name="Act as an AI agent, or chat for its users").get_by_role(
        "radio", name="Does it").check()
    # The server takes a token out of a name, and what is left is no name to accept
    named = desk.get_by_role("textbox", name="Your product", exact=True)
    named.fill("Third dapi" + "0123456789abcdef" * 2)
    show.click()
    desk.get_by_role("heading", name="Change the name first, then accept.").wait_for()
    assert desk.get_by_role("button", name=_ACCEPT).count() == 0
    shot("card-token")
    desk.get_by_role("button", name="Change something").click()
    named.fill("Third")
    show.click()
    desk.get_by_role("region", name="What it does").get_by_text("Act as an AI agent").wait_for()
    shot("card-built-on")
    page.wait_for_timeout(500)  # a summary counts as read once it was in sight for a moment
    desk.get_by_role("button", name=_ACCEPT).click()
    page.get_by_role("heading", name=upload, level=3).wait_for()
    assert {f: v for f, (v, _) in _facts(pg_dsn, "Third").items()} == {
        "uses_genie": False, "is_agent": True}

    # Described and partly answered before the card was there
    _start_one(page, "Fourth")
    words.wait_for()
    _send(page, "/expectations", {"text": "A service loads rows."})
    _send(page, "/track", {"track": "connected_isv"})
    _send(page, "/facts/writes_data", {"value": True})
    _send(page, "/facts/has_users", {"value": False, "reason": "Only a service signs in."})
    page.reload()
    # Older than the card: it has a script, which says that much is open
    desk.get_by_text(re.compile("^This is not everything yet. ")).wait_for()
    shot("script-old")
    page.get_by_role("button", name=re.compile("^Describe")).click()
    card = page.get_by_role("region", name="What your product does")
    card.get_by_text("A service loads rows.").wait_for()
    card.get_by_role("region", name="What it does").get_by_text("Load data into").wait_for()
    signs_in = card.get_by_role("listitem").filter(has_text="Let people sign in to Databricks")
    assert "You said: Only a service signs in." in signs_in.inner_text()
    shot("card-old")
    page.wait_for_timeout(500)  # a summary counts as read once it was in sight for a moment
    card.get_by_role("button", name=_ACCEPT).click()
    page.wait_for_function(_HAS_FOCUS, arg=upload)
    stored = _facts(pg_dsn, "Fourth")
    assert stored["has_users"] == (False, "Only a service signs in.")
    assert stored["writes_data"] == (True, None)
    assert stored["is_bi"][0] is False

    names = (["Second", "Third", "Fourth"],)
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        assert db.execute("SELECT count(*) FROM codaf.validation_files").fetchone() == (0,)
        gone = [row[0] for row in db.execute(
            "SELECT cycle_id FROM codaf.validation_cycles JOIN codaf.validations"
            " USING (validation_id) WHERE product_name = ANY(%s)", names)]
        db.execute("DELETE FROM codaf.validation_facts WHERE cycle_id = ANY(%s)", (gone,))
        db.execute("DELETE FROM codaf.validation_cycles WHERE cycle_id = ANY(%s)", (gone,))
        db.execute("DELETE FROM codaf.validation_interviews USING codaf.validations v"
                   " WHERE v.validation_id = validation_interviews.validation_id"
                   " AND v.product_name = ANY(%s)", names)
        db.execute("DELETE FROM codaf.validations WHERE product_name = ANY(%s)", names)
    page.goto(before)


def _a_token_in_the_demo_is_named(page: Any, pg_dsn: str, shot: Any) -> None:
    """A reader wrote down what looks like a token (#510): the clip and the time are named, never
    the token, and nothing can be approved until the partner says what it is."""
    token = "da" + "pi" + "0123456789abcdef" * 2
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute("UPDATE codaf.validation_points SET evidence_text = %s"
                   " WHERE start_s = 21", (f"Token {token}",))
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    found = page.get_by_role("region", name="Passwords or tokens in your files")
    found.wait_for()
    assert ".mp4 at 0:21 looks like a Databricks token." in found.inner_text()
    assert token not in page.content()
    # The step says it too. "Take that back" is where the press was, never "Remove this file"
    page.get_by_role("heading", name=re.compile("^One of your files seems to show")).wait_for()
    approve = page.get_by_role("button", name="Approve this package")
    assert approve.is_disabled()
    found.scroll_into_view_if_needed()
    shot("token-seen")
    say = found.get_by_role("button", name=re.compile("^I looked, it is not a real one"))
    before = say.bounding_box()
    say.press("Enter")
    back = found.get_by_role("button", name=re.compile("^Take that back"))
    back.wait_for()
    after = back.bounding_box()
    assert (before["x"], before["width"]) == (after["x"], after["width"])
    assert found.get_by_role("button", name=re.compile("^Remove")).count() == 0
    assert page.evaluate("document.activeElement.innerText") == "Take that back"
    told = page.locator("[data-part=files]").text_content()
    assert "you said that it is not a real one" in told
    assert page.get_by_text("Something changed since you opened this").count() == 0
    # What Databricks reads first says whose word it is
    first = page.get_by_role("region", name="What Databricks reads first")
    assert "The partner says that it is not a real one" in first.text_content()
    assert approve.is_enabled()
    shot("token-answered")


def _check_validation_screens_379(
    browser: Any, origin: str, seen: _Seen, shots: Path, pg_dsn: str, files_api: FilesApi,
    readers: _Readers,
) -> None:
    """From nothing to a shorter checklist, one next step at a time. The page follows the
    background runner by itself."""

    for theme in THEMES:
        for name, size in views(VIEWS).items():
            readers.read.clear()
            readers.compare.clear()
            with psycopg.connect(pg_dsn, autocommit=True) as db:
                db.execute("TRUNCATE codaf.validations CASCADE")
                db.execute(
                    "UPDATE codaf.validation_settings"
                    " SET private_volume = NULL, outbox_volume = NULL"
                )
            ctx, page = _open_page(browser, origin, seen, size, theme, "/")
            # As the Databricks Apps proxy sends it: the volumes are used with the owner's token
            ctx.set_extra_http_headers({"X-Forwarded-Access-Token": VOLUME_TOKEN})

            def _shot(step: str, page: Any = page, end: str = f"{name}-{theme}") -> None:
                assert page.evaluate(_COLUMN_VIOLATIONS_JS) == [], step
                page.wait_for_timeout(300)
                page.screenshot(path=str(shots / f"379-{step}-{end}.png"), full_page=True)

            def _step(text: str, page: Any = page) -> None:
                page.get_by_role("heading", name=text, level=3).wait_for()

            page.get_by_role("link", name="Start a validation").click()
            page.get_by_role("textbox", name="Your company").fill("Acme")
            page.get_by_role("textbox", name="Your product").fill("Acme Sync")
            page.get_by_role("button", name="Start the validation").click()
            _step("Say in your own words what the integration should do.")
            # This one was described before the card was there (#568), so its type is confirmed
            # after the demo and its questions are open. The card has a journey of its own below
            page.get_by_role("textbox", name=_IN_OWN_WORDS).wait_for()
            _shot("describe")
            _send(page, "/user-agent", {"product": "Driver/3 (Acme_Sync/1.2)"})
            _send(page, "/expectations", {
                "text": "A person signs in and our product cleans their tables."})
            _step("Upload a recording that shows the product working with Databricks.")
            page.get_by_role("textbox", name="A catalog you can use").fill("main")
            page.get_by_role("textbox", name="A schema in it").fill("partyfact")
            _shot("volumes")
            page.get_by_role("button", name="I ran it, use these").click()
            page.get_by_role("button", name="Choose a recording").wait_for()
            page.get_by_text("mp4, mov or webm, up to 24 MB each.").wait_for()
            page.get_by_text("All your clips together may be 15 minutes long.").wait_for()
            _shot("limits")
            _the_card_comes_first(page, pg_dsn, _shot)
            # Saved: a reload comes back to the same step
            page.reload()
            page.get_by_role("button", name="Choose a recording").wait_for()
            _a_refused_file_is_named_in_the_step(
                page, "recording", "Choose a recording", "first-take.mp4", _shot)
            page.locator("input[type=file]").set_input_files(
                {"name": "demo.mp4", "mimeType": "video/mp4", "buffer": _CLIP}
            )
            _step("Upload an architecture diagram of the integration.")
            # A good one is there: the refused one is a line under Your files again
            assert "first-take" not in page.locator(".fp-val-desk").inner_text()
            page.get_by_text("Cannot be used. ").wait_for()
            _shot("upload")
            _a_refused_file_is_named_in_the_step(
                page, "diagram", "Choose a diagram", "first-plan.png", _shot)
            page.locator("input[type=file]").set_input_files(
                {"name": "plan.png", "mimeType": "image/png", "buffer": png()}
            )
            _step("Your demo is being read.")  # both files passed their real check
            readers.read.set()
            # It is compared at once, and what the app saw is listed and asks for nothing (#567)
            _step("Confirm the partner type. It decides which checklist applies.")
            _what_the_app_saw(page, _shot, seen)
            _one_clip_too_many(page, _shot)
            page.get_by_role("textbox", name=_IN_OWN_WORDS).wait_for()
            _shot("card-type")
            _send(page, "/track", {"track": "connected_isv"})
            _step("Your evidence is being compared with the checklist.")
            _shot("waiting")
            page.wait_for_function(_THE_BAR_AND_THE_HEADING_AGREE_JS)
            readers.compare.set()
            # Three things are enough (#567): what comes next is the package, with little to read
            _step("Read exactly what will be sent, then approve it.")
            assert page.get_by_role("button", name="Approve this package").is_enabled()
            assert page.get_by_role("region", name="Your checklist").count() == 0
            _shot("ready")
            _open_the_checklist(page)
            page.get_by_text("60 is a good goal. You can send with less.").wait_for()
            _code_is_offered_and_not_asked_for(page, _shot)
            asked = page.get_by_role("region", name="Make your list shorter")
            assert asked.get_by_role("radiogroup").count() == 3  # of 26, and the rest unseen
            assert page.locator("[data-group=todo] .fp-val-check").count() == 3  # of 44
            asked.get_by_role("radio", name="No", exact=True).first.check()
            asked.get_by_role("button", name=re.compile("^Use ")).click()
            asked.get_by_role("button", name="Save answers").first.click()
            page.get_by_text(re.compile(r"That took \d+ items? off your list")).wait_for()
            _shot("prove")
            # The package is far above, so the way to what changed in it is right here (#567)
            asked.get_by_text("Your package above changed.").wait_for()
            asked.get_by_role("button", name="Go to it").click()
            page.wait_for_function("""() => { const r = [...document.querySelectorAll('button')]
                .find((b) => b.textContent === 'Show what changed')?.getBoundingClientRect();
                return r && r.top > 0 && r.bottom < innerHeight; }""")
            # A yes taken from the description is confirmed with Space, though it is already chosen
            page.get_by_text("taken as yes from what you showed us").click()
            assumed = page.get_by_role("radio", name="Yes, assumed")
            left = assumed.count()
            assert left > 0
            assumed.first.focus()
            page.keyboard.press("Space")
            page.wait_for_function(
                "n => [...document.querySelectorAll('[data-assumed]')].length === n", arg=left - 1
            )
            assert page.evaluate(
                "document.activeElement.checked && document.activeElement.parentElement.innerText"
            ) == "Yes"
            assert page.evaluate("window.__xss") is None
            assert page.locator("main img").count() == 0

            with psycopg.connect(pg_dsn) as db:
                assert db.execute(
                    "SELECT product_name, track, user_agent_product, private_volume"
                    " FROM codaf.validations, codaf.validation_settings"
                ).fetchall() == [
                    ("Acme Sync", "connected_isv", "Acme_Sync",
                     "/Volumes/main/partyfact/partyfact_uploads")
                ]
                assert db.execute(
                    "SELECT state FROM codaf.validation_points ORDER BY start_s"
                ).fetchall() == [("proposed",), ("confirmed",), ("dismissed",)]
                facts = db.execute("SELECT value, reason FROM codaf.validation_facts").fetchall()
                assert facts == [(False, "Our product does not do this.")]
            _clear_what_speaks_against_an_item(page, pg_dsn, _shot)
            _answer_the_question_an_item_depends_on(page, pg_dsn, _shot)
            # Written about an item that is then shown, so its form goes, and chosen in the
            # questions: neither is saved (#511)
            place = _open_item(page, "todo", "A recorded demo")
            place.get_by_role("button", name="Tell us instead").click()
            place.get_by_role("textbox", name="In your own words").fill("See page 3.")
            asked.get_by_role("radio", name="No", exact=True).first.check()
            why = asked.get_by_role("textbox", name=re.compile("^Why not"))
            why.fill("It only reads.")
            _everything_was_shown(pg_dsn, but_the_usual=True)
            with psycopg.connect(pg_dsn, autocommit=True) as db:
                db.execute(
                    "UPDATE codaf.validation_files SET name = kind || %s || right(name, 4)",
                    ("_customer_walkthrough_with_only_underscores_in_it_final_v2",),
                )
            unsaved = page.get_by_text("You wrote something for “")
            # The page hears of it as it hears of the background work
            with psycopg.connect(pg_dsn) as db:
                (vid,) = db.execute("SELECT validation_id FROM codaf.validations").fetchone()
            signals.changed(vid)
            assert why.input_value() == "It only reads."
            _shot("unsaved")
            asked.get_by_role("button", name="Skip these").click()
            # What was in the row has a line that leads back to it, until it is given up
            page.get_by_role("button", name="Go to it").click()
            page.wait_for_function("() => document.activeElement.value === 'See page 3.'")
            assert unsaved.count() == 0
            _shot("unsaved-back")
            page.reload()  # the form is gone, so what was in it is named
            unsaved.wait_for()
            _shot("unsaved-line")
            # The readers gave no usable answer: one more try, and then the package says so
            gaps = page.get_by_role("region", name="Your checks")
            assert "The reader looked at it and gave no usable answer." in gaps.inner_text()
            assert "demo_customer_walkthrough" in gaps.inner_text()
            _shot("uncompared")
            readers.compare.clear()  # held, so that the next review is the one after this check
            page.get_by_role("button", name="Check again").click()
            _step("Your evidence is being compared with the checklist.")
            readers.compare.set()
            _step("Read exactly what will be sent, then approve it.")
            page.get_by_role("button", name="Approve this package").wait_for()
            page.get_by_text("for visible passwords or tokens").wait_for()
            _the_fullest_review_fits(page, pg_dsn, _shot)
            page.get_by_role("button", name="Leave it").click()
            unsaved.wait_for(state="detached")
            # What was not compared, and what spoke against an item, is named by the summary
            named = page.get_by_role("region", name="What Databricks reads first")
            assert "demo_customer_walkthrough" in named.inner_text()
            page.get_by_text("Your checklist, files and answers").click()
            missing = page.locator("[data-part=uncompared]")
            missing.locator("summary").first.click()
            assert "demo_customer_walkthrough" in missing.inner_text()
            # Each folded part has a line that names it (#512), and is a press away
            before = page.locator("[data-part=earlier]")
            assert "1 item" in before.locator("summary").inner_text()
            before.locator("summary").click()
            before.get_by_text("The file was removed.").wait_for()
            assert "An architecture diagram" in before.inner_text()
            # Each point as what it is: kept, reworded with both texts, or left out (#442)
            points = page.locator("[data-part=points]")
            assert "1 left out, 1 not answered" in points.locator("summary").inner_text()
            points.locator("summary").click()
            told = points.inner_text()
            assert "1 point, 1 reworded, 1 left out, 1 not answered" in told
            assert "The partner did not say anything about it." in told
            for text in ("Lists my tables", "Lists all tables", "Runs a SQL query <img", "At 0:44"):
                assert text in told
            # An item that applies only because its question was not answered says so (#455)
            page.locator("[data-part=items] > summary").click()
            page.locator("[data-part=items]").get_by_text("You did not answer: ").first.wait_for()
            page.locator("[data-part=items] > summary").click()
            # The questions that nobody answered are named right above Approve (#455)
            no_answer = page.get_by_role("region", name="Questions without an answer")
            assert page.get_by_role("button", name="Approve this package").is_enabled()
            before.locator("summary").click()
            points.locator("summary").click()
            _shot("uncompared-package")
            no_answer.get_by_text(
                re.compile(r"^\d+ unanswered questions? counts? as a yes")).click()
            no_answer.get_by_role("button", name=re.compile("^Answer (it|them)$")).click()
            # To the card, with its fields open (#568)
            page.wait_for_function(
                "() => document.activeElement.textContent === 'Acme Sync, by Acme'"
                " && document.activeElement.getBoundingClientRect().top < innerHeight / 2"
            )
            card = page.get_by_role("region", name="What your product does")
            assert card.get_by_role("radio", name="Not sure", checked=True).count() > 0
            _shot("card-from-review")
            card.get_by_role("button", name="Cancel").click()
            card.get_by_role("button", name=_ACCEPT).wait_for()
            page.get_by_role("button", name=re.compile("^Review")).click()
            _one_yes_to_what_was_not_seen(page, _shot)
            page.get_by_text("Your checklist, files and answers").click()
            _everything_was_shown(pg_dsn)
            page.evaluate("window.dispatchEvent(new Event('focus'))")
            page.get_by_role("button", name="Show what changed").click()
            assert "nothing now" in missing.inner_text()
            # Approve is far down now. The way there moves the view and the focus, no more
            page.get_by_role("button", name="Go to Approve").press("Enter")
            page.wait_for_function(
                "document.activeElement.getAttribute('aria-label') === 'Approve'")
            approve = page.get_by_role("button", name="Approve this package")
            page.wait_for_function(
                "b => { const r = b.getBoundingClientRect();"
                " return r.top > 0 && r.bottom < innerHeight }", arg=approve.element_handle())
            assert approve.is_enabled()
            page.keyboard.press("Tab")
            assert page.evaluate("document.activeElement.innerText") == "Approve this package"
            _long_file_names_wrap(page)
            _shot("review")
            _a_token_in_the_demo_is_named(page, pg_dsn, _shot)
            # Another tab changes it: this one never swaps what is being read, or approves it unseen
            other = ctx.new_page()
            other.goto(page.url)
            other.get_by_role("button", name=re.compile("^Describe")).wait_for()
            _send(other, "/expectations", {"text": "Changed."})
            page.get_by_role("button", name="Show what changed").click()
            # The very pages that Databricks gets are read before the approval (#450)
            pages = page.get_by_role("region", name="The pages Databricks reads")
            first = pages.frame_locator("iframe").first
            # A phone has no look at its start here, only the button that opens it
            first.get_by_text("Read this page and open the files first.").wait_for(state="attached")
            assert "Changed." in first.locator("blockquote").first.text_content()
            # What matters is on top of Review, in the very words of that page (#508)
            words = "all => all.map(e => e.textContent)"
            here = page.get_by_role("region", name="What Databricks reads first")
            assert here.locator("dt").evaluate_all(words) == first.locator(
                ".row > h3").evaluate_all(words)
            told = here.locator("dd").evaluate_all(words)
            assert told == first.locator(".row > div").evaluate_all(words)
            assert here.locator("dd q").evaluate_all(words) == first.locator(
                ".row q").evaluate_all(words)
            assert "is a draft" in str(told) and "only a service signs in." in str(told).lower()
            here.scroll_into_view_if_needed()
            _shot("summary")
            assert first.locator("body").evaluate("() => origin") == "null"  # cut off from the app
            pages.scroll_into_view_if_needed()
            _shot("pages")
            # The page keeps the theme's ground with a white page of the package on it
            shown = page.evaluate("document.documentElement.dataset.theme")
            for look, is_right in (
                ("dark", lambda c: max(c) < 90), ("light", lambda c: min(c) > 200),
            ):
                page.evaluate("t => { document.documentElement.dataset.theme = t }", look)
                assert is_right(_ground(page)), (look, _ground(page))
            page.evaluate("t => { document.documentElement.dataset.theme = t }", shown)
            pages.get_by_role("button", name="Read the whole page").click()
            whole = page.get_by_role("dialog", name="To read first: the evidence")
            end = whole.frame_locator("iframe").get_by_text("About this package")
            end.scroll_into_view_if_needed()
            _shot("whole-page")
            _keeps_the_keyboard(page, whole, "Read the whole page")
            pages.get_by_text("the app's own results").click()
            read = pages.locator("iframe").evaluate_all("all => all.map(f => f.srcdoc)")
            pages.get_by_text("the app's own results").click()
            _presses_reach_approve(ctx, page.url)
            approve = page.get_by_role("button", name="Approve this package")
            approve.click()
            hold = page.get_by_role("button", name="Hold to send")
            hold.wait_for()
            _within_two_screens(page, hold)
            # The contents are one line under it, with no frame that could catch a press
            assert page.locator("main iframe").count() == 0
            line = page.get_by_text("You approved this package. See what is in it")
            line.click()
            page.get_by_role("button", name="Read the whole page").wait_for()
            _shot("approved-open")
            line.click()
            page.locator("main iframe").wait_for(state="detached")
            hold.scroll_into_view_if_needed()
            _shot("approved")
            # What an answer about the demo would do to that approval is said before it (#567)
            page.get_by_role("button", name=re.compile("^Show")).click()
            page.get_by_text("Any change here ends your approval").wait_for()
            _shot("seen-approved")
            # A moment left out now ends the approval and the page goes to the step. Put back, it
            # has no answer again, never a yes that the partner did not give, and the package is
            # the approved one again (#567)
            demo = page.get_by_role("region", name="Your demo", exact=True)
            at_6 = page.get_by_role("button", name=re.compile("^Play the demo at 0:06"))
            demo.get_by_role("listitem").filter(has=at_6).get_by_role(
                "button", name=re.compile("^That's not right")).click()
            _step("Read exactly what will be sent, then approve it.")
            page.wait_for_function("() => document.activeElement?.id === 'val-next'")
            _shot("approval-ended")
            stage = r"\s*(done|in progress|to come)$"
            page.get_by_role("button", name=re.compile("^Show" + stage)).click()
            fold = demo.locator("details", has=page.locator("summary", has_text="left out"))
            fold.locator("summary").click()
            fold.get_by_role("listitem").filter(has=at_6).get_by_role(
                "button", name=re.compile("^Put back")).click()
            _step("Send the package you approved.")
            page.wait_for_function("() => document.activeElement?.id === 'val-next'")
            _shot("approved-again")
            with psycopg.connect(pg_dsn) as db:
                assert db.execute(
                    "SELECT state FROM codaf.validation_points ORDER BY start_s"
                ).fetchall() == [("proposed",), ("confirmed",), ("dismissed",)]
            page.get_by_role("button", name="Send in progress").click()
            assert files_api.within("/Volumes/main/partyfact/partyfact_outbox") == {}
            hold.hover()
            page.mouse.down()
            ready = (
                "Your package was put in your outbox. Tell your Databricks partner contact that it"
                " is ready, if you have not yet."
            )
            _step(ready)
            page.mouse.up()
            _step(ready, other)  # the other tab hears of it
            # The very file goes to the partner, who hands it over (#515), and nothing is said that
            # only a receipt could prove
            ((outbox_path, in_outbox),) = files_api.within(
                "/Volumes/main/partyfact/partyfact_outbox"
            ).items()
            fingerprint = hashlib.sha256(in_outbox).hexdigest()
            for tab in (page, other):
                desk = tab.locator(".fp-val-desk")
                with tab.expect_download() as got:
                    desk.get_by_role("button", name="Download the package").click()
                assert got.value.suggested_filename == "validation-package.zip"
                saved = shots / "validation-package.zip"
                got.value.save_as(saved)
                assert saved.read_bytes() == in_outbox
                message = desk.get_by_role("group", name="A message to send with it").inner_text()
                assert "Acme Sync" in message and fingerprint in message
                assert "/Volumes/" not in desk.inner_text()
                # The engineer runs the line of the message, next to the file
                (command,) = (x for x in message.splitlines() if x.startswith("shasum "))
                said = subprocess.run(  # noqa: S603 - our own words
                    shlex.split(command), cwd=shots, capture_output=True, text=True, check=True
                ).stdout
                assert said.split()[0] == fingerprint
                tab.get_by_text(outbox_path, exact=True).wait_for()
                assert "With Databricks now" not in tab.inner_text("body")
            saved.unlink()
            # Somebody changed the file in the outbox: nothing is saved, and the page says why
            files_api.files[outbox_path] = in_outbox[:-1] + b"?"
            page.get_by_role("button", name="Download the package").click()
            page.get_by_text("is not the package you approved any more").wait_for()
            _shot("sent-altered")
            seen.console.remove(_REFUSED)  # Chrome logs a refusal; any other error still fails
            files_api.files[outbox_path] = in_outbox
            # The volume does not answer: the file may be fine, and there is another way to it
            files_api.answer = 503
            page.get_by_role("button", name="Download the package").click()
            page.get_by_text("You can also take it from your outbox yourself").wait_for()
            _shot("sent-no-answer")
            seen.console.remove(_REFUSED.replace("409 (Conflict)", "503 (Service Unavailable)"))
            files_api.answer = None
            with page.expect_download():
                page.get_by_role("button", name="Download the package").click()
            page.get_by_text("is not the package you approved any more").wait_for(state="detached")
            _shot("sent")
            (sent,) = files_api.within("/Volumes/main/partyfact/partyfact_outbox").values()
            with zipfile.ZipFile(io.BytesIO(sent)) as package:
                manifest = json.loads(package.read("manifest.json"))
                assert manifest["expectations"] == "Changed."
                (word,) = manifest["partner_says_not_real"]
                assert (word["start_s"], word["kinds"]) == (21, ["databricks_pat"])
                (earlier,) = manifest["earlier_contradictions"]
                assert [i["id"] for i in earlier["items"]] == ["connected.diagram"]
                (signs_in,) = [
                    i for i in manifest["items"] if i["id"] == "connected.oauth.u2m"]
                assert signs_in["status"] == "not_applicable"
                assert "contradicts" in [e["observation"] for e in signs_in["evidence"]]
                (no,) = [f for f in manifest["facts"] if f["id"] == "has_users"]
                assert (no["value"], no["reason"]) == (False, "Only a service signs in.")
                assert [(p["edited"], p["read_as"]) for p in manifest["points"]] == [
                    (True, "Lists all tables"),
                ]
                # Nobody answered the first moment: seen by the app, never the partner's word (#567)
                (silent,) = manifest["points_not_answered"]
                assert silent["start_s"] == 6
                (left_out,) = manifest["left_out_points"]
                assert (left_out["read_as"][:16], left_out["start_s"]) == ("Runs a SQL query", 44)
                assert [
                    package.read(name).decode() for name in ("read-first.html", "app-results.html")
                ] == read
                # The manifest, its two pages, the demo and the diagram
                assert len(package.namelist()) == 5
            # The partner's own word that they told Databricks, which they can take back (#511)
            page.get_by_role("button", name="I told them").click()
            told_them = "You said that you told Databricks about your package."
            page.get_by_role("heading", name=re.compile(f"^{told_them}")).wait_for()
            other.get_by_role("heading", name=re.compile(f"^{told_them}")).wait_for()
            page.get_by_role("button", name="Download the package").wait_for()
            assert page.locator(".fp-next-action").count() == 0
            page.mouse.move(0, 0)
            page.wait_for_timeout(1000)  # for the picture: the colours fade
            _shot("told")
            page.get_by_role("link", name="All validations").click()
            page.get_by_text("Nothing needs you now").wait_for()
            _shot("told-list")
            page.get_by_role("list", name="Validations").get_by_role("link").click()
            page.get_by_role("button", name="I have not told them yet").click()
            _step(ready)
            other.close()
            _answer_what_databricks_asked(page, pg_dsn, files_api, _shot, readers)
            files_api.files.clear()
            page.get_by_role("link", name="All validations").click()
            row = page.get_by_role("list", name="Validations").get_by_role("article")
            row.get_by_text("In your outbox", exact=True).wait_for()
            assert ready in row.inner_text()
            assert "With Databricks now" not in page.inner_text("body")
            _shot("sent-list")
            row.get_by_role("link", name="Acme Sync").click()
            _step(ready)
            _long_name_fits_the_step_card(page, pg_dsn)
            _the_yearly_check_says_what_it_is(page, pg_dsn, _shot)
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()


def test_floor_agent_panel_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    seen = _Seen()
    broker = FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=22000)
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute("DROP SCHEMA IF EXISTS agentbricks CASCADE")

    gateway = _panel_gateway()
    with (
        _live_floor(
            pg_dsn,
            tmp_path,
            monkeypatch,
            components={"main_agent": _main_agent_slot(gateway)},
            broker_override=broker,
        ) as origin,
        sync_playwright() as p,
    ):
        browser = p.chromium.launch(
            executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
        )

        def _say(page: Any, text: str) -> None:
            box = page.get_by_role("textbox", name="Message to the agent")
            box.fill(text)
            box.press("Enter")

        for theme in THEMES:
            ctx, page = _open_page(
                browser, origin, seen, VIEWS["1440x900"], theme, "/#floor", _PAST_FIRST_RUN
            )
            page.wait_for_function(_NEXT_SETTLED_JS)
            panel = page.get_by_role("complementary", name="Agent")
            # Loaded: the empty conversation, or the one an earlier theme pass left behind
            page.wait_for_function("() => !!document.querySelector('.fp-agent-empty, .fp-turns')")
            # Docked at the right edge (#291): beside the 720 px Floor column, never over it
            docked = page.evaluate(_PANEL_JS)
            floor_right = page.evaluate(
                "document.querySelector('.fp-floor').getBoundingClientRect().right"
            )
            assert (docked["size"], docked["width"], docked["inert"]) == ("dock", 400, False)
            assert docked["left"] >= floor_right + 40, (docked, floor_right)

            _say(page, "compare the runs on the floor")
            page.wait_for_function(_SIZE_IS.format("wide"))
            page.wait_for_function("() => !document.querySelector('.fp-caret')")
            wide = page.evaluate(_PANEL_JS)
            assert (wide["width"], wide["inert"], wide["focus"]) == (
                760,
                True,
                "Message to the agent",
            ), wide
            assert wide["right"] == docked["right"], (wide, docked)
            assert panel.locator(".codaf-table").last.locator("th").count() == 5
            page.wait_for_timeout(500)  # the stretch's clip-path reveal has landed
            page.screenshot(path=str(shots / f"210-agent-wide-1440x900-{theme}.png"))

            # A later narrow reply brings it back to the dock
            _say(page, "thanks")
            page.wait_for_function(_SIZE_IS.format("dock"))
            last = panel.locator(".fp-turn[data-kind=agent]").last.inner_text()
            assert "Glad that helps." in last, last
            assert page.evaluate(_PANEL_JS)["inert"] is False
            page.screenshot(path=str(shots / f"210-agent-dock-1440x900-{theme}.png"))
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()

            # Phone: the pill rests along the bottom, typing opens the bottom sheet
            ctx, page = _open_page(
                browser, origin, seen, VIEWS["390x844"], theme, "/#floor", _PAST_FIRST_RUN
            )
            page.wait_for_function(_NEXT_SETTLED_JS)
            panel = page.get_by_role("complementary", name="Agent")
            pill = page.evaluate(_PANEL_JS)
            assert pill["size"] == "pill" and pill["top"] > 844 - 200, pill
            page.get_by_role("textbox", name="Message to the agent").click()
            page.keyboard.type("c")
            page.wait_for_function(_SIZE_IS.format("dock"))
            sheet = page.evaluate(_PANEL_JS)
            assert (sheet["left"], sheet["width"], sheet["top"]) == (0, 390, 116), sheet
            assert sheet["inert"] is True and sheet["focus"] == "Message to the agent", sheet
            panel.locator(".codaf-table").last.wait_for()
            assert page.evaluate("document.documentElement.scrollWidth <= 390")
            page.screenshot(path=str(shots / f"210-agent-sheet-390x844-{theme}.png"))
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()
        _check_view_switch_378(browser, origin, seen, shots, gateway.release)
        browser.close()

    # The same page on a build without developer mode, as a Marketplace install runs it (#378)
    readers = _Readers(monkeypatch)
    partner = tmp_path / "partner"
    partner.mkdir()
    with (
        _live_floor(
            pg_dsn,
            partner,
            monkeypatch,
            components={"main_agent": _main_agent_slot(_panel_gateway(), developer_mode=False)},
            broker_override=broker,
            developer_mode=False,
        ) as origin,
        sync_playwright() as p,
    ):
        browser = p.chromium.launch(
            executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
        )
        _check_partner_build_378(browser, origin, seen, shots)
        files_api, client = FilesApi(), volumes._client
        monkeypatch.setattr(volumes, "_client", lambda token, _: client(token, files_api))
        monkeypatch.setenv("DATABRICKS_HOST", "workspace.example.com")
        _check_validation_screens_379(
            browser, origin, seen, shots, pg_dsn, files_api, readers
        )
        browser.close()
    seen.assert_clean()


# --- The Agent sheet (S5, #223) ---------------------------------------------------------------

_LINT_MD = b"---\nname: cuj-lint\ndescription: Lint rules for partner repos\n---\n\n<b>Run ruff</b> [first](https://evil.example)\n"

# Nothing in the sheet spills past its panel, and the panel never scrolls sideways
_SHEET_VIOLATIONS_JS = """() => {
    const panel = document.querySelector('.fp-overlay-panel');
    const b = panel.getBoundingClientRect();
    const out = [];
    for (const el of panel.querySelectorAll('*')) {
        const r = el.getBoundingClientRect();
        if (r.width === 0 && r.height === 0) continue;
        if (r.left < b.left - 1 || r.right > b.right + 1) {
            out.push(`${el.className?.baseVal ?? el.className ?? el.tagName}: `
                + `${(el.textContent || '').trim().slice(0, 40)}`);
        }
    }
    if (panel.scrollWidth > panel.clientWidth) out.push('the sheet scrolls sideways');
    return out;
}"""


def _skills_state(pg_dsn: str) -> dict[str, Any]:
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        settings = db.execute(
            "SELECT catalog, schema_name, vendored_status FROM codaf.skills_settings"
        ).fetchone()
        additions = db.execute(
            "SELECT skill_name, status, published_name, bundle_sha256 FROM codaf.skill_additions"
        ).fetchall()
    return {"settings": settings, "additions": additions}


def test_floor_agent_sheet_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import expect, sync_playwright

    from codaf.skills.bundle import bundle_from_files
    from codaf.skills.service import SkillsAccess
    from skills_support import FakeUc
    from test_skills_api_187 import _Provider

    uc = FakeUc()
    access = SkillsAccess(
        provider=_Provider(True), workspace_host="https://ws.example", transport=uc.transport()
    )
    shots = _shots(tmp_path)
    with _live_floor(pg_dsn, tmp_path, monkeypatch, {"skills_access": access}) as origin:
        seen = _Seen()
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
            )
            for theme in THEMES:
                for name, size in views(VIEWS).items():
                    ctx, page = _open_page(browser, origin, seen, size, theme, "/#floor/agent")
                    sheet = page.get_by_role("dialog", name="Agent")
                    sheet.get_by_role("group", name="Added by you").wait_for()
                    violations = page.evaluate(_SHEET_VIOLATIONS_JS)
                    assert violations == [], f"Sheet overflow in {name}: {violations[:5]}"
                    assert page.locator(".fp-next-action").count() <= 1, name
                    page.screenshot(path=str(shots / f"223-agent-{name}-{theme}.png"))
                    seen.csp.extend(page.evaluate("window.__csp"))
                    ctx.close()

            ctx, page = _open_page(
                browser, origin, seen, VIEWS["1440x900"], "light", "/#floor/agent"
            )
            sheet = page.get_by_role("dialog", name="Agent")
            said = sheet.locator(".fp-sheet-said").first

            # #264: the built-in skills are in use before any catalog, with nothing to turn on
            expect(sheet.locator(".fp-rack-slot[data-status=in_use]")).to_have_count(57)
            expect(sheet.locator(".fp-rack-slot[data-status=off]")).to_have_count(0)
            expect(sheet.get_by_role("button", name="Turn on built-in skills")).to_have_count(0)

            # Where skills are stored: open by default while unchosen; the schema is the owner's
            sheet.get_by_role("textbox", name="Catalog").fill("main")
            sheet.get_by_role("button", name="Save", exact=True).click()
            expect(said).to_have_text("Saved.")
            expect(sheet.locator(".fp-where-value")).to_have_text("main.partyfact_owner_201")

            # Add a skill: an upload, checked, then read as plain text and approved
            sheet.get_by_role("button", name="Add a skill").click()
            sheet.get_by_label("A .zip that contains SKILL.md, or a SKILL.md file").set_input_files(
                {"name": "SKILL.md", "mimeType": "text/markdown", "buffer": _LINT_MD}
            )
            sheet.get_by_role("button", name="Check skill").click()
            review = sheet.get_by_role("article", name="cuj-lint")
            expect(review.get_by_role("heading", name="cuj-lint")).to_be_focused()
            expect(review.locator("pre")).to_contain_text("<b>Run ruff</b> [first](https://evil.example)")
            assert review.locator("a, b, img").count() == 0
            expect(review.locator(".fp-review-state").last).to_have_text(
                "What you see here is exactly what you would approve."
            )
            page.screenshot(path=str(shots / "223-agent-review-1440x900-light.png"))
            review.get_by_role("button", name="Approve", exact=True).click()
            expect(said).to_have_text("Added cuj-lint. It applies from the next run.")
            added = sheet.get_by_role("group", name="Added by you")
            expect(added.locator("li", has_text="cuj-lint")).to_contain_text("In use")

            # Pause new runs: the switch holds across a reload, because the server holds it
            sheet.get_by_role("switch", name="Pause new runs").click()
            expect(sheet.get_by_role("switch", name="Pause new runs")).to_have_attribute(
                "aria-checked", "true"
            )
            page.reload(wait_until="networkidle")
            reloaded = page.get_by_role("dialog", name="Agent")
            expect(reloaded.get_by_role("switch", name="Pause new runs")).to_have_attribute(
                "aria-checked", "true"
            )
            page.screenshot(path=str(shots / "223-agent-done-1440x900-light.png"))

            # New conversation (#303, in place of #236's memory reset): asked first; with nothing
            # said yet it is already fresh, and says so (the first session CUJ starts one)
            memory = reloaded.get_by_role("region", name="Memory")
            memory.get_by_role("button", name="New conversation…").click()
            ask = memory.get_by_role("group", name="Start a new conversation?")
            expect(ask).to_contain_text("It stays under Earlier conversations in Agent settings")
            expect(ask.get_by_role("button", name="Cancel")).to_be_focused()
            page.screenshot(path=str(shots / "303-sheet-ask-1440x900-light.png"))
            ask.get_by_role("button", name="Start new conversation").click()
            expect(memory.locator(".fp-sheet-said")).to_have_text(
                "This conversation has no messages yet, so it's already fresh."
            )
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()
            browser.close()

        state = _skills_state(pg_dsn)
    reviewed = bundle_from_files([("SKILL.md", _LINT_MD)]).sha256
    # Only the owner's added skill reached their catalog: the built-ins were never published
    assert state["settings"] == ("main", "partyfact_owner_201", None)
    assert state["additions"] == [
        ("cuj-lint", "published", "main.partyfact_owner_201.cuj-lint", reviewed)
    ]
    assert set(uc.skills) == {"main.partyfact_owner_201.cuj-lint"}
    seen.assert_clean()


# --- The first session (S6 #224, extended end to end in S9 #249) ------------------------------
# connect -> ask -> approve -> watch -> step in -> collect, on an empty install: the Floor's
# first-run tutorial on the live backend, the real worker loop, Gate, BundleChecker and publisher.
# The Sandbox, the agent in it, the model and GitHub are the fakes; nothing else is.

# The send button sits on the detector's core (Launch's composition): centre to centre, in px
_VERTEX_ON_CORE_JS = """() => {
    const v = document.querySelector('.fp-beam .fp-vertex').getBoundingClientRect();
    const d = document.querySelector('.fp-first-ghost .pf-det').getBoundingClientRect();
    return Math.max(Math.abs(v.left + v.width / 2 - (d.left + d.width / 2)),
                    Math.abs(v.top + v.height / 2 - (d.top + d.height / 2)));
}"""

FIRST_REPO = "acme/connector"
FIRST_PR = f"https://github.com/{FIRST_REPO}/pull/7"
# The call PartyFact's guard stops in the first attempt (approvable: plain to read) and the
# agent's reason for it, hostile on purpose: the card shows both as text, never as markup
STEP_IN = "rm -rf /tmp/pf-cuj-249-scratch"
STEP_IN_WHY = "<img src=x onerror=window.__xss=1> clean up the scratch dir"
SESSION_ID = "3f2b8c1e-0a4d-4e6f-9b7a-1c2d3e4f5a6b"
# The workspace's Omnigent ids for the first attempt (#217), as its wrapper records them
OMNI_HOST = "a" * 32
OMNI_SESSION = "2191518998662205"
OMNI_WORKSPACE_ID = "6051921418418893"
WS = "dbc-cuj-249.cloud.databricks.com"


def _station_is(station: str, state: str) -> str:
    return (
        f"() => document.querySelector('.fp-first-station[data-station={station}]')"
        f"?.dataset.state === '{state}'"
    )


def _glance(page: Any) -> None:
    """The owner comes back to the tab: the Floor re-reads at once (useLiveRefresh's focus
    refetch) instead of at the next 15 s poll."""
    page.evaluate("window.dispatchEvent(new Event('focus'))")


def _until(page: Any, js: str, *, timeout_s: float = 20) -> None:
    """Glances at the Floor until ``js`` holds (each glance is one real re-read of the views)."""
    for _ in range(int(timeout_s / 1.25)):
        _glance(page)
        page.wait_for_timeout(1_250)
        if page.evaluate(js):
            return
    raise AssertionError(f"the Floor never showed {js}")


class _RunFolders:
    """The Workspace run folders: the dispatcher reads them and the fake agent writes them."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.written: dict[str, bytes] = {}

    async def read_file(self, path: str, *, max_bytes: int) -> bytes | None:
        return self.files.get(path)

    async def write_file(self, path: str, data: bytes) -> None:
        self.written[path] = data


class _FirstSessionAgent:
    """The agent in the run's Sandboxes. The first attempt works until the test lets it go, then
    pf-guard denies it ``STEP_IN`` and it pauses (exit 42, its session saved). The resumed
    second attempt commits ``src/health.py`` on the pinned base and finishes."""

    def __init__(self, origin: Any, folders: _RunFolders) -> None:
        self.origin, self.folders = origin, folders
        self.release = threading.Event()
        self.launches: list[tuple[str, str]] = []  # (pid, base sha)
        self._first: str | None = None  # the first attempt's run folder

    def __call__(self, call: Any) -> Any:
        from codaf.interfaces.sandbox import ExecResult

        files = self.folders.files
        if "pf-launch" in call.argv:
            base_sha, branch, run_folder = call.argv[8], call.argv[9], call.argv[10]
            pid = str(4242 + len(self.launches))
            self.launches.append((pid, base_sha))
            if self._first is None:
                self._first = run_folder
            else:
                bundle, sha = self.origin.agent_bundle(branch, {"src/health.py": "OK = True\n"})
                files[f"{run_folder}/result.bundle"] = bundle.read_bytes()
                result = {"status": "ok", "exit_code": 0, "timed_out": False,
                          "bundle_sha256": sha, "summary": "Added src/health.py and a test."}
                files[f"{run_folder}/result.json"] = json.dumps(result).encode()  # last
            return ExecResult(exit_code=0, stdout=f"{pid}\n", stderr="")
        if call.argv[:2] == ("kill", "-0"):
            if call.argv[2] == "4242":
                if not self.release.is_set():
                    return ExecResult(exit_code=0, stdout="", stderr="")  # still working
                self._pause(self._first or "")
            return ExecResult(exit_code=1, stdout="", stderr="")
        return None

    def _pause(self, run_folder: str) -> None:
        files = self.folders.files
        if f"{run_folder}/result.json" in files:
            return
        denied = {"tool": "Bash", "command": STEP_IN, "reason": STEP_IN_WHY, "sha256": "f" * 64,
                  "approvable": True}
        files[f"{run_folder}/approval_requests.jsonl"] = (json.dumps(denied) + "\n").encode()
        files[f"{run_folder}/session.jsonl"] = b'{"type":"user"}\n'
        files[f"{run_folder}/session.json"] = json.dumps(
            {"harness": "claude", "session_id": SESSION_ID,
             "relative_path": f"-x/{SESSION_ID}.jsonl"}
        ).encode()
        files[f"{run_folder}/wip.bundle"] = b"# v2 git bundle\n"
        paused = {"status": "awaiting_input", "exit_code": 42, "session_id": SESSION_ID,
                  "question": "PartyFact's guard blocked a call", "approval_requests": 1}
        files[f"{run_folder}/result.json"] = json.dumps(paused).encode()  # last


def _first_session_rig(tmp_path: Path, pg_dsn: str) -> dict[str, Any]:
    """The runtime slots the first session fills with fakes, plus the fakes to inspect."""
    from tests.agentbricks_support import FakeGateway, text, tool_call
    from tests.fake_sandbox import InMemorySandboxClient

    from codaf.execution.sandbox import SandboxDispatcher
    from codaf.interfaces.credentials import BrokerCredentialProvider
    from codaf.interfaces.worker import (
        AGENT_BINARIES,
        REQUIRED_PREFLIGHT_CHECKS,
        PreflightCheck,
        PreparedWorker,
    )
    from codaf.publisher.run_publisher import OriginRepoCache, RunPublisher
    from test_run_publisher_145 import _GitHub, _Origin

    class _GitHubApi(_GitHub):
        """The Git Data API the publisher writes through, plus the PR state the worker reads."""

        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.method == "GET" and request.url.path.endswith("/pulls/7"):
                return httpx.Response(200, json={"number": 7, "state": "open", "merged": False})
            return super().__call__(request)

    (tmp_path / "origin-src").mkdir()
    origin = _Origin(tmp_path / "origin-src")
    folders = _RunFolders()
    agent = _FirstSessionAgent(origin, folders)
    github = _GitHubApi()
    clients: list[Any] = []
    gateway = FakeGateway(
        [
            tool_call("dispatch_run", {"repo": FIRST_REPO, "intent": "check the User-Agent"}),
            text("Drafted one run on acme/connector. Approve it in Needs you to start."),
        ]
    )

    class _Prepare:
        """Every check passes; ``harden`` lets the real worker make a reusable Sandbox (#290)."""

        async def __call__(self, _client: Any, attempt: Any) -> Any:
            checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
            return PreparedWorker(attempt, checks, AGENT_BINARIES[attempt.harness])

        async def harden(self, _client: Any, attempt: Any, *, warehouse_id: Any = None) -> Any:
            from codaf.execution.reusable import Hardening

            return Hardening(attempt.attempt_id, attempt.run_id, attempt.run_folder,
                             "abcdef0123456789", "0" * 64, "6d6ef6f7-79d5-4c78-9f1b-e84542c136cf")

    _prepare = _Prepare()

    def _sandbox_client(ctx: Any) -> Any:
        client = InMemorySandboxClient(credential_provider=BrokerCredentialProvider(ctx.broker))
        client.add_exec_handler(agent)
        clients.append(client)
        return client

    async def found(slug: str) -> Any:
        from codaf.github.public_repo import PublicRepo

        return PublicRepo("found", slug, "main")

    components = {
        "sandbox_client": _sandbox_client,
        "prepare_worker": lambda ctx: _prepare,
        "target_resolver": lambda ctx: SandboxDispatcher(
            client=ctx.sandbox_client,
            credentials=BrokerCredentialProvider(ctx.broker),
            prepare_worker=ctx.prepare_worker,
            run_folder_reader=folders,
            # WorkerAttempt needs https; the loopback IdP is http (the fake Sandbox never calls it)
            workspace_host="https://ws-249.cloud.databricks.com",
            owner_workspace_user=ctx.owner_workspace_user,
            poll_interval_seconds=0.05,
        ),
        "publisher": lambda ctx: RunPublisher(
            vault=ctx.github_vault,
            origins=OriginRepoCache(
                tmp_path / "origins", url_for=lambda r: str(origin.bare), allow_file_protocol=True
            ),
            transport=httpx.MockTransport(github),
        ),
        "main_agent": _main_agent_slot(gateway, repo_lookup=found),
    }
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute("DROP SCHEMA IF EXISTS agentbricks CASCADE")
    return {"components": components, "origin": origin, "agent": agent, "github": github,
            "clients": clients, "gateway": gateway}


def _omni_registers(pg_dsn: str) -> None:
    """The first attempt's wrapper registers its Omnigent host and session (#217)."""
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute(
            "UPDATE codaf.sandbox_attempts SET omni_host_id = %s, omni_session_id = %s",
            (OMNI_HOST, OMNI_SESSION),
        )


def _first_session_rows(pg_dsn: str) -> dict[str, Any]:
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        runs = db.execute(
            "SELECT attempt, state, pr_url, base_sha FROM codaf.runs ORDER BY attempt"
        ).fetchall()
        calls = db.execute(
            "SELECT command, status FROM codaf.run_approval_requests"
        ).fetchall()
        intake = db.execute("SELECT state FROM codaf.intake").fetchall()
    return {"runs": [tuple(r) for r in runs], "calls": [tuple(c) for c in calls],
            "intake": [i[0] for i in intake]}


# The pill, measured from the layout viewport a fixed element sits in (no scrollbar)
_PILL_JS = """() => {
    const p = document.querySelector('.fp-agent');
    const r = p.getBoundingClientRect();
    const de = document.documentElement;
    return {size: p.dataset.size, width: Math.round(r.width), top: Math.round(r.top),
            left: Math.round(r.left), right: Math.round(de.clientWidth - r.right),
            bottom: Math.round(de.clientHeight - r.bottom), inline: p.style.right,
            gliding: p.style.transform !== '', spot: localStorage.getItem('pf-agent-pill-spot')};
}"""
_PILL_AT_REST = "() => document.querySelector('.fp-agent').style.transform === ''"
# A real double-click on the pill's frame (the foot's padding, beside the field), then whether
# it is gliding, once React has committed
_DBLCLICK_FRAME_JS = """async () => {
    const p = document.querySelector('.fp-agent');
    const r = p.getBoundingClientRect();
    const [x, y] = [r.left + 4, r.top + 60];
    const at = document.elementFromPoint(x, y);
    if (!at || at.closest('.fp-composer, button')) return 'not the frame';
    at.dispatchEvent(new MouseEvent('dblclick', {bubbles: true, cancelable: true, detail: 2,
                                                 clientX: x, clientY: y}));
    await new Promise((resolve) => setTimeout(resolve));
    return p.style.transform !== '';
}"""
# The end of a focused bay's phone sheet, scrolled all the way down, and the pill's top
_SHEET_END_JS = """() => {
    const sheet = document.querySelector('.fp-run[data-focused]');
    sheet.scrollTop = sheet.scrollHeight;
    const ends = [...sheet.querySelectorAll('*')].map((el) => el.getBoundingClientRect())
        .filter((r) => r.width > 0 && r.height > 0).map((r) => r.bottom);
    return {end: Math.max(...ends),
            pill: document.querySelector('.fp-agent').getBoundingClientRect().top};
}"""


def _check_floating_composer_265(browser: Any, origin: str, seen: _Seen, shots: Path) -> None:
    """The agent composer floats (#265). Closed, it rests in the window's own bottom-right
    corner, never the dock gutter's. The owner drags it by its frame (never from the field); it
    stays in the window as that resizes and is remembered; the grip's arrow keys move it; a
    double-click on the frame, or Reset position, glides it back (no glide under reduced
    motion). Opened, it is the dock as ever. On a phone it rests along the bottom, ignores a
    stored spot, and the end of a focused bay's sheet stays clear of it."""
    closed = f"{_PAST_FIRST_RUN}; window.localStorage.setItem('pf-agent-panel', 'pill')"
    desktops = {"1440x900": (1440, 900), "2560x1440": (2560, 1440)}
    for theme in THEMES:
        for name, size in (desktops if FULL_MATRIX else {"1440x900": desktops["1440x900"]}).items():
            ctx, page = _open_page(browser, origin, seen, size, theme, "/#floor", closed)
            page.wait_for_function(_NEXT_SETTLED_JS)
            page.locator(".fp-agent-preview").wait_for()  # the pill has its full height
            pill = page.evaluate(_PILL_JS)
            # 24 px from the window's edges at any width (it was the dock gutter's corner)
            assert (pill["size"], pill["right"], pill["bottom"], pill["width"]) == (
                "pill", 24, 24, 360
            ), (name, pill)
            page.screenshot(path=str(shots / f"265-corner-{name}-{theme}.png"))
            if name != "1440x900":
                seen.csp.extend(page.evaluate("window.__csp"))
                ctx.close()
                continue

            # From the field it never moves: that drag selects text
            field = page.get_by_role("textbox", name="Message to the agent").bounding_box()
            assert field is not None
            page.mouse.move(field["x"] + 40, field["y"] + 12)
            page.mouse.down()
            page.mouse.move(field["x"] - 260, field["y"] - 188, steps=6)
            page.mouse.up()
            assert page.evaluate(_PILL_JS)["right"] == 24
            # By the grip: it follows the pointer and is kept for this browser
            grip = page.get_by_role("button", name="Move the agent composer")
            box = grip.bounding_box()
            assert box is not None
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x - 600, y - 400, steps=12)
            page.mouse.up()
            moved = page.evaluate(_PILL_JS)
            assert abs(moved["right"] - 624) <= 1 and abs(moved["bottom"] - 424) <= 1, moved
            assert moved["spot"] is not None, moved
            page.screenshot(path=str(shots / f"265-dragged-{name}-{theme}.png"))
            page.reload(wait_until="networkidle")
            page.wait_for_function(_NEXT_SETTLED_JS)
            page.locator(".fp-agent-preview").wait_for()
            again = page.evaluate(_PILL_JS)
            assert (again["right"], again["bottom"]) == (moved["right"], moved["bottom"]), again
            # A smaller window keeps all of it inside, under the bar; a bigger one gives it back
            # (the panel re-reads the window on its resize event, a render later)
            page.set_viewport_size({"width": 900, "height": 600})
            page.wait_for_function(
                f"() => {{ const p = ({_PILL_JS})(); return Math.min(p.left, p.right, p.bottom)"
                " >= 16 && p.top >= 56 + 16 && window.innerWidth === 900; }"
            )
            page.set_viewport_size({"width": size[0], "height": size[1]})
            page.wait_for_function(f"() => ({_PILL_JS})().right === {moved['right']}")
            # The grip's arrow keys: 8 px a press, 64 with Shift
            grip.focus()
            page.keyboard.press("ArrowLeft")
            page.keyboard.press("Shift+ArrowUp")
            page.wait_for_function(_PILL_AT_REST)
            keyed = page.evaluate(_PILL_JS)
            assert (keyed["right"], keyed["bottom"]) == (moved["right"] + 8, moved["bottom"] + 64)
            # A double-click on the frame (beside the field) glides it back to the corner. Sent
            # and read in one evaluate, so a slow round trip can't miss the 420 ms glide
            assert page.evaluate(_DBLCLICK_FRAME_JS) is True
            page.wait_for_function(_PILL_AT_REST)
            home = page.evaluate(_PILL_JS)
            assert (home["right"], home["bottom"], home["inline"], home["spot"]) == (
                24, 24, "", None
            ), home
            # Reduced motion: Reset position puts it back at once, and focus stays on the grip
            page.emulate_media(reduced_motion="reduce")
            grip.press("Shift+ArrowLeft")
            page.get_by_role("button", name="Reset position").click()
            reset = page.evaluate(_PILL_JS)
            assert (reset["right"], reset["gliding"], reset["spot"]) == (24, False, None), reset
            assert page.evaluate("document.activeElement.getAttribute('aria-label')") == (
                "Move the agent composer"
            )
            page.emulate_media(reduced_motion="no-preference")
            # Opened, it is the dock where it always was: the spot is the pill's alone
            grip.press("Shift+ArrowLeft")
            page.get_by_role("textbox", name="Message to the agent").press_sequentially("h")
            page.wait_for_function(_SIZE_IS.format("dock"))
            assert page.evaluate(_PILL_JS)["inline"] == ""
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()

        # Phone: along the bottom, no grip, a stored spot ignored; a focused bay's sheet ends
        # clear of it (it scrolls under the pill, its last line never stays there)
        kept = json.dumps({"x": "left", "dx": 40, "y": "top", "dy": 100})
        spot = f"window.localStorage.setItem('pf-agent-pill-spot', '{kept}')"
        ctx, page = _open_page(
            browser, origin, seen, VIEWS["390x844"], theme, "/#floor", f"{closed}; {spot}"
        )
        page.wait_for_function(_NEXT_SETTLED_JS)
        pill = page.evaluate(_PILL_JS)
        assert (pill["left"], pill["right"], pill["bottom"], pill["inline"]) == (
            12, 12, 12, ""
        ), pill
        assert page.locator(".fp-agent-grip").count() == 0
        page.locator("section[data-section=shipped] .fp-run-open").first.click()
        page.locator(".fp-run[data-focused]").wait_for()
        sheet = page.evaluate(_SHEET_END_JS)
        assert sheet["end"] <= sheet["pill"], sheet
        page.wait_for_function(  # the detail's fade-in has landed
            "() => document.querySelector('.fp-run[data-focused]')"
            ".getAnimations({subtree: true}).length === 0"
        )
        page.screenshot(path=str(shots / f"265-phone-focused-390x844-{theme}.png"))
        seen.csp.extend(page.evaluate("window.__csp"))
        ctx.close()


# The conveyor (#293): the belts drawn on rows, the belts switched on, and what really animates.
# A row's working belt is seven animations (its tread, five rollers and the work piece); the
# Working header's small one is its tread alone.
_BELTS_JS = """() => ({
  rows: document.querySelectorAll('.fp-row .fp-belt').length,
  live: document.querySelectorAll('.fp-belt[data-live]').length,
  running: document.getAnimations()
    .filter((a) => (a.animationName || '').startsWith('fp-belt-')).length,
})"""
_NO_BELT_LIVE = "() => document.querySelector('.fp-belt[data-live]') === null"

_ARCHIVED_ROW = "section[data-section=archive] li.fp-archive-row"
_ARCHIVE_CHAIN = re.compile(r"^Archive run \d+ and its other attempt$")
_ARCHIVED_SAID = re.compile(r"^Run \d+ and its other attempt are in the Archive\.$")
_NOTHING_ARCHIVED = "Nothing is archived. Finished runs you archive wait here."
_RESTORED_SAID = re.compile(r"^Run \d+ and its other attempt are back on the Floor\.$")


_PREFER = "Prefer same Sandbox when available"


def _check_sandboxes_290(browser: Any, origin: str, seen: _Seen, shots: Path) -> None:
    """The Agent sheet's Sandboxes (#290, #318) on the live backend: one switch, Prefer same
    Sandbox when available, off by default; turning it on opens the picker and writes nothing; a
    reusable Sandbox is created (the real worker creates and hardens it on the fake Sandbox
    client), picked, stopped (its files kept), then deleted behind the hold, the only way one is
    ever deleted. The setting falls back to a new one each run, and the switch goes off."""
    from playwright.sync_api import expect

    def sandboxes(page: Any) -> Any:
        return page.get_by_role("dialog", name="Agent").get_by_role("region", name="Sandboxes")

    ctx, page = _open_page(
        browser, origin, seen, VIEWS["1440x900"], "light", "/#floor/agent", _PAST_FIRST_RUN
    )
    section = sandboxes(page)
    prefer = section.get_by_role("switch", name=_PREFER)
    expect(prefer).not_to_be_checked()
    expect(section).to_contain_text(
        "New runs join this Sandbox when there's room, each in its own folder. Otherwise they"
        " get their own."
    )
    prefer.click()
    expect(prefer).to_be_checked()
    expect(section).to_contain_text("No reusable Sandbox yet.")
    said = section.locator(".fp-sheet-said")
    section.get_by_role("button", name="Create a reusable Sandbox").click()
    expect(said).to_have_text("Creating a reusable Sandbox. It takes about half a minute.")
    row = section.get_by_role("list", name="Reusable Sandboxes").get_by_role("listitem")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Running", timeout=30_000)  # the worker hardened it
    expect(row).to_contain_text("0 of 4 in use")  # active_runs out of capacity (#315)
    name = row.locator(".fp-box-name").inner_text()
    # The radio follows the server: checked once the setting is saved and read again
    row.get_by_role("radio").click()
    expect(said).to_have_text(f"New runs join Sandbox {name} when there's room.")
    expect(row.get_by_role("radio")).to_be_checked()
    ctx.close()

    # As the owner sees it on any screen: on, picked, running, with Stop and Delete
    for theme in THEMES:
        for view, size in views(VIEWS).items():
            ctx, pg = _open_page(
                browser, origin, seen, size, theme, "/#floor/agent", _PAST_FIRST_RUN
            )
            expect(sandboxes(pg).get_by_role("switch", name=_PREFER)).to_be_checked()
            box = sandboxes(pg).get_by_role("list", name="Reusable Sandboxes")
            expect(box.get_by_role("radio")).to_be_checked()
            violations = pg.evaluate(_SHEET_VIOLATIONS_JS)
            assert violations == [], f"Sheet overflow in {view}: {violations[:5]}"
            sandboxes(pg).scroll_into_view_if_needed()
            pg.screenshot(path=str(shots / f"318-sandboxes-{view}-{theme}.png"))
            seen.csp.extend(pg.evaluate("window.__csp"))
            ctx.close()

    ctx, page = _open_page(
        browser, origin, seen, VIEWS["1440x900"], "light", "/#floor/agent", _PAST_FIRST_RUN
    )
    section = sandboxes(page)
    said = section.locator(".fp-sheet-said")
    row = section.get_by_role("list", name="Reusable Sandboxes").get_by_role("listitem")
    row.get_by_role("button", name="Stop").click()
    expect(said).to_have_text(f"Stopped {name}. Its files stay; the next run starts it again.")
    expect(row).to_contain_text("Stopped · the next run starts it again")
    row.get_by_role("button", name="Delete Sandbox").click()
    expect(row).to_contain_text(f"Delete {name}? Its files go with it")
    page.screenshot(path=str(shots / "318-sandboxes-delete-1440x900-light.png"))
    row.get_by_role("button", name="Hold to delete").click()
    row.get_by_role("button", name="Confirm delete").click()
    expect(said).to_have_text(f"Deleted {name} and its files.")
    expect(section.get_by_role("switch", name=_PREFER)).not_to_be_checked()
    seen.csp.extend(page.evaluate("window.__csp"))
    ctx.close()


# The run view's chat block as the be- PR will send it (#312): the backend sends `chat: null`
# today, so the page is handed one through the browser. The writes reach the real routes.
_FLOOR_READS = re.compile(r"/api/floor(/runs/[^/?]+)?(\?.*)?$")
_CHAT_ROW = "section[data-section=shipped] li.fp-run[data-chat=open]"
_REFUSED = "Failed to load resource: the server responded with a status of 409 (Conflict)"
# A phone's focused bay is a fixed sheet over the Floor: what is in it stays in it, and neither
# it nor the page scrolls sideways
_BAY_VIOLATIONS_JS = """() => {
    const bay = document.querySelector('.fp-run[data-focused]');
    const b = bay.getBoundingClientRect();
    const out = [];
    for (const el of bay.querySelectorAll('*')) {
        const r = el.getBoundingClientRect();
        if (r.width === 0 && r.height === 0) continue;
        if (r.left < b.left - 1 || r.right > b.right + 1) {
            out.push(`${el.className?.baseVal ?? el.className ?? el.tagName}: `
                + `${(el.textContent || '').trim().slice(0, 40)}`);
        }
    }
    if (bay.scrollWidth > bay.clientWidth) out.push('the bay scrolls sideways');
    const doc = document.documentElement;
    if (doc.scrollWidth > doc.clientWidth) out.push('the page scrolls sideways');
    return out;
}"""


def _open_chat(run: dict[str, Any], omni: str) -> None:
    """The shipped run with its chat open, its Omni session live, and one push from the chat on
    top of the updates the backend reports (its first publish, #313)."""
    at = run["ended_at"]
    pushed = datetime.now(UTC).isoformat()
    run["omni_session"] = {"state": "live", "url": omni, "ended_at": None}
    run["chat"] = {
        "state": "open", "opened_at": at, "closes_at": None, "closed_reason": None,
        "can_close": True, "close_blocked_reason": None, "worker_busy": False,
        "can_message": True, "message_blocked_reason": None, "latest_message": None,
        "latest_reply": {
            "run_id": run["run_id"], "at": pushed,
            "text": "Added the User-Agent to the retry path too. All tests pass.",
        },
        "last_push_at": pushed, "push_held_reason": None, "follow_up_prs": [],
    }
    run["updates"] = [
        {
            "at": pushed, "done": "Sends the partner User-Agent on retries. 2 files changed.",
            "you": "Check the header name before merging.",
            "matters": [
                {"kind": "dependency", "text": "Updates a dependency (httpx 0.27 -> 0.28)"}
            ],
        },
        *(run.get("updates") or []),
    ]


def _check_open_chat_316(browser: Any, origin: str, seen: _Seen, shots: Path) -> None:
    """An open worker chat on the shipped run (#316, #317, #319). Live, the backend reports no
    chat, so the row has none of it: no dead link, no Close, no bubble. With the chat block the
    be- PR will send, the row says "Shipped · chat open" with Chat in Omni and when it last
    pushed; Close and Send reach today's real routes, which answer 409, and the row and the
    bubble say so in the backend's words, Close still there and the text kept; the open bay
    leads with the update summaries."""
    from playwright.sync_api import expect

    omni = f"https://{WS}/omnigent/c/{OMNI_SESSION}?o={OMNI_WORKSPACE_ID}"

    def with_chat(route: Any) -> None:
        resp = route.fetch()
        body = resp.json()
        for run in body.get("runs", [body]):
            if run.get("pr"):
                _open_chat(run, omni)
        route.fulfill(response=resp, json=body)

    desk = VIEWS["1440x900"]
    ctx, page = _open_page(browser, origin, seen, desk, "light", "/#floor", _PAST_FIRST_RUN)
    page.wait_for_function(_NEXT_SETTLED_JS)
    shipped = page.locator("section[data-section=shipped] li.fp-run")
    expect(shipped.first).to_be_visible()
    assert shipped.first.get_attribute("data-chat") is None
    for absent in (".fp-chat-links", ".fp-chat-close", ".fp-bubble-toggle", "[data-link=chat]"):
        assert page.locator(absent).count() == 0, absent
    ctx.close()

    ctx, page = _open_page(browser, origin, seen, desk, "light", "/#floor", _PAST_FIRST_RUN)
    page.route(_FLOOR_READS, with_chat)
    page.reload(wait_until="networkidle")
    page.wait_for_function(_NEXT_SETTLED_JS)
    row = page.locator(_CHAT_ROW)
    expect(row).to_contain_text("Shipped · chat open")
    chat = row.get_by_role("link", name="Chat in Omni (opens in a new tab)")
    assert chat.get_attribute("href") == omni
    expect(row.locator(".fp-chat-pushed")).to_contain_text(re.compile(r"^PR updated \d\d:\d\d$"))
    logged = len(seen.console)
    close = row.get_by_role("button", name=re.compile(r"^Close run \d+'s chat$"))
    with page.expect_response(lambda r: r.url.endswith("/close")) as closed:
        close.click()
    assert closed.value.status == 409
    expect(row.locator(".fp-chat-close [role=status]")).to_have_text("This run has no open chat.")
    expect(close).to_be_enabled()
    expect(chat).to_be_visible()
    row.get_by_role("button", name=re.compile(r"^Message the worker: run \d+$")).click()
    bubble = page.get_by_role("group", name=re.compile(r"^Message the worker, run \d+$"))
    field = bubble.get_by_role("textbox", name="Message the worker")
    expect(field).to_be_focused()
    field.fill("Add the header to the token refresh too.")
    with page.expect_response(lambda r: r.url.endswith("/messages")) as sent:
        field.press("Enter")
    assert sent.value.status == 409
    # The run has no chat in the database (only this page's reads add one), so the real route
    # refuses it in the backend's words (#314)
    expect(bubble.get_by_role("status")).to_have_text(f"Not sent: {messaging.STOPPED}")
    expect(field).to_have_value("Add the header to the token refresh too.")
    page.screenshot(path=str(shots / "316-refused-1440x900-light.png"))
    # Chrome logs each refused write: the only console errors this check allows
    assert seen.console[logged:] == [_REFUSED, _REFUSED], seen.console[logged:]
    del seen.console[logged:]
    seen.csp.extend(page.evaluate("window.__csp"))
    ctx.close()

    # The open bay on any screen: the summaries on top, the bubble beside the worker
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            ctx, pg = _open_page(browser, origin, seen, size, theme, "/#floor", _PAST_FIRST_RUN)
            pg.route(_FLOOR_READS, with_chat)
            pg.reload(wait_until="networkidle")
            pg.locator(_CHAT_ROW).locator(".fp-run-open").click()
            summary = pg.get_by_role("region", name="What each update did")
            expect(summary.locator("[data-newest] dt")).to_have_text(["Done", "You", "Matters"])
            expect(summary.locator("[data-newest]")).to_contain_text("Check the header name")
            # The first publish's own summary, from the backend (#313), folded under it
            expect(summary.locator("details").first).to_be_visible()
            expect(pg.locator(".fp-detail .fp-bubble")).to_contain_text(
                "Added the User-Agent to the retry path too."
            )
            violations = pg.evaluate(_FLOOR_VIOLATIONS_JS if size[0] > 640 else _BAY_VIOLATIONS_JS)
            assert violations == [], f"Open chat overflow {name}: {violations[:5]}"
            pg.wait_for_timeout(400)  # the bay's entry motion has landed
            pg.screenshot(path=str(shots / f"316-open-chat-{name}-{theme}.png"))
            pg.locator(".fp-detail .fp-bubble").scroll_into_view_if_needed()
            pg.screenshot(path=str(shots / f"317-bubble-{name}-{theme}.png"))
            seen.csp.extend(pg.evaluate("window.__csp"))
            ctx.close()


# #336: a token from before a restart. Live, the CSRF secret now survives one (be-#336), so the
# page is handed this one through the browser and the real middleware refuses it, as an older
# backend did after every redeploy.
_STALE_CSRF = "0" * 64
_ME = re.compile(r"/api/me$")
_CSRF_REFUSED = "Failed to load resource: the server responded with a status of 403 (Forbidden)"
_RESTARTED = "PartyFact restarted. Reload the page to continue."
# The notice stays inside the window and clear of the agent panel (it is outside the Floor's
# column, so _FLOOR_VIOLATIONS_JS does not see it)
_RESTART_FITS_JS = """() => {
    const n = document.querySelector('.fp-restart').getBoundingClientRect();
    const out = [];
    if (n.left < 0 || n.right > window.innerWidth) out.push(`window: ${n.left}-${n.right}`);
    const agent = document.querySelector('.fp-agent');
    const a = agent && agent.getBoundingClientRect();
    const across = a && n.right > a.left && n.left < a.right;
    if (a && a.width && across && n.bottom > a.top && n.top < a.bottom) {
        out.push(`agent panel: ${n.left}-${n.right} over ${a.left}-${a.right}`);
    }
    return out;
}"""
# What is on top at the notice's centre
_ON_TOP_JS = """() => {
    const n = document.querySelector('.fp-restart').getBoundingClientRect();
    const el = document.elementFromPoint(n.left + n.width / 2, n.top + n.height / 2);
    if (el.closest('.fp-overlay')) return 'overlay';
    return el.closest('.fp-restart') ? 'notice' : el.tagName;
}"""


def _check_csrf_restart_336(browser: Any, origin: str, seen: _Seen, shots: Path) -> None:
    """Writes after a restart (#336), in the Message-the-worker bubble where the owner saw it.
    The page holds a token the server refuses: the send is refused by the real CSRF check,
    re-reads /api/me, goes once more and reaches the route (today's 409, in the backend's
    words). When /api/me keeps handing out a refused token, the bubble says PartyFact
    restarted, a notice over the page offers Reload, the header is never named, and Reload
    brings back a page whose writes reach the route."""
    from playwright.sync_api import expect

    omni = f"https://{WS}/omnigent/c/{OMNI_SESSION}?o={OMNI_WORKSPACE_ID}"

    def with_chat(route: Any) -> None:
        resp = route.fetch()
        body = resp.json()
        for run in body.get("runs", [body]):
            if run.get("pr"):
                _open_chat(run, omni)
        route.fulfill(response=resp, json=body)

    def stale_me(route: Any) -> None:
        resp = route.fetch()
        route.fulfill(response=resp, json={**resp.json(), "csrf_token": _STALE_CSRF})

    def send(page: Any, text: str) -> tuple[Any, list[str]]:
        """Send from the chat row's bubble; the bubble and every request the send made."""
        bubble = page.get_by_role("group", name=re.compile(r"^Message the worker, run \d+$"))
        if not bubble.is_visible():
            page.locator(_CHAT_ROW).get_by_role(
                "button", name=re.compile(r"^Message the worker: run \d+$")
            ).click()
        field = bubble.get_by_role("textbox", name="Message the worker")
        field.fill(text)
        made: list[str] = []

        def track(resp: Any) -> None:
            if resp.url.endswith(("/messages", "/api/me")):
                made.append(f"{resp.request.method} {resp.status}")

        page.on("response", track)
        field.press("Enter")
        expect(bubble.get_by_role("status")).to_have_text(re.compile(r"^Not sent: "))
        page.remove_listener("response", track)
        return bubble, made

    # The retry: one refusal, a fresh token, and the write reaches the route
    desk = VIEWS["1440x900"]
    ctx, page = _open_page(browser, origin, seen, desk, "light", "/#floor", _PAST_FIRST_RUN)
    page.route(_FLOOR_READS, with_chat)
    page.route(_ME, stale_me, times=1)
    page.reload(wait_until="networkidle")
    page.wait_for_function(_NEXT_SETTLED_JS)
    logged = len(seen.console)
    bubble, made = send(page, "Add the header to the token refresh too.")
    assert made == ["POST 403", "GET 200", "POST 409"], made
    expect(bubble.get_by_role("status")).to_have_text(f"Not sent: {messaging.STOPPED}")
    assert page.get_by_role("alert").count() == 0
    assert seen.console[logged:] == [_CSRF_REFUSED, _REFUSED], seen.console[logged:]
    del seen.console[logged:]
    seen.csp.extend(page.evaluate("window.__csp"))
    ctx.close()

    # Still refused with the fresh token: plain words and a Reload, on any screen
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            ctx, pg = _open_page(browser, origin, seen, size, theme, "/#floor", _PAST_FIRST_RUN)
            pg.route(_FLOOR_READS, with_chat)
            pg.route(_ME, stale_me)
            pg.reload(wait_until="networkidle")
            pg.wait_for_function(_NEXT_SETTLED_JS)
            logged = len(seen.console)
            bubble, made = send(pg, "Add the header to the token refresh too.")
            assert made == ["POST 403", "GET 200", "POST 403"], made  # retried once, no more
            expect(bubble.get_by_role("status")).to_have_text(f"Not sent: {_RESTARTED}")
            expect(pg.get_by_role("alert")).to_have_text(_RESTARTED)
            reload = pg.locator(".fp-restart").get_by_role("button", name="Reload")
            expect(reload).to_be_visible()
            assert "CSRF" not in pg.locator("body").inner_text().upper()
            violations = pg.evaluate(_FLOOR_VIOLATIONS_JS) + pg.evaluate(_RESTART_FITS_JS)
            assert violations == [], f"Restart notice overflow {name}: {violations[:5]}"
            pg.wait_for_timeout(400)  # the notice's entry has landed
            pg.screenshot(path=str(shots / f"336-restarted-{name}-{theme}.png"))
            assert seen.console[logged:] == [_CSRF_REFUSED] * 2, seen.console[logged:]
            del seen.console[logged:]
            # A sheet or popover is modal: it covers the notice, and closing it shows it again
            pg.locator(".fp-conn").click()
            expect(pg.get_by_role("dialog", name="Connections")).to_be_visible()
            assert pg.evaluate(_ON_TOP_JS) == "overlay"
            pg.wait_for_timeout(400)
            pg.screenshot(path=str(shots / f"336-restarted-connections-{name}-{theme}.png"))
            pg.keyboard.press("Escape")
            expect(pg.get_by_role("dialog", name="Connections")).to_have_count(0)
            assert pg.evaluate(_ON_TOP_JS) == "notice"
            # Reload: a fresh page with a token the server takes, so the write reaches the route
            pg.unroute(_ME)
            with pg.expect_navigation(wait_until="networkidle"):
                reload.click()
            pg.wait_for_function(_NEXT_SETTLED_JS)
            assert pg.get_by_role("alert").count() == 0
            bubble, made = send(pg, "Add the header to the token refresh too.")
            assert made == ["POST 409"], made
            expect(bubble.get_by_role("status")).to_have_text(f"Not sent: {messaging.STOPPED}")
            assert seen.console[logged:] == [_REFUSED], seen.console[logged:]
            del seen.console[logged:]
            seen.csp.extend(pg.evaluate("window.__csp"))
            ctx.close()


def _check_archive_266(
    browser: Any, origin: str, seen: _Seen, shots: Path, pg_dsn: str, github_calls: list[Any]
) -> None:
    """Put the loop away (#266): the shipped run's open bay archives its whole attempt chain
    (the paused attempt and the one that shipped); "Archive · 2" under Shipped opens the Archive
    page; Restore brings the chain back; archived again, Delete takes a hold and removes the
    chain's rows for good, and never calls GitHub: the pull request stays."""

    def archive_from_bay(page: Any) -> None:
        shipped = page.locator("section[data-section=shipped]")
        shipped.locator("li.fp-run:not(.fp-run-bay) .fp-run-open").first.click()
        bay = page.locator(".fp-run[data-focused]")
        bay.get_by_role("button", name=_ARCHIVE_CHAIN).click()
        page.get_by_text(_ARCHIVED_SAID).wait_for()
        # The bay closes once the Floor has re-read its runs, and focus goes to the link
        page.wait_for_function("() => location.hash === '#floor'")
        page.wait_for_function("() => document.activeElement?.textContent === 'Archive · 2'")
        shipped.get_by_role("link", name="Archive · 2").wait_for()
        shipped.locator("li.fp-run:not(.fp-run-bay)").first.wait_for(state="detached")

    desk = VIEWS["1440x900"]
    ctx, page = _open_page(browser, origin, seen, desk, "light", "/#floor", _PAST_FIRST_RUN)
    page.wait_for_function(_NEXT_SETTLED_JS)
    assert page.get_by_role("link", name=re.compile("^Archive ·")).count() == 0
    archive_from_bay(page)
    page.get_by_role("link", name="Archive · 2").click()
    row = page.locator(_ARCHIVED_ROW)
    row.wait_for()
    assert page.evaluate("location.hash") == "#floor/archive"
    assert row.count() == 1 and "2 attempts" in row.inner_text()
    pr = row.get_by_role("link", name="PR #7 (opens in a new tab)")
    assert pr.get_attribute("href") == FIRST_PR
    ctx.close()

    # The Archive page on any screen, read live
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            ctx, pg = _open_page(
                browser, origin, seen, size, theme, "/#floor/archive", _PAST_FIRST_RUN
            )
            pg.locator(_ARCHIVED_ROW).wait_for()
            violations = pg.evaluate(_FLOOR_VIOLATIONS_JS)
            assert violations == [], f"Archive page overflow {name}: {violations[:5]}"
            pg.screenshot(path=str(shots / f"266-archive-{name}-{theme}.png"))
            seen.csp.extend(pg.evaluate("window.__csp"))
            ctx.close()

    ctx, page = _open_page(
        browser, origin, seen, desk, "light", "/#floor/archive", _PAST_FIRST_RUN
    )
    row = page.locator(_ARCHIVED_ROW)
    row.get_by_role("button", name=re.compile(r"^Restore run \d+$")).click()
    page.get_by_text(_RESTORED_SAID).wait_for()
    page.get_by_text(_NOTHING_ARCHIVED).wait_for()
    page.get_by_role("button", name="Back to the Floor").click()
    shipped = page.locator("section[data-section=shipped]")
    shipped.get_by_role("link", name="PR #7", exact=False).wait_for()

    # Archived again, then deleted for good behind the hold
    archive_from_bay(page)
    page.get_by_role("link", name="Archive · 2").click()
    row.get_by_role("button", name=re.compile(r"^Delete run \d+$")).click()
    row.get_by_text(
        "Deletes this run's 2 attempts and their history from PartyFact. The pull request on"
        " GitHub and the Omni transcript stay."
    ).wait_for()
    page.screenshot(path=str(shots / "266-delete-confirm-1440x900-light.png"))
    called = len(github_calls)
    hold = row.get_by_role("button", name="Hold to delete")
    box = hold.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.wait_for_timeout(800)
    page.mouse.up()
    page.get_by_text(re.compile(r"^Run \d+ and its other attempt are deleted\.$")).wait_for()
    page.get_by_text(_NOTHING_ARCHIVED).wait_for()
    seen.csp.extend(page.evaluate("window.__csp"))
    ctx.close()

    assert github_calls[called:] == []  # the pull request on GitHub stays as it is
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        assert db.execute("SELECT count(*) FROM codaf.runs").fetchone() == (0,)
        deleted = db.execute("SELECT attempt FROM codaf.run_deletions ORDER BY attempt").fetchall()
    assert [d[0] for d in deleted] == [1, 2]


# The open panel: where it sits, its pressed size, whether its header fits, its kept spot
_OPEN_JS = """() => {
    const p = document.querySelector('.fp-agent');
    const r = p.getBoundingClientRect();
    const de = document.documentElement;
    const head = p.querySelector('.fp-agent-head');
    return {size: p.dataset.size, width: Math.round(r.width), top: Math.round(r.top),
            left: Math.round(r.left), right: Math.round(de.clientWidth - r.right),
            bottom: Math.round(de.clientHeight - r.bottom), inline: p.style.right,
            pressed: [...p.querySelectorAll('.fp-agent-size[aria-pressed=true]')]
                .map((b) => b.textContent),
            fits: head ? head.scrollWidth <= head.clientWidth : null,
            spot: localStorage.getItem('pf-agent-panel-spot')};
}"""
_REVEALED = "() => document.querySelector('.fp-agent').style.clipPath === ''"
# Every transition has landed (a size's ink fill, the Floor's dim), so a shot shows the state
_LANDED = "() => document.getAnimations().length === 0"


def _check_new_conversation_303(browser: Any, origin: str, seen: _Seen, shots: Path) -> None:
    """New conversation (#303), on the first session's conversation. The panel's More menu asks
    first (Cancel keeps everything); starting one empties the panel, and the first session's
    conversation is under Earlier conversations in Agent settings, read-only, its approval's
    receipt and its run chip still there. The chip still shows the run."""
    docked = f"{_PAST_FIRST_RUN}; window.localStorage.setItem('pf-agent-panel', 'dock')"
    ask = f"validate {FIRST_REPO}: check the User-Agent"

    def question(page: Any) -> Any:
        panel = page.get_by_role("complementary", name="Agent")
        panel.get_by_role("button", name="More", exact=True).click()
        panel.get_by_role("menu", name="Conversation").get_by_role(
            "menuitem", name="New conversation…"
        ).click()
        group = panel.get_by_role("group", name="Start a new conversation?")
        group.wait_for()
        cancel = group.get_by_role("button", name="Cancel", exact=True)
        page.wait_for_function("() => document.activeElement?.textContent === 'Cancel'")
        return group, cancel

    # Asked, then stepped back: the conversation stays (every view and theme is shot)
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            ctx, page = _open_page(browser, origin, seen, size, theme, "/#floor", docked)
            page.wait_for_function(_NEXT_SETTLED_JS)
            panel = page.get_by_role("complementary", name="Agent")
            panel.get_by_text(ask).first.wait_for()
            _group, cancel = question(page)
            page.wait_for_function(_LANDED)
            page.screenshot(path=str(shots / f"303-ask-{name}-{theme}.png"))
            cancel.click()
            assert panel.get_by_role("group", name="Start a new conversation?").count() == 0
            assert panel.get_by_text(ask).count() >= 1
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()

    # Started: the panel starts over, and says so
    ctx, page = _open_page(browser, origin, seen, VIEWS["1440x900"], "light", "/#floor", docked)
    page.wait_for_function(_NEXT_SETTLED_JS)
    panel = page.get_by_role("complementary", name="Agent")
    group, _cancel = question(page)
    group.get_by_role("button", name="Start new conversation", exact=True).click()
    panel.get_by_text("What do you want validated?", exact=True).wait_for()
    assert panel.get_by_text(ask).count() == 0
    page.wait_for_function(
        "() => document.querySelector('[data-testid=agent-live]')?.textContent"
        " === 'New conversation started. The last one is under Earlier conversations.'"
    )
    seen.csp.extend(page.evaluate("window.__csp"))
    ctx.close()

    # The first session's conversation, read-only, in Agent settings
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            ctx, page = _open_page(
                browser, origin, seen, size, theme, "/#floor/agent", _PAST_FIRST_RUN
            )
            sheet = page.get_by_role("dialog", name="Agent")
            earlier = sheet.get_by_role("region", name=re.compile("^Earlier conversations"))
            row = earlier.get_by_role("button", name=ask)
            row.wait_for()
            assert "messages" in row.inner_text() or "1 message" in row.inner_text()
            row.scroll_into_view_if_needed()
            page.wait_for_function(_LANDED)
            page.screenshot(path=str(shots / f"303-earlier-{name}-{theme}.png"))
            row.click()
            earlier.get_by_role("heading", name=ask, exact=True).wait_for()
            # Its approval's receipt (looked up by id) and the run it started still resolve
            earlier.locator(".fp-turn-receipt", has_text="Approved").wait_for()
            chip = earlier.get_by_role("button", name=re.compile("^Run"))
            chip.first.wait_for()
            assert earlier.get_by_role("textbox").count() == 0
            assert earlier.get_by_role("button", name="Try again", exact=True).count() == 0
            violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
            assert violations == [], f"Layout overflow in Earlier at {name}: {violations[:5]}"
            page.wait_for_function(_LANDED)
            page.screenshot(path=str(shots / f"303-earlier-open-{name}-{theme}.png"))
            if theme == "light" and name == "1440x900":
                chip.first.click()
                page.wait_for_function("() => location.hash.startsWith('#floor/run/')")
                page.get_by_role("dialog", name="Agent").wait_for(state="detached")
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()


def _check_open_panel_291(browser: Any, origin: str, seen: _Seen, shots: Path) -> None:
    """The open agent panel (#291). Dock and Wide sit at the window's right edge (24 px) at any
    width; the sizes are one named control with the current one pressed, and Collapse to the
    composer goes back to the pill. At Dock and Wide the owner drags it by its header, sideways
    only; it is remembered, Full is the whole window, and a double-click on the header or Reset
    position puts it back at the edge. On a phone it is the bottom sheet: no sizes, no drag."""
    docked = f"{_PAST_FIRST_RUN}; window.localStorage.setItem('pf-agent-panel', 'dock')"
    desktops = {"1440x900": (1440, 900), "1720x1000": (1720, 1000)}
    for theme in THEMES:
        for name, size in (desktops if FULL_MATRIX else {"1440x900": desktops["1440x900"]}).items():
            ctx, page = _open_page(browser, origin, seen, size, theme, "/#floor", docked)
            page.wait_for_function(_NEXT_SETTLED_JS)
            panel = page.get_by_role("complementary", name="Agent")
            # Scoped and exact: the conversation's own headings and buttons are agent-written
            sizes = panel.get_by_role("group", name="Panel size")
            head = panel.locator(".fp-agent-head")
            dock = page.evaluate(_OPEN_JS)
            assert (dock["size"], dock["right"], dock["bottom"], dock["width"]) == (
                "dock", 24, 24, 400
            ), (name, dock)
            assert (dock["pressed"], dock["fits"]) == (["Dock"], True), dock
            page.wait_for_function(_LANDED)
            page.screenshot(path=str(shots / f"291-dock-{name}-{theme}.png"))
            sizes.get_by_role("button", name="Wide", exact=True).click()
            page.wait_for_function(_SIZE_IS.format("wide"))
            page.wait_for_function(_REVEALED)
            wide = page.evaluate(_OPEN_JS)
            assert (wide["right"], wide["width"], wide["pressed"]) == (24, 760, ["Wide"]), wide
            page.wait_for_function(_LANDED)
            page.screenshot(path=str(shots / f"291-wide-{name}-{theme}.png"))

            # By the header, sideways only: it keeps the window's height, and is kept
            title = head.get_by_role("heading", name="Agent", exact=True).bounding_box()
            assert title is not None
            x, y = title["x"] + title["width"] / 2, title["y"] + title["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x - 300, y + 200, steps=10)
            page.mouse.up()
            moved = page.evaluate(_OPEN_JS)
            assert abs(moved["right"] - 324) <= 1, moved
            assert (moved["top"], moved["bottom"]) == (wide["top"], 24), moved
            assert moved["spot"] is not None, moved
            page.wait_for_function(_LANDED)
            page.screenshot(path=str(shots / f"291-wide-dragged-{name}-{theme}.png"))
            sizes.get_by_role("button", name="Dock", exact=True).click()
            page.wait_for_function(_SIZE_IS.format("dock"))
            dragged = page.evaluate(_OPEN_JS)
            assert (dragged["right"], dragged["fits"]) == (moved["right"], True), dragged
            page.wait_for_function(_LANDED)
            page.screenshot(path=str(shots / f"291-dock-dragged-{name}-{theme}.png"))
            page.reload(wait_until="networkidle")
            page.wait_for_function(_NEXT_SETTLED_JS)
            assert page.evaluate(_OPEN_JS)["right"] == moved["right"]

            # Full is the whole window, beside its rail, with nothing to move
            sizes.get_by_role("button", name="Full", exact=True).click()
            page.wait_for_function(_SIZE_IS.format("full"))
            full = page.evaluate(_OPEN_JS)
            assert (full["left"], full["right"], full["inline"]) == (88, 0, ""), full
            assert panel.get_by_role("button", name="Move the agent panel", exact=True).count() == 0
            sizes.get_by_role("button", name="Dock", exact=True).click()
            page.wait_for_function(_SIZE_IS.format("dock"))
            assert page.evaluate(_OPEN_JS)["right"] == moved["right"]

            # A double-click on the header glides it back to the edge; so does Reset position
            head.get_by_role("heading", name="Agent", exact=True).dblclick()
            page.wait_for_function(_PILL_AT_REST)
            home = page.evaluate(_OPEN_JS)
            assert (home["right"], home["inline"], home["spot"]) == (24, "", None), home
            grip = panel.get_by_role("button", name="Move the agent panel", exact=True)
            grip.press("Shift+ArrowLeft")
            panel.get_by_role("button", name="Reset position", exact=True).click()
            page.wait_for_function(_PILL_AT_REST)
            assert page.evaluate(_OPEN_JS)["right"] == 24
            panel.get_by_role("button", name="Collapse to the composer", exact=True).click()
            page.wait_for_function(_SIZE_IS.format("pill"))
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()

        # Phone: the bottom sheet; no sizes to pick and nothing to drag, a stored spot ignored
        kept = json.dumps({"x": "left", "dx": 40, "y": "bottom", "dy": 24})
        spot = f"window.localStorage.setItem('pf-agent-panel-spot', '{kept}')"
        ctx, page = _open_page(
            browser, origin, seen, VIEWS["390x844"], theme, "/#floor", f"{docked}; {spot}"
        )
        page.wait_for_function(_NEXT_SETTLED_JS)
        sheet = page.evaluate(_OPEN_JS)
        assert (sheet["left"], sheet["width"], sheet["top"], sheet["inline"]) == (
            0, 390, 116, ""
        ), sheet
        panel = page.get_by_role("complementary", name="Agent")
        assert panel.get_by_role("group", name="Panel size").count() == 0
        assert panel.get_by_role("button", name="Move the agent panel", exact=True).count() == 0
        panel.get_by_role("button", name="Collapse to the composer", exact=True).wait_for()
        page.wait_for_function(_LANDED)
        page.screenshot(path=str(shots / f"291-sheet-390x844-{theme}.png"))
        seen.csp.extend(page.evaluate("window.__csp"))
        ctx.close()


def test_floor_first_session_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """connect -> ask -> approve -> watch (the Omni link once the session is real) -> step in ->
    collect, the tutorial following the one run, a New conversation that keeps the first one
    read-only (#303), then archive, restore and delete it (#266), and the built-in skill pack's
    one switch (#269). Each step is shot at 2 viewports x 2 themes."""
    from playwright.sync_api import expect, sync_playwright

    import codaf.api.floor_views as floor_views
    import codaf.api.floorplan as floorplan
    import codaf.developer.runtime as developer_runtime

    # The install's required tools are this test's to set, not the host's: CI runners have no
    # `databricks` CLI, so the real probe would say "This install is missing databricks"
    # (FirstRun.test.tsx covers that line). Every required tool is present here.
    monkeypatch.setattr(
        floorplan,
        "inspect_installed_tools",
        lambda: {"databricks": {"binary": "databricks", "required": True, "installed": True}},
    )
    # The secure-code IdP stands in for the workspace on loopback http. The Omni link needs the
    # workspace's https address and `?o=` id, as a real install's sign-in and settings give them:
    # the links are built on that address, and the Floor may open its host
    monkeypatch.setattr(floor_views, "_workspace", lambda _r: (f"https://{WS}", OMNI_WORKSPACE_ID))
    hostname = floorplan._hostname
    monkeypatch.setattr(
        floorplan,
        "_hostname",
        lambda url: WS if url.startswith("http://127.0.0.1:") else hostname(url),
    )
    # One GitHub vault for the owner's device flow (the Floor) and the publisher (the worker)
    vault_class = developer_runtime.GitHubTokenVault
    monkeypatch.setattr(
        developer_runtime,
        "GitHubTokenVault",
        lambda client_id: vault_class(client_id=client_id, transport=httpx.MockTransport(_github)),
    )
    shots = _shots(tmp_path)
    seen = _Seen()
    _GITHUB.update(approved=False, polls=0)
    idp = SecureCodeIdP()
    rig = _first_session_rig(tmp_path, pg_dsn)
    started = "window.localStorage.setItem('pf-first-run-started', '1')"

    with (
        _live_floor(
            pg_dsn, tmp_path, monkeypatch, idp=idp, components=rig["components"], worker=True,
            github_client_id="Iv1.cuj-249",
        ) as origin,
        sync_playwright() as p,
    ):
        browser = p.chromium.launch(
            executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
        )

        def matrix(step: str, ready: str) -> None:
            """This step as the owner would see it on any screen: 2 viewports x 2 themes (the
            first, desktop light, in CI). A fresh tab of this browser's tutorial, read live."""
            for theme in THEMES:
                for name, size in views(VIEWS).items():
                    ctx, pg = _open_page(
                        browser, origin, seen, size, theme, "/#floor", init=started
                    )
                    pg.wait_for_function(ready, timeout=20_000)
                    assert pg.evaluate("location.hash") == "#floor", f"{step} {name}"
                    assert pg.locator(".fp-next-action").count() <= 1, f"{step} {name}"
                    violations = pg.evaluate(_FLOOR_VIOLATIONS_JS)
                    assert violations == [], f"Layout overflow at {step} {name}: {violations[:5]}"
                    pg.wait_for_timeout(400)  # entry motion has landed
                    pg.screenshot(path=str(shots / f"249-{step}-{name}-{theme}.png"))
                    seen.csp.extend(pg.evaluate("window.__csp"))
                    ctx.close()

        # 0. The bare URL on an empty install is Home (#301): its Next line is the walkthrough's
        # first step, and its one Lava starts the walkthrough, the tutorial's stage on the Floor
        for theme in THEMES:
            for name, size in views(VIEWS).items():
                ctx, page = _open_page(browser, origin, seen, size, theme, "/")
                page.wait_for_function(_HOME_SETTLED_JS)
                assert page.evaluate("location.hash") == "#home", name
                home = page.get_by_test_id("home")
                next_text = home.get_by_test_id("home-next").inner_text()
                assert "Connect Databricks and GitHub to start." in next_text, name
                assert page.locator(".fp-home-open, .fp-next-action").count() == 1, name
                violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
                assert violations == [], f"Layout overflow on Home in {name}: {violations[:5]}"
                page.screenshot(path=str(shots / f"301-bare-url-{name}-{theme}.png"))
                home.get_by_role("link", name="Start the walkthrough").click()
                page.locator("section.fp-first[data-mode=stage]").wait_for()
                assert page.evaluate("location.hash") == "#floor", name
                page.wait_for_function(_station_is("connect", "current"))
                # The cards act: no Lava at rest, and one composer (the agent panel waits)
                assert page.locator(".fp-next-action").count() == 0, name
                assert page.locator(".fp-agent").count() == 0, name
                assert page.get_by_role("textbox", name="Message to the agent").count() == 1
                violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
                assert violations == [], f"Layout overflow in {name}: {violations[:5]}"
                if size[0] >= 1180:
                    assert page.evaluate(_VERTEX_ON_CORE_JS) <= 1.5, name
                page.screenshot(path=str(shots / f"249-0-stage-{name}-{theme}.png"))
                seen.csp.extend(page.evaluate("window.__csp"))
                ctx.close()

        ctx, page = _open_page(browser, origin, seen, VIEWS["1440x900"], "light", "/#floor")
        first = page.locator("section.fp-first")
        first.wait_for()

        # The rings are the guardrails: Home's five layers and what they do not catch
        first.get_by_role("button", name="What the rings are").click()
        sheet = page.get_by_role("dialog", name="Guardrails")
        layers = "Five layers between an agent and your workspace"
        sheet.get_by_role("heading", name=layers).wait_for()
        assert sheet.get_by_role("region", name="What these layers do not catch").is_visible()
        assert page.evaluate("location.hash") == "#floor/guardrails"
        page.wait_for_timeout(500)  # the sheet's entry motion has landed
        page.screenshot(path=str(shots / "249-guardrails-1440x900-light.png"))
        page.keyboard.press("Escape")
        sheet.wait_for(state="detached")

        # 1. Connect: both sign-ins inline, side by side, through the real flows. A wrong
        # confirmation code is refused with the tries left (the IdP's own count), then the right one
        gh = first.locator('.fp-dcc[data-provider="github"]')
        db = first.locator('.fp-dcc[data-provider="databricks"]')
        gh.get_by_role("button", name="Connect GitHub").click()
        gh.get_by_text("WDJB-MJHT").wait_for()
        db.get_by_role("button", name="Sign in with a code").click()
        code = db.locator(".fp-dcc-code")
        code.wait_for()
        cards = page.evaluate(_CARDS_JS)
        assert abs(cards["dTop"] - cards["gTop"]) <= 1 and cards["gLeft"] > cards["dRight"], cards
        db.get_by_label("Enter the confirmation code").fill("WRONG-0000")
        with page.expect_response(lambda r: r.request.method == "POST" and r.status == 400) as no:
            db.get_by_role("button", name="Confirm").click()
        assert "/api/auth/secure-code/" in no.value.url
        db.get_by_text("tries left", exact=False).wait_for()
        # Chrome logs the refused code's 400: the one console error this session allows
        assert [m for m in seen.console if "status of 400" in m] == [
            "Failed to load resource: the server responded with a status of 400 (Bad Request)"
        ]
        seen.console.clear()
        page.screenshot(path=str(shots / "249-1-connect-codes-1440x900-light.png"))
        _GITHUB["approved"] = True
        db.get_by_label("Enter the confirmation code").fill(
            idp.confirmation_code_for(code.inner_text())
        )
        db.get_by_role("button", name="Confirm").click()
        page.wait_for_function(_station_is("connect", "done"), timeout=15_000)
        first.get_by_text("Databricks and GitHub are connected. Runs can start.").wait_for()
        assert "Ask the agent to validate a repo." in page.get_by_test_id("next-line").inner_text()
        # Focus moved on to the composer, the next thing to do
        assert page.evaluate("document.activeElement.classList.contains('fp-beam-input')")
        matrix("1-connected", _station_is("connect", "done"))

        # 2. Ask: an example fills the composer with its repo selected; the owner types over it
        first.get_by_role("button", name="validate org/repo: check the User-Agent").click()
        page.keyboard.type(FIRST_REPO)
        box = page.get_by_role("textbox", name="Message to the agent")
        assert box.input_value() == f"validate {FIRST_REPO}: check the User-Agent"
        # The send is now the single next action: the one Lava element on the screen
        assert page.locator(".fp-beam[data-primary]").count() == 1
        assert page.locator(".fp-next-action").count() == 0
        box.press("Enter")
        # The agent panel takes it through the real turn route; the agent drafts a run
        panel = page.get_by_role("complementary", name="Agent")
        panel.get_by_text(f"validate {FIRST_REPO}: check the User-Agent").wait_for()
        panel.get_by_text("Approve it in Needs you to start.", exact=False).wait_for(timeout=20_000)
        page.locator("section.fp-first[data-mode=strip]").wait_for()
        page.wait_for_function(_station_is("ask", "done"), timeout=15_000)
        assert "dispatch_run" in json.dumps(rig["gateway"].requests[0]["body"])
        matrix("2-asked", _station_is("ask", "done"))

        # 3. Approve: the drafted run waits in Needs you; approving it launches it (the Gate)
        needs = page.locator("section[data-section=needs]")
        _until(page, _station_is("approve", "current"))
        # #269: the card says Start, as the agent asks it ("Ready to start…?")
        proposal = needs.get_by_role("article", name="Start this run?")
        proposal.wait_for(timeout=20_000)
        assert "check the User-Agent" in proposal.inner_text()
        proposal.get_by_role("button", name="Start run").click()
        needs.locator("li.fp-receipt", has_text="Approved").wait_for()
        bay = page.locator("li.fp-run-bay").first
        bay.wait_for()
        page.wait_for_function(_station_is("approve", "done"), timeout=15_000)

        # 4. Watch: the run works in its Sandbox. No Omni session yet: no link, never a dead one
        _until(page, _station_is("watch", "done"))
        assert bay.locator("[data-link=omni]").count() == 0
        # The run really works, so its glyph is the conveyor and its belt runs, with the Working
        # header's small one (#293). Under reduced motion both are a still frame: nothing animates
        bay.locator(".fp-row-glyph .fp-belt[data-live]").wait_for()
        assert page.evaluate(_BELTS_JS) == {"rows": 1, "live": 2, "running": 8}
        page.emulate_media(reduced_motion="reduce")
        page.wait_for_function(_NO_BELT_LIVE)
        assert page.evaluate(_BELTS_JS) == {"rows": 1, "live": 0, "running": 0}
        page.emulate_media(reduced_motion="no-preference")
        bay.locator(".fp-row-glyph .fp-belt[data-live]").wait_for()
        matrix("3-working", _station_is("watch", "done"))
        _omni_registers(pg_dsn)
        omni = f"https://{WS}/omnigent/c/{OMNI_SESSION}?o={OMNI_WORKSPACE_ID}"
        _until(page, f"() => document.querySelector('[data-link=omni] a')?.href === '{omni}'")
        link = bay.get_by_role("link", name="Omni session (opens in a new tab)")
        assert (link.get_attribute("target"), link.get_attribute("rel")) == (
            "_blank", "noopener noreferrer"
        )
        # The tutorial points at it too: the live session, to watch or steer
        hint = first.get_by_role("link", name="Omni session")
        assert hint.get_attribute("href") == omni
        # Focused, the live session is the first thing in the bay (#260)
        bay.locator(".fp-run-open").click()
        watch = page.get_by_role("link", name="Watch live in Omni (opens in a new tab)")
        watch.wait_for()
        assert watch.get_attribute("href") == omni
        page.keyboard.press("Escape")
        watch.wait_for(state="detached")
        matrix("4-omni", "() => !!document.querySelector('[data-link=omni] a')")

        # 5. Step in: the guard stopped a call; the run waits on the owner. The agent's text is
        # shown as text, never run, never linked
        rig["agent"].release.set()
        _until(page, _station_is("step_in", "current"))
        ask = needs.get_by_role("article", name="Allow this command?")
        ask.wait_for()
        assert STEP_IN in ask.inner_text()
        assert STEP_IN_WHY in ask.inner_text()
        assert ask.locator("a, img").count() == 0
        assert page.evaluate("() => window.__xss === undefined")
        # The run waits on the owner, so no run is working: no conveyor is drawn, on the row or
        # the Working header, and no animation is left (#293). Its glyph is the waiting ring
        bay.locator(".fp-row-glyph .fp-mark[data-mark=waiting]").wait_for()
        assert page.evaluate(_BELTS_JS) == {"rows": 0, "live": 0, "running": 0}
        assert page.locator(".fp-belt").count() == 0
        matrix("5-step-in", _station_is("step_in", "current"))
        hold = ask.get_by_role("button", name="Hold to allow")
        hold.scroll_into_view_if_needed()
        hb = hold.bounding_box()
        assert hb is not None
        page.mouse.move(hb["x"] + hb["width"] / 2, hb["y"] + hb["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(800)
        page.mouse.up()
        needs.locator("li.fp-receipt", has_text="Allowed").wait_for()
        page.wait_for_function(_station_is("step_in", "done"), timeout=15_000)

        # 6. Collect: the resumed attempt commits on the pinned base; the PR lands in Shipped
        _until(page, _station_is("collect", "done"), timeout_s=30)
        shipped = page.locator("section[data-section=shipped]")
        pr = shipped.get_by_role("link", name="PR #7", exact=False).first
        assert pr.get_attribute("href") == FIRST_PR
        assert first.get_by_role("link", name="PR #7").get_attribute("href") == FIRST_PR
        assert "is in Shipped. That's the whole loop." in first.inner_text()
        matrix("6-collected", _station_is("collect", "done"))

        # Chrome's CSP blocks what the agent's text could not: a remote image never loads
        seen.csp.extend(page.evaluate("window.__csp"))
        logged = len(seen.console)
        blocked = page.evaluate(
            """() => new Promise((resolve) => {
                window.addEventListener('securitypolicyviolation',
                    (e) => resolve(`${e.violatedDirective} ${e.blockedURI}`), {once: true});
                const img = document.createElement('img');
                img.src = 'https://evil.example/tracking-pixel.gif';
                document.body.appendChild(img);
                setTimeout(() => resolve(null), 1500);
            })"""
        )
        assert blocked is not None and blocked.startswith("img-src")
        assert "evil.example" in blocked
        # The probe is the one violation on purpose, and Chrome's one refusal line for it
        page.evaluate("window.__csp = []")
        refused = seen.console[logged:]
        assert len(refused) == 1 and "evil.example" in refused[0], refused
        del seen.console[logged:]
        seen.foreign[:] = [u for u in seen.foreign if "evil.example" not in u]
        content = page.content()
        for secret in [*idp.issued, "gho_cuj211_fake", "dc-cuj-211-server-only"]:
            assert secret not in content

        # Close the walkthrough: it ends for good, a reload included
        first.get_by_role("button", name="Close the walkthrough").click()
        first.wait_for(state="detached")
        page.reload(wait_until="networkidle")
        page.wait_for_function(_NEXT_SETTLED_JS)
        assert page.locator("section.fp-first").count() == 0
        seen.csp.extend(page.evaluate("window.__csp"))

        # The built-in skill pack (#280, #269): one switch at the top of Built in, on by default.
        # Off, every built-in skill reads Off (chat and new runs); it turns on again from its state
        page.evaluate("location.hash = '#floor/agent'")
        sheet = page.get_by_role("dialog", name="Agent")
        builtin = sheet.get_by_role("group", name=re.compile("^Built in"))
        pack = builtin.get_by_role("switch", name="Built-in skills")
        expect(pack).to_have_attribute("aria-checked", "true")
        assert sheet.get_by_role("button", name="Turn on built-in skills").count() == 0
        with page.expect_response(lambda r: r.request.method == "PUT") as put:
            pack.click()
        assert put.value.url.endswith("/api/agent/builtin-skills"), put.value.url
        assert put.value.status == 200
        expect(pack).to_have_attribute("aria-checked", "false")
        # Every one of them: the rack has a slot per skill, and no other skill is listed here
        expect(sheet.locator(".fp-rack-slot[data-status=off]")).to_have_count(57)
        expect(builtin).to_contain_text(
            "Off: new runs and the agent in chat won't use built-in skills."
        )
        expect(sheet.locator(".fp-sheet-said").first).to_have_text(
            "Built-in skills are off. New runs and the agent in chat won't use them."
        )
        page.screenshot(path=str(shots / "269-pack-off-1440x900-light.png"))
        pack.click()
        expect(pack).to_have_attribute("aria-checked", "true")
        expect(sheet.locator(".fp-rack-slot[data-status=in_use]")).to_have_count(57)
        page.keyboard.press("Escape")
        sheet.wait_for(state="detached")
        seen.csp.extend(page.evaluate("window.__csp"))

        # Home (#271): the brand opens it. It says what the Floor says, from the same reads,
        # keeps Lava on Open the Floor, and the grid lights under the pointer
        floor_next = page.locator(".fp-next-text").inner_text()
        page.get_by_role("banner").get_by_role("link", name="PartyFact").click()
        home = page.get_by_test_id("home")
        home.wait_for()
        page.wait_for_function(_HOME_SETTLED_JS)
        assert page.evaluate("location.hash") == "#home"
        assert page.locator(".fp-home-next-text").inner_text() == floor_next
        assert page.evaluate(_HOME_COUNTS_JS) == {
            "Needs you": "0",
            "Working": "0",
            "Shipped": "1",
            "Connections": "DatabricksSigned inGitHubConnected",
        }
        assert page.locator(".fp-home-open, .fp-next-action").count() == 1
        aligned = _GRID_ALIGNED_JS.replace("return ok", "return got")
        assert page.evaluate(_GRID_ALIGNED_JS), page.evaluate(aligned)
        title = home.get_by_role("heading", level=2).bounding_box()
        assert title is not None
        for step in range(13):  # a sweep across 13 cells of the column leaves at most 8 behind it
            page.mouse.move(title["x"] + 24 + step * 48, title["y"] - 24)
        assert page.locator(".fp-grid-cell[data-lit]").count() == 1
        assert 1 < page.locator(".fp-grid-cell").count() <= 8
        page.mouse.move(title["x"] + 120, title["y"] - 72)
        page.wait_for_timeout(300)
        page.screenshot(path=str(shots / "271-home-hover-1440x900-light.png"))
        # The second action opens the agent's composer, docked beside Home
        if page.locator(".fp-agent").get_attribute("data-size") != "pill":
            page.get_by_role("button", name="Collapse to the composer").click()
        assert page.locator(".fp-agent").get_attribute("data-size") == "pill"
        home.get_by_role("button", name="Tell the agent what to validate").click()
        assert page.locator(".fp-agent").get_attribute("data-size") == "dock"
        focused = page.evaluate("document.activeElement.getAttribute('aria-label')")
        assert focused == "Message to the agent"
        page.get_by_role("button", name="Collapse to the composer").click()
        # ⌘K goes to the Floor and back; Open the Floor is a plain link to it
        for command, landing in (("Open the Floor", "#floor"), ("Home", "#home")):
            page.keyboard.press("Control+k")
            page.get_by_role("option", name=re.compile(f"{command}$")).click()
            page.wait_for_function(f"() => location.hash === '{landing}'")
        assert home.get_by_role("link", name="Open the Floor").get_attribute("href") == "#floor"
        # Reduced motion: the grid is drawn, and nothing lights
        page.emulate_media(reduced_motion="reduce")
        page.mouse.move(title["x"] + 200, title["y"] - 24)
        page.mouse.move(title["x"] + 300, title["y"] - 24)
        assert page.locator(".fp-grid-cell").count() == 0
        assert page.locator(".fp-grid pattern").count() == 1
        seen.csp.extend(page.evaluate("window.__csp"))
        ctx.close()

        # 7. Past the walkthrough, the composer floats (#265), on this install's shipped run
        _check_floating_composer_265(browser, origin, seen, shots)
        # 8. The open panel at the right edge, its named sizes, and moving it (#291)
        _check_open_panel_291(browser, origin, seen, shots)

        # Home on any screen, fresh from its URL; at rest nothing runs, a lit cell included
        for theme in THEMES:
            for name, size in views(VIEWS).items():
                init = f"{_MOTION_PROBE};{_PAST_FIRST_RUN}"
                ctx, pg = _open_page(browser, origin, seen, size, theme, "/#home", init)
                pg.wait_for_function(_HOME_SETTLED_JS)
                violations = pg.evaluate(_FLOOR_VIOLATIONS_JS)
                assert violations == [], f"Layout overflow on Home at {name}: {violations[:5]}"
                assert pg.evaluate(_TITLE_FITS_JS), name
                pg.screenshot(path=str(shots / f"271-home-{name}-{theme}.png"))
                if size[0] >= 1180:
                    box = pg.get_by_test_id("home").get_by_role("heading", level=2).bounding_box()
                    assert box is not None
                    pg.mouse.move(box["x"] + 200, box["y"] - 24)
                    pg.mouse.move(box["x"] + 260, box["y"] - 24)
                    pg.locator(".fp-grid-cell[data-lit]").wait_for()
                    _at_rest(pg)
                    assert pg.locator(".fp-grid-cell").count() == 1  # the faded cells are gone
                    pg.screenshot(path=str(shots / f"271-home-hover-{name}-{theme}.png"))
                seen.csp.extend(pg.evaluate("window.__csp"))
                ctx.close()
        # 9. A fresh start: New conversation, the first one read-only in Agent settings (#303)
        _check_new_conversation_303(browser, origin, seen, shots)
        rows = _first_session_rows(pg_dsn)
        # The worker's chat stays open after the PR (#316, #317, #319): Close and Message the
        # worker on today's backend, and the update summaries in the open bay
        _check_open_chat_316(browser, origin, seen, shots)
        # A page from before a restart: its writes retry once, then offer a reload (#336)
        _check_csrf_restart_336(browser, origin, seen, shots)
        # 8. Put the loop away: archive, restore, archive and delete it (#266)
        _check_archive_266(browser, origin, seen, shots, pg_dsn, rig["github"].calls)
        # 9. Where runs go (#290, #318): prefer a Sandbox PartyFact made, then delete it
        _check_sandboxes_290(browser, origin, seen, shots)
        browser.close()

    origin_base = rig["origin"].base
    assert rows["intake"] == ["approved"]
    assert rows["calls"] == [(STEP_IN, "approved")]
    # The paused attempt closes as the resumed one takes over; the resumed one opened the PR
    assert [(a, s, pr) for a, s, pr, _ in rows["runs"]] == [
        (1, "cancelled", None), (2, "in_review", FIRST_PR)
    ]
    assert all(base == origin_base for *_, base in rows["runs"])
    # Both attempts ran on the base pinned before the first launch; both Sandboxes are gone
    assert [base for _, base in rig["agent"].launches] == [origin_base, origin_base]
    assert ("POST", f"/repos/{FIRST_REPO}/pulls") in rig["github"].calls
    assert all(c.list_all() == [] for c in rig["clients"])
    seen.assert_clean()


# --- Claiming the install (#189; moved from the retired secure-code CUJ in S9, #249) ----------

CLAIM_VIEWS = [
    ("desktop", {"width": 1440, "height": 900}),
    ("phone", {"width": 390, "height": 844}),
]
CREATOR = "creator-189@example.com"
CREATOR_PROXY = "5584783103064141@7474645105283837"
OTHER = "someone-else@example.com"
OTHER_PROXY = "6000000000000001@7474645105283837"
_CSP_JS = """
    window.__cspViolations = [];
    document.addEventListener('securitypolicyviolation',
        (e) => window.__cspViolations.push(`${e.violatedDirective} ${e.blockedURI}`));
"""


async def _fake_jwks(token: str) -> dict[str, str] | None:
    """FAKE verifier: ``fake-jwt:<sub>`` verifies as <sub>; nothing else does."""
    return {"sub": token.removeprefix("fake-jwt:")} if token.startswith("fake-jwt:") else None


class _InstallServer:
    """A fresh, unclaimed production-mode install (no CODAF_OWNER_USER) on a loopback port."""

    def __init__(self, pg_dsn: str, tmp_path: Path, lookup: Any) -> None:
        self.port = _free_port()
        self._dsn, self._tmp, self._lookup = pg_dsn, tmp_path, lookup
        self._started = threading.Event()
        self._holder: dict[str, Any] = {}

    def __enter__(self) -> _InstallServer:
        async def _serve() -> None:
            async with await psycopg.AsyncConnection.connect(self._dsn, autocommit=True) as prep:
                await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "false",
                    "CODAF_BUILD_VARIANT": "dev",
                    "CODAF_DEVELOPER_MODE": "true",
                    "CODAF_APP_HOST": f"127.0.0.1:{self.port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{self.port}",
                    "CODAF_PORT": str(self.port),
                    "CODAF_PATH_A_SOCKET": str(self._tmp / f"s{self.port}" / "a.sock"),
                    "CODAF_PEER_POLICY": "off",
                    "CODAF_ENABLE_TERMINAL": "false",
                }
            )
            async with bootstrap_runtime(
                settings,
                dsn=self._dsn,
                workspace_host="http://127.0.0.1:9",
                cred_key="v1:cuj-189-key",
                creator_lookup=self._lookup,
            ) as rt:
                srv = DualListenerServer(
                    settings=settings,
                    broker=rt.broker,
                    jwks_verifier=_fake_jwks,
                    install_owner=rt.install_owner,
                )
                rt.attach_to(srv.main_app, srv.path_a_app)
                srv.main_app.state.frontend_dist_dir = REPO / "frontend" / "dist"
                self._holder.update(loop=asyncio.get_running_loop(), srv=srv)
                task = asyncio.create_task(srv.serve())
                await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
                self._started.set()
                await task

        self._thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
        self._thread.start()
        assert self._started.wait(timeout=20.0)
        return self

    def __exit__(self, *exc: object) -> None:
        srv = self._holder.get("srv")
        if srv is not None:
            self._holder["loop"].call_soon_threadsafe(srv.request_shutdown)
        self._thread.join(timeout=15.0)


def test_install_claim_states_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#189: Apps API failure -> not the creator -> the creator claims -> not your install."""
    from playwright.sync_api import sync_playwright

    import codaf.runtime as runtime
    from codaf.auth.install_owner import CreatorLookupError

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    monkeypatch.delenv("CODAF_JUDGE_WAREHOUSE_ID", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)

    async def creator_lookup() -> str:
        return CREATOR

    async def broken_lookup() -> str:
        raise CreatorLookupError(
            "The app's service principal is not allowed to read app 'codaf-cuj' (the Apps API "
            "answered 403 PERMISSION_DENIED)."
        )

    errors: list[tuple[str, str]] = []
    refused: set[str] = set()  # document loads answered 403 on purpose
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
        )

        def _page(view: str, theme: str, proxy: str, sub: str) -> tuple[Any, Any]:
            ctx = browser.new_context(
                viewport=dict(CLAIM_VIEWS)[view],
                device_scale_factor=2,
                extra_http_headers={
                    "X-Forwarded-User": proxy,
                    "X-Forwarded-Access-Token": f"fake-jwt:{sub}",
                },
            )
            developer_view(ctx)
            ctx.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
            ctx.add_init_script(_CSP_JS)
            page = ctx.new_page()
            page.on(
                "console",
                lambda m: errors.append((m.text, m.location.get("url", "")))
                if m.type == "error"
                else None,
            )
            page.on("pageerror", lambda e: errors.append((str(e), "")))
            return ctx, page

        def _at(page: Any, url: str, state: str) -> Any:
            resp = page.goto(url, wait_until="networkidle")
            page.locator(f'#claim[data-state="{state}"]').wait_for()
            if resp.status == 403:
                refused.add(url)
            return resp

        def _shoot(page: Any, name: str, view: str, theme: str) -> None:
            page.wait_for_timeout(150)
            assert page.evaluate("document.documentElement.dataset.theme") == theme
            assert page.evaluate("() => window.__cspViolations") == []
            assert "fake-jwt" not in page.content()
            _assert_contained(page, f"claim {name} {view} {theme}")
            page.screenshot(path=str(shots / f"189-claim-{name}-{view}-{theme}.png"))

        for view, _ in views(CLAIM_VIEWS):
            for theme in THEMES:
                with _InstallServer(pg_dsn, tmp_path, broken_lookup) as srv:
                    base = f"http://127.0.0.1:{srv.port}"
                    ctx, page = _page(view, theme, CREATOR_PROXY, CREATOR)
                    # The SPA entry is refused, and its body is the claim screen
                    assert _at(page, f"{base}/", "unavailable").status == 403
                    admin = page.get_by_role("region", name="For your workspace admin")
                    assert "403 PERMISSION_DENIED" in (admin.text_content() or "")
                    assert "CODAF_OWNER_USER" in (admin.text_content() or "")
                    assert page.get_by_role("button").count() == 0
                    _shoot(page, "apps-api-failure", view, theme)
                    ctx.close()

                with _InstallServer(pg_dsn, tmp_path, creator_lookup) as srv:
                    base = f"http://127.0.0.1:{srv.port}"
                    other_ctx, other = _page(view, theme, OTHER_PROXY, OTHER)
                    _at(other, f"{base}/claim", "not_your_install")
                    assert CREATOR in (other.locator(".claim-who").text_content() or "")
                    assert other.get_by_role("button").count() == 0

                    ctx, page = _page(view, theme, CREATOR_PROXY, CREATOR)
                    _at(page, f"{base}/claim", "claimable")
                    who = page.locator(".claim-who").text_content() or ""
                    assert CREATOR in who
                    _shoot(page, "unclaimed", view, theme)
                    page.get_by_role("button", name="Claim this install").click()
                    page.locator('#claim[data-state="yours"]').wait_for()
                    assert page.get_by_role("heading", level=1).text_content() == "It's yours"
                    _shoot(page, "claimed", view, theme)
                    # The claimed install opens on Home, the bare URL (#301)
                    page.get_by_role("link", name="Open PartyFact").click()
                    page.get_by_test_id("home").wait_for()
                    assert page.evaluate("location.hash") == "#home"
                    ctx.close()

                    # Someone else, after the claim: the SPA entry is refused with the screen
                    assert _at(other, f"{base}/", "not_your_install").status == 403
                    assert CREATOR in (other.locator(".claim-who").text_content() or "")
                    _shoot(other, "not-your-install", view, theme)
                    other_ctx.close()
        browser.close()

    # Chrome logs each refused document load (the 403s above); nothing else may log an error
    assert refused
    assert [e for e in errors if not ("status of 403" in e[0] and e[1] in refused)] == [], errors
