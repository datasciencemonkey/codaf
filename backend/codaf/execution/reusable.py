"""Reusable Sandboxes and the owner's Sandbox setting (#290): the Lakebase side.

The owner picks one global mode: a new Sandbox for each run (``new_each_run``, the default:
no row), or ``reuse`` one Sandbox that PartyFact created and hardened (``codaf.
reusable_sandboxes``). The record is written before the Sandbox exists, under the id the
Sandbox is then created with, so ownership always comes from this row and never from a name
alone. Sandboxes PartyFact did not create are never listed here, so never touched.

Lifecycle of a record: ``creating`` (the worker creates it with persistence on and runs the
root bootstrap and hardening), then ``ready`` or ``failed``. A stopped one is started again by
the next run and hardened again (owner decision, 2026-12-21; accepted residual: a restart gives
the image's sudo back and its boot runs the image's own code from the persisted home before
PartyFact can harden it again, so a file an earlier run planted there gets root once per
restart). ``failed``: its guardrails could not be confirmed. ``retired``: deleted outside
PartyFact. ``deleted`` once the owner deletes it (the row stays: it is the audit record). No
PartyFact path deletes a reusable Sandbox by itself (``SandboxClient.delete`` refuses its id). A
setting that points at one that is no longer ready falls back to ``new_each_run``.

#315, "Prefer same Sandbox when available": runs share it, each as its own worker in its own
folder, while it is available (``SHARED_SANDBOX_CAPACITY`` active runs, open chats included, and
``SHARED_MIN_LEFT_SECONDS`` before its 24 h cap; ``codaf.worker.boxes`` decides). Otherwise a run
gets a Sandbox of its own: it never waits.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Literal

from codaf.interfaces.sandbox import is_reusable_sandbox_name, new_reusable_sandbox_name

Mode = Literal["new_each_run", "reuse"]
MODE_NEW: Mode = "new_each_run"
MODE_REUSE: Mode = "reuse"
STATUS_CREATING = "creating"
STATUS_READY = "ready"
STATUS_FAILED = "failed"
STATUS_RETIRED = "retired"
STATUS_DELETED = "deleted"
# The states a run holds its Sandbox in (the worker's in-flight states, loop._IN_FLIGHT_STATES)
BUSY_RUN_STATES = ("dispatched", "running", "publishing")
# #315: how many active runs (open chats included) a shared Sandbox takes at once, and how long
# it must have left before the platform's 24 h per-start cap stops it (the run's 240 min limit)
SHARED_SANDBOX_CAPACITY = 4
SHARED_MIN_LEFT_SECONDS = 240 * 60
SANDBOX_START_CAP_SECONDS = 24 * 3600
# A few are plenty for one owner; each one runs (and costs) until its 24 h cap or a Stop
MAX_REUSABLE_SANDBOXES = 3
# Owner decision (2026-12-21): never idle-stop. 0 turns the platform's inactivity stop off
# (accepted live, spec reads "0s"), so it runs until the platform's 24 h per-start cap or a Stop.
REUSABLE_IDLE_TIMEOUT_SECONDS = 0
REASON_MAX_CHARS = 500
GONE = "It no longer exists: it was deleted outside PartyFact"

# #290, as sandbox-agent in a reused Sandbox. kill(-1) ends every other process of the uid
# (never the caller; root's are out of reach), so nothing an earlier run left keeps running.
# Then it clears what a later process loads on its own: Python's user site (on the persisted
# home, read by every python that is not -I) and Codex's global instructions, and fails closed
# when it cannot (an earlier run could have locked them with chmod). "$1" = start also empties
# the skill dirs and joined runs' own skills (#315; the run's are unpacked next), drops the
# setuid and setgid bits of the agent's own files (harmless, but nothing needs them) and refuses
# any file under the home that is not the agent's (lost+found aside): only something that ran as
# root makes one. Every failure prints PF_FAIL; only a clean pass prints PF_OK.
REUSED_RESET_SH = (
    'kill -KILL -1 2>/dev/null; '
    'clear() { for p in "$@"; do if [ -e "$p" ] || [ -L "$p" ]; then '
    'chmod -R u+rwX -- "$p" 2>/dev/null; rm -rf -- "$p"; '
    'if [ -e "$p" ] || [ -L "$p" ]; then echo "PF_FAIL could not clear $p"; exit 0; fi; '
    'fi; done; }; '
    'clear "$HOME"/.local/lib/python3* "$HOME/.pfx/AGENTS.md" "$HOME/.pfx/AGENTS.override.md"; '
    '[ "$1" = start ] || { echo PF_OK; exit 0; }; '
    'clear "$HOME/.claude/skills" "$HOME/.agents/skills" "$HOME/.pf-skills-runs"; '
    'find "$HOME" -xdev -path "$HOME/lost+found" -prune -o -user "$(id -u)" -perm /6000 '
    '-exec chmod ug-s {} + 2>/dev/null; '
    'f=$(find "$HOME" -xdev -path "$HOME/lost+found" -prune -o '
    '\\( ! -user "$(id -u)" -o -perm /6000 \\) -print -quit 2>&1) '
    '|| { echo "PF_FAIL could not check the home"; exit 0; }; '
    'if [ -n "$f" ]; then echo "PF_FAIL a file under the home is not the agent\'s"; '
    'else echo PF_OK; fi'
)


def reused_reset_argv(phase: Literal["start", "end"]) -> tuple[str, ...]:
    """``start``: before a run (the prepare); ``end``: the run's attempt is over (cleanup).

    #315: only when no other run is active in the Sandbox (it ends every process of the uid);
    otherwise a run ends alone (``run_end_argv``) and a joining run skips it."""
    return ("/bin/sh", "-c", REUSED_RESET_SH, "pf-reset", phase)


# #315, as sandbox-agent under `python3 -I` (nothing from the home): end one run's processes and
# nothing else. A process is the run's when it carries the run's id (PF_RUN_ID, which its host,
# runners, tmux and claude get from the wrapper) or its Omni host id in its env, or works in the
# run's work dir (its launcher, wrapper, host and claude do). A process the agent started and
# stripped of both marks, elsewhere, outlives it: the next reset of an empty Sandbox ends it.
RUN_END_PY = r"""
import os, signal, sys, time
run_id, host_id, root = sys.argv[1:4]
me, uid = os.getpid(), os.getuid()
work = os.path.normpath(os.path.join(root, run_id))
by_cwd = not os.path.islink(work)  # an agent's link to another run's dir is never followed
marks = {b"PF_RUN_ID=" + run_id.encode()}
if host_id:
    marks.add(b"OMNIGENT_HOST_ID=" + host_id.encode())
