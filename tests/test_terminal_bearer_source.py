"""TDD tests for the single terminal bearer-source seam (#121)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import yaml

from codaf.protocols import FakeCredentialBroker
from codaf.terminal.bearer_sidecar import OboTokenCache, TerminalBearerSidecar
from codaf.terminal.bearer_source import (
    OBO_MODE,
    OBO_USER_API_SCOPES,
    Bearer,
    TerminalBearerSource,
    jwt_expiry,
    obo_bearer_source,
)

WALL = 1_900_000_000.0


def _jwt(exp: int) -> str:
    def _b64(obj: dict[str, object]) -> str:
        raw = json.dumps(obj).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    return f"{_b64({'alg': 'RS256'})}.{_b64({'exp': exp, 'sub': 'owner'})}.c2ln"


def test_bearer_repr_never_shows_the_token() -> None:
    bearer = Bearer(token="super-secret-obo", expires_on=123)
    assert "super-secret-obo" not in repr(bearer)
    assert "123" in repr(bearer)


def test_jwt_expiry_reads_exp_and_ignores_opaque_tokens() -> None:
    assert jwt_expiry(_jwt(1_900_000_500)) == 1_900_000_500
    assert jwt_expiry("dapi-opaque-token") is None
    assert jwt_expiry("a.b.c") is None
    assert jwt_expiry("") is None


async def test_obo_source_prefers_obo_with_integer_capped_expiry() -> None:
    mono = 100.0
    cache = OboTokenCache(ttl_seconds=3300.0, clock=lambda: mono)
    cache.update("opaque-obo")
    source = obo_bearer_source(cache, FakeCredentialBroker(), wall_clock=lambda: WALL)

    bearer = await source()
    assert bearer is not None
    assert bearer.token == "opaque-obo"
    # Integer epoch (the Go SDK parses expires_on as json.Number.Int64()), capped at 10 min so
    # long-lived SDK clients come back for the freshest OBO token.
    assert isinstance(bearer.expires_on, int)
    assert bearer.expires_on == int(WALL) + 600


async def test_obo_source_never_advertises_past_cache_ttl_or_jwt_exp() -> None:
    mono = 0.0
    cache = OboTokenCache(ttl_seconds=3300.0, clock=lambda: mono)
    cache.update(_jwt(int(WALL) + 120))
    source = obo_bearer_source(cache, None, wall_clock=lambda: WALL)
    bearer = await source()
    assert bearer is not None and bearer.expires_on == int(WALL) + 120

    cache.update("opaque-obo")
    mono = 3300.0 - 45.0  # 45s left in the in-memory cache
    bearer = await source()
    assert bearer is not None and bearer.expires_on == int(WALL) + 45


async def test_obo_source_skips_an_expired_jwt_and_falls_back_to_broker() -> None:
    cache = OboTokenCache(ttl_seconds=3300.0)
    cache.update(_jwt(int(WALL) - 5))
    source = obo_bearer_source(cache, FakeCredentialBroker(), wall_clock=lambda: WALL)
    bearer = await source()
    assert bearer is not None
    assert bearer.token == "fake-databricks-token"
    assert bearer.expires_on == int(WALL) + 600


async def test_obo_source_returns_none_without_obo_or_usable_broker() -> None:
    cache = OboTokenCache()
    assert await obo_bearer_source(cache, None)() is None
    for state in ("UNAUTHENTICATED", "INTERACTIVE_OBO_ONLY", "PAUSED_AUTH"):
        broker = FakeCredentialBroker(state=state)
        assert await obo_bearer_source(cache, broker)() is None

    class _Boom(FakeCredentialBroker):
        async def get_access_token(self) -> str:
            raise RuntimeError("idp down")

    assert await obo_bearer_source(cache, _Boom())() is None
    assert await obo_bearer_source(cache, FakeCredentialBroker(token="a\nb"))() is None


async def test_terminal_bearer_source_is_the_one_swappable_seam() -> None:
    async def _first() -> Bearer | None:
        return Bearer(token="first", expires_on=1)

    async def _second() -> Bearer | None:
        return Bearer(token="second", expires_on=2)

    async def _broken() -> Bearer | None:
        raise RuntimeError("boom")

    seam = TerminalBearerSource(_first)
    assert seam.mode == OBO_MODE == "OBO"
    assert (await seam()) == Bearer(token="first", expires_on=1)

    assert seam.scopes == OBO_USER_API_SCOPES
    seam.use(_second, mode="Unattended", scopes=("model-serving",))
    assert seam.mode == "Unattended"
    assert seam.scopes == ("model-serving",)
    assert (await seam()).token == "second"  # type: ignore[union-attr]

    seam.use(_broken, mode="OBO", scopes=OBO_USER_API_SCOPES)
    assert await seam() is None  # a failing source never raises into a consumer


async def test_sidecar_resolves_through_the_shared_seam() -> None:
    async def _source() -> Bearer | None:
        return Bearer(token="from-seam", expires_on=9)

    seam = TerminalBearerSource(_source)
    sidecar = TerminalBearerSidecar(obo_cache=OboTokenCache(), bearer_source=seam)
    assert sidecar.bearer_source is seam
    assert await sidecar.resolve_bearer() == "from-seam"
    assert await sidecar.has_bearer() is True


def test_obo_scopes_match_databricks_yml_user_api_scopes() -> None:
    dab = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "databricks.yml").read_text(encoding="utf-8")
    )
    # The terminal runs only on dev deploys, so the dev target's list is the one OBO bearers get.
    scopes = dab["targets"]["dev"]["resources"]["apps"]["codaf_app"]["user_api_scopes"]
    assert tuple(scopes) == OBO_USER_API_SCOPES


async def test_bearers_carry_their_origin_so_status_never_mislabels_broker_tokens() -> None:
    cache = OboTokenCache()
    cache.update("opaque-obo")
    src = obo_bearer_source(cache, FakeCredentialBroker(), wall_clock=lambda: WALL)
    assert (await src()).origin == "obo"  # type: ignore[union-attr]
    cache.clear()
    assert (await src()).origin == "broker"  # type: ignore[union-attr]


async def test_swapping_the_source_notifies_listeners_without_the_token() -> None:
    async def _src() -> Bearer | None:
        return Bearer(token="x", expires_on=1)

    seam = TerminalBearerSource(_src)
    calls: list[tuple[object, ...]] = []
    seam.add_listener(lambda *a: calls.append(a))
    seam.use(_src, mode="Other", scopes=())
    assert calls == [()]
