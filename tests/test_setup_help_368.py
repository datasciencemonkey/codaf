"""#368: every state that locks a fresh install says what is wrong, who fixes it and how."""

from __future__ import annotations

import contextlib
import logging
import re
import shutil
import socket
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
import uvicorn
from databricks.sdk.errors import NotFound, PermissionDenied
from fastapi import HTTPException
from tests.cred_key_support import APP, SCOPE, FakeSecrets

import codaf.runtime as runtime
from codaf.app import create_main_app
from codaf.auth import setup_help
from codaf.auth.cred_key import CredKeyUnavailableError, resolve_cred_key, verify_key_checks
from codaf.auth.install_owner import InstallOwnerBinding, apps_api_creator_lookup
from codaf.auth.middleware import issue_claim_csrf_token
from codaf.auth.setup_help import SetupHelp
from codaf.claim_page import claim_asset
from codaf.config import Settings, load_settings
from codaf.db.pool import request_db_connection
from codaf.server import DualListenerServer, serve_app

ALL_HELP = {k: v for k, v in vars(setup_help).items() if isinstance(v, SetupHelp)}
SP_ID = "8ec8d4fe-66d5-4d91-a816-8cf36232e68a"


def _settings(**extra: str) -> Settings:
    return load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_APP_HOST": "codaf-1.aws.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            **extra,
        }
    )


@pytest.mark.parametrize("name", ALL_HELP)
def test_a_partner_never_reads_words_meant_for_our_developers(name: str) -> None:
    view = ALL_HELP[name].view(developer_mode=False)
    assert view["developer"] is None
    assert view["problem"] and view["who"] and view["steps"]
    shown = " ".join([view["title"], view["heading"], view["problem"], view["who"], *view["steps"]])
    # The one name an admin has to type as it is
    shown = shown.replace("codaf-cred-key", "")
    assert not re.search(r"codaf|secure code|[A-Z]+_[A-Z]|\w@\w|(?<!\w)/\w", shown, re.I), shown


class _Unreadable(FakeSecrets):
    async def bound_resource(self, resource_name: str) -> tuple[str, str] | None:
        raise RuntimeError("503")


class _LostWrite(FakeSecrets):
    async def put_secret(self, scope: str, key: str, value: bytes) -> None:
        return None


@pytest.mark.parametrize(
    ("backend", "expected"),
    [
        (None, "NOT_IDENTIFIED"),
        (_Unreadable(), "KEY_LOOKUP_FAILED"),
        (FakeSecrets(bound=("admin", "k")), "KEY_RESOURCE_UNREADABLE"),
        (FakeSecrets(read_error=RuntimeError("503")), "KEY_NOT_READABLE"),
        (FakeSecrets({SCOPE: {"cred-key": b"short"}}), "KEY_MALFORMED"),
        # Adding a key does not help while the app's own secret is wrong, so the words don't say so
        (
            FakeSecrets(
                {"admin": {"k": b"v7:chosen"}, SCOPE: {"cred-key": b"short"}}, bound=("admin", "k")
            ),
            "KEY_MALFORMED",
        ),
        (FakeSecrets(can_create=False), "KEY_NOT_CREATED"),
        (_LostWrite(), "KEY_NOT_READ_BACK"),
    ],
)
async def test_each_key_failure_has_its_own_words(
    backend: FakeSecrets | None, expected: str
) -> None:
    with pytest.raises(CredKeyUnavailableError) as info:
        await resolve_cred_key(app_name=APP, backend=backend, env={}, retry_delays_s=())
    assert info.value.help is ALL_HELP[expected]
    assert "CoDAF" not in info.value.reason


async def test_a_changed_key_does_not_tell_a_partner_to_claim_or_edit_the_database(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await verify_key_checks(db_conn, "pf1:" + "aa" * 32)
    with pytest.raises(CredKeyUnavailableError) as info:
        await verify_key_checks(db_conn, "pf1:" + "bb" * 32)
    assert info.value.help is setup_help.KEY_CHANGED
    assert "claim" not in info.value.help.title


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (PermissionDenied("x"), "CREATOR_FORBIDDEN"),
        (NotFound("x"), "CREATOR_UNKNOWN"),
        ("", "CREATOR_MISSING"),
        ("two words", "CREATOR_MISSING"),
        (SP_ID, "CREATOR_NOT_A_PERSON"),
    ],
)
async def test_each_installer_problem_has_its_own_words(
    db_conn: psycopg.AsyncConnection, answer: object, expected: str
) -> None:
    def get(*, name: str) -> object:
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(creator=answer)

    async def no_sleep(_s: float) -> None:
        return None

    lookup = apps_api_creator_lookup(
        {"DATABRICKS_APP_NAME": APP},
        client_factory=lambda: SimpleNamespace(apps=SimpleNamespace(get=get)),
    )
    binding = await InstallOwnerBinding.boot(
        _settings(), db=db_conn, creator_lookup=lookup, sleep=no_sleep
    )
    assert binding.unavailable_help is ALL_HELP[expected]
    assert SP_ID not in (binding.unavailable_reason or "")


