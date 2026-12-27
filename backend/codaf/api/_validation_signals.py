"""Tells open pages that a validation changed (#374): in this process, with no database query.

Whoever changed a validation calls ``changed`` after the change is committed: the routes in
``api/validations.py``, and the background runner. A page's stream holds ``listen`` for as long as
it is open. Changes that arrive before the page has read the last one count as one: a signal says
"read it again", never what changed.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Iterator

_Listener = tuple[asyncio.AbstractEventLoop, asyncio.Event]
_lock = threading.Lock()
_listening: dict[str, set[_Listener]] = {}


def changed(validation_id: str) -> None:
    """Wake every page that shows this validation. Safe to call from any thread."""
    with _lock:
        listeners = list(_listening.get(validation_id, ()))
    for loop, event in listeners:
        with contextlib.suppress(RuntimeError):  # that page's event loop has closed
            loop.call_soon_threadsafe(event.set)


@contextlib.contextmanager
def listen(validation_id: str) -> Iterator[asyncio.Event]:
    """An event that is set on every change until the block ends. Clear it, then read."""
    listener = (asyncio.get_running_loop(), asyncio.Event())
    with _lock:
        _listening.setdefault(validation_id, set()).add(listener)
    try:
        yield listener[1]
    finally:
        with _lock:
            _listening[validation_id].discard(listener)
            if not _listening[validation_id]:
                del _listening[validation_id]