def theirs(pid):
    try:
        if pid == me or os.stat(f"/proc/{pid}").st_uid != uid:
            return False
        cwd = os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        cwd = ""
    if by_cwd and (cwd == work or cwd.startswith(work + "/")):
        return True
    try:
        with open(f"/proc/{pid}/environ", "rb") as fh:
            return bool(marks.intersection(fh.read().split(b"\0")))
    except OSError:
        return False
for _ in range(5):
    found = [p for p in map(int, filter(str.isdigit, os.listdir("/proc"))) if theirs(p)]
    if not found:
        break
    for pid in found:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    time.sleep(0.2)
print("PF_OK")
"""
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")
_HOST_RE = re.compile(r"^[0-9a-f]{32}$")
# Where each run's work dir is in the Sandbox (codaf.execution.sandbox.WORK_ROOT)
WORK_ROOT = "/home/sandbox-agent/.partyfact"


def run_end_argv(run_id: str, host_id: str | None, *, work_root: str = WORK_ROOT) -> (
    tuple[str, ...]
):
    """End ``run_id``'s processes in a shared Sandbox, and only its (``RUN_END_PY``)."""
    if not _ID_RE.fullmatch(run_id) or (host_id and not _HOST_RE.fullmatch(host_id)):
        raise ValueError("unsafe run or host id")
    return ("/usr/bin/python3", "-I", "-c", RUN_END_PY, run_id, host_id or "", work_root)


_BOX_COLUMNS = (
    "sandbox_id, owner_user, status, status_reason, hardening, created_at, ready_at, deleted_at"
)