@pytest.mark.parametrize("developer", [False, True])
async def test_the_screen_gets_the_developer_line_only_in_a_developer_install(
    developer: bool,
) -> None:
    extra = {"CODAF_BUILD_VARIANT": "dev", "CODAF_DEVELOPER_MODE": "true"} if developer else {}
    app = create_main_app(settings=_settings(**extra))
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 4444))
    async with httpx.AsyncClient(transport=transport, base_url="https://t") as http:
        body = (
            await http.get("/api/install/status", headers={"X-Forwarded-User": "1@1"})
        ).json()
    assert body["state"] == "unavailable"
    assert body["help"] == setup_help.NO_DATABASE.view(developer_mode=developer)
    assert ("CODAF_OWNER_USER" in str(body)) is developer


async def test_an_unreachable_database_still_stops_the_boot_and_the_log_says_what_to_do(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class _Down:
        def __init__(self, *_a: object, **_k: object) -> None: ...

        async def __aenter__(self) -> None:
            raise psycopg.OperationalError("host=private.example")

        async def __aexit__(self, *_exc: object) -> None: ...

    monkeypatch.setattr(runtime, "bootstrap_runtime", _Down)
    served: list[object] = []
    with (
        caplog.at_level(logging.ERROR, logger="codaf.server"),
        pytest.raises(psycopg.OperationalError),
    ):
        await serve_app(_settings(), "postgresql://x", on_server=served.append)
    assert served == []  # as before: no screen
    assert setup_help.DATABASE_UNREACHABLE_LOG in caplog.text
    assert "private.example" not in caplog.text


# --- The words reach the screen ----------------------------------------------------------------

ME = "partner@example.com"


def test_the_box_is_headed_for_whoever_can_fix_it() -> None:
    for name, words in ALL_HELP.items():
        for_the_user = name in {"CREATOR_NOT_A_PERSON", "CREATOR_MISSING"}
        assert words.view(developer_mode=False)["heading"] == (
            "For the person who will use PartyFact" if for_the_user else "For your workspace admin"
        ), name


async def test_a_boot_without_a_key_serves_the_words_for_that_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _NoKey:
        def __init__(self, *_a: object, **_k: object) -> None: ...

        async def __aenter__(self) -> None:
            raise CredKeyUnavailableError("detail", setup_help.KEY_CHANGED)

        async def __aexit__(self, *_exc: object) -> None: ...

    class _Served(Exception):
        pass

    served: list[DualListenerServer] = []

    def stop_before_listening(server: DualListenerServer) -> None:
        served.append(server)
        raise _Served

    monkeypatch.setattr(runtime, "bootstrap_runtime", _NoKey)
    with pytest.raises(_Served):
        await serve_app(_settings(), "postgresql://x", on_server=stop_before_listening)
    binding = served[0].main_app.state.install_owner
    assert binding.unavailable_reason == "detail"
    assert binding.unavailable_help is setup_help.KEY_CHANGED


async def test_a_claim_that_finds_the_install_locked_gets_the_words_too() -> None:
    settings = _settings(CODAF_CSRF_SECRET="csrf-368")
    binding = InstallOwnerBinding(
        unavailable_reason="detail", unavailable_help=setup_help.NO_DATABASE
    )
    app = create_main_app(settings=settings, install_owner=binding)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 4444))
    async with httpx.AsyncClient(transport=transport, base_url="https://t") as http:
        resp = await http.post(
            "/api/install/claim",
            headers={
                "X-Forwarded-User": "1@1",
                "Origin": f"https://{settings.app_host}",
                "X-CoDAF-CSRF": issue_claim_csrf_token("csrf-368", "1@1"),
            },
        )
    assert resp.status_code == 503
    assert resp.json()["error"]["help"] == setup_help.NO_DATABASE.view(developer_mode=False)


@contextlib.contextmanager
def _marketplace(binding: InstallOwnerBinding) -> Iterator[str]:
    """The app as a Marketplace install runs it (no developer mode), on a loopback port."""

    async def jwks(token: str) -> dict[str, str] | None:
        return {"sub": token.removeprefix("tok:")} if token.startswith("tok:") else None

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"127.0.0.1:{sock.getsockname()[1]}"
        settings = _settings(CODAF_APP_HOST=url, CODAF_ALLOWED_ORIGINS=f"http://{url}")
        assert (settings.build_variant, settings.developer_mode) == ("marketplace", False)
        app = create_main_app(settings=settings, jwks_verifier=jwks, install_owner=binding)
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        try:
            yield f"http://{url}/claim"
        finally:
            server.should_exit = True
            thread.join(timeout=10)


