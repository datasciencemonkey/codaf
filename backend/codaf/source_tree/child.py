"""The limits of a child process that reads someone else's code.

Its callers start it in its own session, with ``child_env`` and a wall clock, set the address-space
limit in it, and end its whole process group (``codaf.evidence.runner``,
``codaf.validation.repo_source``).
"""

from __future__ import annotations

import contextlib
import os
import signal

MAX_RESULT_BYTES = 16 * 1024 * 1024
CHILD_ADDRESS_SPACE_BYTES = 2 * 1024 * 1024 * 1024


def child_env() -> dict[str, str]:
    """Only what the child needs: no token, key or app setting is inherited."""
    return {"PATH": "/usr/bin:/bin:/usr/local/bin", "LANG": "C.UTF-8"}


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)
