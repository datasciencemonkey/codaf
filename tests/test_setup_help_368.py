"""#368: every state that locks a fresh install says what is wrong, who fixes it and how."""

from __future__ import annotations

import logging
import re
from types import SimpleNamespace

import httpx
import psycopg
import pytest
from databricks.sdk.errors import NotFound, PermissionDenied
from tests.cred_key_support import APP, SCOPE, FakeSecrets

import codaf.runtime as runtime
from codaf.app import create_main_app
from codaf.auth import setup_help
from codaf.auth.cred_key import CredKeyUnavailableError, resolve_cred_key, verify_key_checks
from codaf.auth.install_owner import InstallOwnerBinding, apps_api_creator_lookup
from codaf.auth.setup_help import SetupHelp
from codaf.config import Settings, load_settings
from codaf.server import serve_app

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
    shown = " ".join([view["title"], view["problem"], view["who"], *view["steps"]])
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