async def test_the_page_lists_exactly_the_sentences_the_server_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def database_down() -> None:
        raise psycopg.OperationalError("host=private.example")

    binding = InstallOwnerBinding(creator=ME)
    monkeypatch.setattr(binding, "owner", database_down)
    app = create_main_app(settings=_settings(), install_owner=binding)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 4444))
    async with httpx.AsyncClient(transport=transport, base_url="https://t") as http:
        down = await http.get("/api/install/status", headers={"X-Forwarded-User": "1@1"})
    assert down.status_code == 503
    no_database = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with pytest.raises(HTTPException) as unset:
        async with request_db_connection(no_database):
            pass
    assert unset.value.status_code == 503

    script = claim_asset("claim.js").decode()
    listed = re.search(r"const SERVER_SENTENCES = \[(.*?)\];", script, re.S)
    assert listed is not None
    assert re.findall(r'"([^"]*)"', listed[1]) == [down.json()["detail"], unset.value.detail]


# Not in a test_e2e_ file: those belong to the frontend lane, and this page is the backend's
@pytest.mark.chrome
def test_a_partner_reads_who_can_fix_it_and_how_on_the_marketplace_page() -> None:
    from playwright.sync_api import Page, expect, sync_playwright

    def says(page: Page, words: SetupHelp) -> None:
        view = words.view(developer_mode=False)
        expect(page.get_by_role("heading", level=1)).to_have_text(view["title"])
        expect(page.locator("#claim-body > p").first).to_have_text(view["problem"])
        box = page.get_by_role("region", name=view["heading"])
        expect(box).to_contain_text(f"Who can fix it: {view['who']}")
        expect(box.locator("li")).to_have_text(view["steps"])
        expect(box.get_by_text("Developer install")).to_have_count(0)
        expect(box.locator("details")).not_to_have_attribute("open", "")
        assert "CODAF_" not in page.locator("body").inner_text()

    def details(page: Page, url: str, title: str) -> str:
        page.goto(url, wait_until="networkidle")
        expect(page.get_by_role("heading", level=1)).to_have_text(title)
        page.get_by_text("Details for support").click()
        return page.locator("details p").inner_text()

    def status_fails_with(page: Page, url: str, **reply: Any) -> str:
        page.unroute("**/api/install/status")
        page.route("**/api/install/status", lambda route: route.fulfill(status=503, **reply))
        return details(page, url, "PartyFact didn't answer")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=shutil.which("google-chrome") or "/usr/bin/google-chrome",
            headless=True,
            args=["--no-sandbox"],
        )
        page = browser.new_context(
            extra_http_headers={
                "X-Forwarded-User": ME,
                "X-Forwarded-Access-Token": f"tok:{ME}",
            }
        ).new_page()
        for words in (
            setup_help.NO_DATABASE,
            setup_help.DATABASE_OF_ANOTHER_INSTALL,
            setup_help.CREATOR_NOT_A_PERSON,
        ):
            with _marketplace(
                InstallOwnerBinding(unavailable_reason="detail", unavailable_help=words)
            ) as url:
                page.goto(url, wait_until="networkidle")
                says(page, words)
        # No database behind a claimable install: the claim itself answers 503
        with _marketplace(InstallOwnerBinding(creator=ME)) as url:
            page.goto(url, wait_until="networkidle")
            page.get_by_role("button", name="Claim this install").click()
            says(page, setup_help.UNKNOWN)

            for sentence in (
                "Database temporarily unavailable",
                "Database connection not configured",
            ):
                shown = status_fails_with(page, url, json={"detail": sentence})
                assert shown == f"HTTP 503: {sentence}"
            for other in (
                "Database temporarily unavailable for partner@example.com",
                "token " + "da" + "pi" + "0123456789abcdef",
                "the password is correct horse battery staple",  # plain words can be a secret too
                ["Database temporarily unavailable"],
            ):
                assert status_fails_with(page, url, json={"detail": other}) == "HTTP 503", other
            html = "<h1>Database temporarily unavailable</h1>"
            assert status_fails_with(page, url, content_type="text/html", body=html) == "HTTP 503"

            # A refused sign-in, from the real server: its own words, after the status code
            page.unroute("**/api/install/status")
            page.set_extra_http_headers({"X-Forwarded-Access-Token": "not-a-token"})
            assert details(page, url, "Couldn't check who you are") == (
                "HTTP 403: Access token JWKS verification failed"
            )
        browser.close()
