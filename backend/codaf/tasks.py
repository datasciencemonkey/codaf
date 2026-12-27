"""Stopping background tasks (#368)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

GRACE_SECONDS = 2.0  # to clean up, before the next cancel
TRIES = 3


async def stop_tasks(tasks: Iterable[asyncio.Task[Any]]) -> None:
    """Cancel ``tasks`` and wait for them to end, whatever they end with.

    One cancel is not enough. On Python 3.11 ``asyncio.wait_for`` drops a cancel that arrives just
    as the awaited call finishes, and libraries use it (``psycopg_pool``, waiting for a free
    connection). A task that has not ended after ``GRACE_SECONDS`` is cancelled again. After
    ``TRIES`` cancels it is logged and left behind, so it never holds the caller for ever.
    """
    mine = set(tasks)
    pending = {task for task in mine if not task.done()}
    for _ in range(TRIES):
        if not pending:
            break
        for task in pending:
            task.cancel()
        try:
            _, pending = await asyncio.wait(pending, timeout=GRACE_SECONDS)
        except asyncio.CancelledError:  # the caller is out of time
            for task in pending:
                task.cancel()
            raise
    for task in mine - pending:
        if not task.cancelled():
            task.exception()  # read, or asyncio logs it
    if pending:
        logger.error("Did not stop after %d cancels, left behind: %s", TRIES,
                     ", ".join(sorted(task.get_name() for task in pending)))
