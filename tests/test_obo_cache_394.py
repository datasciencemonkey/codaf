"""The shared in-memory token cache, in the fast suite: both apps depend on it (#394)."""

from __future__ import annotations

import pytest

from codaf.auth.obo_cache import OboTokenCache


def test_a_token_is_gone_when_its_time_is_up() -> None:
    now = 1000.0
    cache = OboTokenCache(ttl_seconds=60, clock=lambda: now)
    cache.update("first")
    now = 1059.0
    assert (cache.get(), cache.has_valid(), cache.remaining_seconds()) == ("first", True, 1.0)
    now = 1060.0
    assert (cache.get(), cache.has_valid(), cache.remaining_seconds()) == (None, False, 0.0)


@pytest.mark.parametrize("bad", [None, "", "  ", "a\nb", "a\rb"])
def test_a_token_that_could_break_a_header_is_ignored(bad: str | None) -> None:
    cache = OboTokenCache()
    cache.update("good")
    cache.update(bad)
    assert cache.get() == "good"