@dataclass(frozen=True, slots=True)
class Hardening:
    """What a reusable Sandbox's one root bootstrap installed, so each later run can check it.

    ``attempt_id``/``run_id``/``run_folder`` are the bootstrap's own (a pseudo run, never a
    ``codaf.runs`` row); ``manifest_sha256`` is the sha256 of the install manifest it wrote,
    which also covers every installed file's hash.
    """

    attempt_id: str
    run_id: str
    run_folder: str
    warehouse_id: str
    manifest_sha256: str
    # How a restart is told apart (each changes on every stop and start, verified live): the
    # kernel's boot id read inside, and the platform's update_time, which nothing inside the
    # Sandbox (root included) can change
    boot_id: str = ""
    platform_updated_at: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, raw: Any) -> Hardening | None:
        data = json.loads(raw) if isinstance(raw, str | bytes) else raw
        if not isinstance(data, dict):
            return None
        try:
            return cls(**{k: str(data[k]) for k in cls.__slots__})  # type: ignore[attr-defined]
        except KeyError:
            return None  # an older record: it cannot be checked, so it is never used


@dataclass(frozen=True, slots=True)
class ReusableBox:
    """One ``codaf.reusable_sandboxes`` row. Its id and its name are the same string."""

    sandbox_id: str
    owner_user: str
    status: str
    status_reason: str | None
    hardening: Hardening | None
    created_at: datetime
    ready_at: datetime | None
    deleted_at: datetime | None

    @property
    def name(self) -> str:
        return self.sandbox_id

    @property
    def hardening_run_id(self) -> str:
        """The bootstrap's pseudo run id (``box-<hex>``): names its run folder."""
        return self.sandbox_id.removeprefix("pf-")


def _box(row: tuple[Any, ...]) -> ReusableBox:
    return ReusableBox(
        sandbox_id=str(row[0]),
        owner_user=str(row[1]),
        status=str(row[2]),
        status_reason=row[3],
        hardening=Hardening.from_json(row[4]) if row[4] is not None else None,
        created_at=row[5],
        ready_at=row[6],
        deleted_at=row[7],
    )


def short_reason(text: str) -> str:
    return " ".join(str(text).split())[:REASON_MAX_CHARS]


async def get_setting(conn: Any, owner: str) -> tuple[Mode, str | None]:
    """``(mode, sandbox_id)``; no row is ``new_each_run``."""
    cur = await conn.execute(
        "SELECT mode, sandbox_id FROM codaf.sandbox_settings WHERE owner_user = %s", (owner,)
    )
    row = await cur.fetchone()
    if row is None:
        return MODE_NEW, None
    return (MODE_REUSE if row[0] == MODE_REUSE else MODE_NEW), row[1]


async def set_setting(
    conn: Any, *, owner: str, team_id: str, mode: Mode, sandbox_id: str | None
) -> None:
    await conn.execute(
        """
        INSERT INTO codaf.sandbox_settings
          (owner_user, team_id, launched_by, factory_id, mode, sandbox_id, updated_at)
        VALUES (%s, %s, %s, NULL, %s, %s, NOW())
        ON CONFLICT (owner_user) DO UPDATE
        SET mode = EXCLUDED.mode, sandbox_id = EXCLUDED.sandbox_id, updated_at = NOW()
        WHERE (codaf.sandbox_settings.mode, codaf.sandbox_settings.sandbox_id)
              IS DISTINCT FROM (EXCLUDED.mode, EXCLUDED.sandbox_id)
        """,
        (owner, team_id, owner, mode, sandbox_id if mode == MODE_REUSE else None),
    )


async def list_boxes(conn: Any, owner: str) -> list[ReusableBox]:
    """The owner's reusable Sandboxes that are not deleted, oldest first."""
    cur = await conn.execute(
        f"SELECT {_BOX_COLUMNS} FROM codaf.reusable_sandboxes "  # noqa: S608 - constant columns
        "WHERE owner_user = %s AND status <> 'deleted' ORDER BY created_at, sandbox_id",
        (owner,),
    )
    return [_box(r) for r in await cur.fetchall()]


async def get_box(conn: Any, owner: str, name: str, *, for_update: bool = False) -> (
    ReusableBox | None
):
    """The owner's record for ``name``, deleted ones included; None for anything else."""
    if not is_reusable_sandbox_name(name):
        return None
    lock = " FOR UPDATE" if for_update else ""
    cur = await conn.execute(
        f"SELECT {_BOX_COLUMNS} FROM codaf.reusable_sandboxes "  # noqa: S608 - constant columns
        f"WHERE sandbox_id = %s AND owner_user = %s{lock}",
        (name, owner),
    )
    row = await cur.fetchone()
    return _box(row) if row is not None else None


