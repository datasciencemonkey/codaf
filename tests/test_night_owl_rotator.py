"""TDD: the Night Owl proactive rotator loop (no network, fake clock) (#122)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

EXTRAS_SRC = Path(__file__).resolve().parent.parent / "extras" / "codaf_night_owl"
if str(EXTRAS_SRC) not in sys.path:
    sys.path.insert(0, str(EXTRAS_SRC))

from codaf_night_owl.rotator import (  # noqa: E402
    ProactiveRotator,
    RotationStopped,
    schedule_next,
)


class FakeTime:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += max(0.0, seconds)
        await asyncio.sleep(0)


def test_schedule_rotates_lead_seconds_before_expiry_but_never_spins() -> None:
    assert schedule_next(10_000.0, now=5_000.0, lead=1_200, min_wait=30) == 8_800.0
    assert schedule_next(5_100.0, now=5_000.0, lead=1_200, min_wait=30) == 5_030.0


async def test_rotates_ahead_of_expiry_and_retries_transient_failures() -> None:
    ft = FakeTime()
    start = ft.t
    rotated_at: list[float] = []
    plan = ["ok", "boom", "ok", "stop"]

    async def rotate_once() -> float:
        step = plan.pop(0)
        if step == "boom":
            raise RuntimeError("IdP 503")
        if step == "stop":
            raise RotationStopped("PAUSED_AUTH")
        rotated_at.append(ft.t)
        return ft.t + 3600

    rot = ProactiveRotator(rotate_once, lead_seconds=1200, clock=ft.clock, sleep=ft.sleep)
    rot.start(access_expires_at=start + 3600)
    await asyncio.wait_for(rot.wait_stopped(), timeout=2)

    assert rotated_at[0] == start + 2400  # 20 min before the first token's expiry
    # failure 1h later is retried after 15s; the retry succeeds and is rescheduled from its expiry
    assert rotated_at[1] == start + 2400 + 2400 + 15
    assert rot.consecutive_failures == 0
    assert rot.last_refresh_at == rotated_at[1]
    assert rot.running is False


async def test_stop_cancels_a_sleeping_loop() -> None:
    calls: list[int] = []

    async def rotate_once() -> float:
        calls.append(1)
        return 0.0

    rot = ProactiveRotator(rotate_once, lead_seconds=1200)  # real clock and sleep
    import time

    rot.start(access_expires_at=time.time() + 3600)
    await asyncio.sleep(0.01)
    assert rot.running and rot.next_refresh_at is not None
    await rot.stop()
    assert rot.running is False and calls == []