async def get_box_by_id(conn: Any, sandbox_id: str) -> ReusableBox | None:
    cur = await conn.execute(
        f"SELECT {_BOX_COLUMNS} FROM codaf.reusable_sandboxes "  # noqa: S608 - constant columns
        "WHERE sandbox_id = %s",
        (sandbox_id,),
    )
    row = await cur.fetchone()
    return _box(row) if row is not None else None


async def create_box(conn: Any, *, owner: str, team_id: str) -> ReusableBox | None:
    """A new ``creating`` record, or the owner's one still being created (idempotent).

    None when the owner already has ``MAX_REUSABLE_SANDBOXES`` that are not deleted.
    """
    boxes = await list_boxes(conn, owner)
    creating = [b for b in boxes if b.status == STATUS_CREATING]
    if creating:
        return creating[0]
    if len(boxes) >= MAX_REUSABLE_SANDBOXES:
        return None
    cur = await conn.execute(
        f"""
        INSERT INTO codaf.reusable_sandboxes
          (sandbox_id, owner_user, team_id, launched_by, factory_id, status)
        VALUES (%s, %s, %s, %s, NULL, 'creating')
        RETURNING {_BOX_COLUMNS}
        """,  # noqa: S608 - constant columns
        (new_reusable_sandbox_name(), owner, team_id, owner),
    )
    row = await cur.fetchone()
    assert row is not None
    return _box(row)


async def in_use_by(conn: Any, sandbox_id: str) -> str | None:
    """The run that holds the Sandbox now (dispatched, running or publishing in it), or None."""
    cur = await conn.execute(
        """
        SELECT run_id FROM codaf.runs
        WHERE sandbox_id = %s AND state = ANY(%s::text[])
        ORDER BY started_at LIMIT 1
        """,
        (sandbox_id, list(BUSY_RUN_STATES)),
    )
    row = await cur.fetchone()
    return str(row[0]) if row is not None else None


async def fall_back_from(conn: Any, sandbox_id: str) -> None:
    """A setting that points at ``sandbox_id`` goes back to a new Sandbox for each run."""
    await conn.execute(
        """
        UPDATE codaf.sandbox_settings
        SET mode = 'new_each_run', sandbox_id = NULL, updated_at = NOW()
        WHERE sandbox_id = %s
        """,
        (sandbox_id,),
    )


async def mark_deleted(conn: Any, *, sandbox_id: str, deleted_by: str) -> None:
    """The owner deleted it: the row stays as the audit record; the setting falls back."""
    await fall_back_from(conn, sandbox_id)
    await conn.execute(
        """
        UPDATE codaf.reusable_sandboxes
        SET status = 'deleted', deleted_at = NOW(), deleted_by = %s, updated_at = NOW()
        WHERE sandbox_id = %s AND status <> 'deleted'
        """,
        (deleted_by, sandbox_id),
    )


async def reuse_box_for(conn: Any, owner: str) -> ReusableBox | None:
    """The reusable Sandbox the owner's setting picks, or None for a new one each run."""
    mode, sandbox_id = await get_setting(conn, owner)
    if mode != MODE_REUSE or sandbox_id is None:
        return None
    box = await get_box_by_id(conn, sandbox_id)
    return box if box is not None and box.owner_user == owner else None


async def active_run_ids(conn: Any, sandbox_id: str) -> set[str]:
    """#315: the runs active in the Sandbox now: dispatched, running or publishing in it, or
    with a chat open (or closing) in it."""
    cur = await conn.execute(
        """
        SELECT run_id FROM codaf.runs WHERE sandbox_id = %s AND state = ANY(%s::text[])
        UNION
        SELECT run_id FROM codaf.run_chats WHERE sandbox_id = %s AND state IN ('open', 'closing')
        """,
        (sandbox_id, list(BUSY_RUN_STATES), sandbox_id),
    )
    return {str(row[0]) for row in await cur.fetchall()}


def seconds_left(updated_at: str | None, now: datetime) -> float | None:
    """#315: how long a running Sandbox has before its 24 h per-start cap. The platform's
    update_time changes on every stop and start (#290, live), so a running one's is its start.
    None when it cannot be read."""
    if not updated_at:
        return None
    try:
        started = datetime.fromisoformat(updated_at)
    except ValueError:
        return None
    if started.tzinfo is None:
        return None
    return SANDBOX_START_CAP_SECONDS - (now - started).total_seconds()
