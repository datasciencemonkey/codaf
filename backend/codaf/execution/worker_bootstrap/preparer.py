"""``SandboxWorkerPreparer``: the ``prepare_worker`` implementation (spec §9.0, §9.2, §7.3).

``await preparer(sandbox_client, attempt)`` on a fresh Sandbox, in order:

1. Resolve the ``ai_decide`` warehouse: the install setting, else discovery inside the Sandbox
   as ``sandbox-agent`` (first serverless PRO warehouse, RUNNING preferred; §9.2). Cached per
   workspace host.
2. Render the fixed files and the bootstrap script; upload the script to a staging path; with
   one short ``sudo`` call, install it root-owned ``0700`` at ``BOOTSTRAP_SCRIPT_PATH`` and check
   the **installed** copy's sha256, so root runs exactly the bytes PartyFact rendered.
3. Start it with ``nohup sudo -n /bin/bash …`` (``exec`` stops at ~45 s) and poll for the
   sentinel (or the failure marker). The sentinel must hold the attempt ID.
4. Verify every installed file and directory: owner ``0:0``, the expected mode, and the
   expected sha256 for files (symlinks fail).
5. Run the five preflight checks as ``sandbox-agent``; ``ensure_preflight_passed`` raises on any
   failure.
6. Check ``/workspace/codaf`` exists and is writable by ``sandbox-agent``.
7. Upload the worker's skills archive (``codaf.skills.archive``: the Databricks agent skills,
   plus the track's partner skills when the attempt has a track, #181, unless the run's owner
   turned the built-in skill pack off, #280; then the owner's added skills) and unpack it **as**
   ``sandbox-agent`` into ``~/.claude/skills`` (Claude Code) and ``~/.agents/skills`` (Codex),
   then check every file's sha256 in both places. ``~/.pf-skills-plugin`` exposes the first as a
   plugin, because claude runs with ``--setting-sources=`` and loads no user skills (#239).
8. Write the harness's user launch file (``~/.claude/settings.json`` or ``~/.pfx/config.toml``)
   as ``sandbox-agent``. Claude launches no longer read theirs (``--setting-sources=``, #239);
   the managed drop-in carries the same gateway env and ``apiKeyHelper``.

Exactly two commands ever run as root, both with fixed argv: the install step and the start
step. The skills step runs after the privilege drop and the preflight, so it cannot run as
root even by mistake. Every failure raises ``HardeningFailedError``; this never creates or
deletes a Sandbox and never launches the agent.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import posixpath
import re
import time
from collections.abc import Awaitable, Callable
from typing import NoReturn

from codaf.execution.worker_bootstrap import files as fixed_files
from codaf.execution.worker_bootstrap.preflight import run_preflight
from codaf.execution.worker_bootstrap.script import (
    BOOTSTRAP_FAILED_PATH,
    MANAGED_DIRS,
    WORKER_WORK_DIRS,
    BootstrapPlan,
    render_bootstrap_script,
)
from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings, validate_warehouse_id
from codaf.interfaces.sandbox import SandboxClient, SandboxClientError
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    BOOTSTRAP_SCRIPT_PATH,
    BOOTSTRAP_SENTINEL_PATH,
    SKILLS_PLUGIN_HOME_RELATIVE,
    SKILLS_PLUGIN_NAME,
    AgentHarness,
    HardeningFailedError,
    PreflightCheck,
    PreparedWorker,
    WorkerAttempt,
    ensure_preflight_passed,
)
from codaf.skills.archive import AddedSkill, SkillsArchive, build_worker_skills_archive

logger = logging.getLogger(__name__)

EXEC_TIMEOUT_SECONDS = 30

INSTALL_SH = (
    'set -e; install -D -o root -g root -m 0700 "$2" "$3"; rm -f "$2"; '
    'printf "%s  %s\\n" "$1" "$3" | sha256sum -c --status || { rm -f "$3"; exit 1; }'
)
START_SH = 'nohup sudo -n /bin/bash "$1" >/dev/null 2>&1 </dev/null &'
POLL_SH = (
    'if [ -e "$2" ]; then echo FAILED; head -c 512 "$2"; '
    'elif [ -e "$1" ]; then echo DONE; head -c 256 "$1"; '
    "else echo PENDING; fi"
)
VERIFY_SH = (
    'for f in "$@"; do '
    'if [ -L "$f" ]; then echo "LINK - $f"; continue; fi; '
    'if ! s=$(stat -c "%u:%g:%a" "$f" 2>/dev/null); then echo "MISSING - $f"; continue; fi; '
    'if [ -d "$f" ]; then echo "$s:d - $f"; '
    'else h=$(sha256sum < "$f" | cut -d" " -f1); echo "$s:f $h $f"; fi; '
    "done"
)
WORKDIR_SH = (
    'for d in "$@"; do if [ ! -d "$d" ] || [ -L "$d" ] || [ ! -w "$d" ]; then '
    'echo "PF_FAIL $d"; exit 0; fi; done; echo PF_OK'
)
WRITE_USER_SH = (
    'set -e; umask 077; t="$HOME/$1"; mkdir -p "$(dirname "$t")"; '
    'printf %s "$2" | base64 -d > "$t.pf-tmp"; mv -f "$t.pf-tmp" "$t"'
)
# As sandbox-agent: $1 sha256, $2 staged tar, then the skill names. Each skill dir is replaced
# whole (so an image's same-named skill cannot leave stale files), then every file is hashed.
# The plugin dir (#239) is recreated each time: a manifest plus `skills` -> ~/.claude/skills.
SKILL_DIRS = (".claude/skills", ".agents/skills")
_SKILLS_PLUGIN_MANIFEST = json.dumps(
    {"name": SKILLS_PLUGIN_NAME, "version": "1.0.0",
     "description": "PartyFact worker skills (~/.claude/skills)"},
    separators=(",", ":"),
)
assert "'" not in _SKILLS_PLUGIN_MANIFEST  # it sits inside single quotes in SKILLS_SH
SKILLS_SH = (
    'set -eu; umask 022; sum=$1; tar_path=$2; shift 2; '
    'printf "%s  %s\\n" "$sum" "$tar_path" | sha256sum -c --status; '
    'for d in "$HOME/.claude/skills" "$HOME/.agents/skills"; do mkdir -p "$d"; '
    'for s in "$@"; do rm -rf -- "${d:?}/$s"; done; '
    'tar -x -z -f "$tar_path" -C "$d" --no-same-owner --no-same-permissions; done; '
    'rm -f -- "$tar_path"; '
    f'p="$HOME/{SKILLS_PLUGIN_HOME_RELATIVE}"; rm -rf -- "$p"; mkdir -p "$p/.claude-plugin"; '
    f"printf '%s' '{_SKILLS_PLUGIN_MANIFEST}' > \"$p/.claude-plugin/plugin.json\"; "
    'ln -s "$HOME/.claude/skills" "$p/skills"; '
    'for d in "$HOME/.claude/skills" "$HOME/.agents/skills"; do echo "DIR $d"; '
    # No names (the pack off, nothing added): `find` alone would list the whole dir
    '(cd "$d" && { [ $# -eq 0 ] || find "$@" -type f -exec sha256sum {} +; }); done'
)
DISCOVER_WAREHOUSE_PY = """
import json, subprocess, sys, urllib.request
host, cli = sys.argv[1], sys.argv[2]
out = subprocess.run(
    [cli, "auth", "describe", "--profile", "DEFAULT", "--sensitive", "--output", "json"],
    capture_output=True, timeout=20, check=True,
).stdout
tok = json.loads(out)["details"]["configuration"]["token"]["value"]
req = urllib.request.Request(host + "/api/2.0/sql/warehouses",
                             headers={"Authorization": "Bearer " + tok})
data = json.load(urllib.request.urlopen(req, timeout=20))
best = ""
for w in data.get("warehouses") or []:
    if w.get("enable_serverless_compute") and w.get("warehouse_type") == "PRO":
        if w.get("state") == "RUNNING":
            best = w["id"]
            break
        best = best or w["id"]
print(best)
"""

USER_LAUNCH_PATHS = {
    AgentHarness.CLAUDE: ".claude/settings.json",
    AgentHarness.CODEX: f"{fixed_files.CODEX_HOME_RELATIVE}/config.toml",
}

_STAGING_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def staging_path(attempt_id: str) -> str:
    if not _STAGING_RE.match(attempt_id):
        raise ValueError("unsafe attempt id")
    return f"/tmp/pf-bootstrap-{attempt_id}.sh"  # noqa: S108 - a path inside the Sandbox


def _short(text: str) -> str:
    return " ".join(text.split())[:200]


def skills_staging_path(attempt_id: str) -> str:
    if not _STAGING_RE.match(attempt_id):
        raise ValueError("unsafe attempt id")
    return f"/tmp/pf-skills-{attempt_id}.tar.gz"  # noqa: S108 - a path inside the Sandbox


def check_skills_listing(listing: str, archive: SkillsArchive) -> None:
    """``SKILLS_SH``'s output must list exactly the archive's files, by hash, in both dirs."""
    want = {hashlib.sha256(data).hexdigest() + "  " + rel for rel, data in archive.files.items()}
    seen: dict[str, set[str]] = {}
    current: str | None = None
    for line in listing.splitlines():
        if line.startswith("DIR "):
            current = next((d for d in SKILL_DIRS if line.endswith(f"/{d}")), None)
            if current is None or current in seen:
                raise ValueError("unexpected skills directory in the listing")
            seen[current] = set()
        elif line and current is not None:
            seen[current].add(line)
        elif line:
            raise ValueError("skills listing has a line before its directory")
    for d in SKILL_DIRS:
        if seen.get(d) != want:
            raise ValueError(f"skills do not match in ~/{d}")


class SandboxWorkerPreparer:
    """The ``prepare_worker`` slot object. One instance serves every attempt."""

    def __init__(
        self,
        settings: WorkerGuardSettings,
        *,
        poll_interval_seconds: float = 1.0,
        bootstrap_timeout_seconds: float = 120.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self._poll = poll_interval_seconds
        self._timeout = bootstrap_timeout_seconds
        self._sleep = sleep
        self._clock = clock
        self._warehouses: dict[str, str] = {}
        # #187: the owner's published added skills (Lakebase), read at each attempt so a skill
        # approved now reaches the next run. None = vendored skills only.
        self.added_skills: Callable[[], Awaitable[list[AddedSkill]]] | None = None
        # #280: whether the run's owner has the built-in skill pack on (Lakebase, by run id),
        # read at each attempt so only runs prepared after a switch follow it. None = on.
        self.builtin_skills_on: Callable[[str], Awaitable[bool]] | None = None

    async def __call__(
        self, sandbox_client: SandboxClient, attempt: WorkerAttempt
    ) -> PreparedWorker:
        checks: tuple[PreflightCheck, ...] = ()
        try:
            warehouse_id = await self._warehouse(sandbox_client, attempt)
            plan = BootstrapPlan(
                attempt_id=attempt.attempt_id,
                files=fixed_files.render_fixed_files(attempt, self.settings, warehouse_id),
            )
            await self._install_and_start(sandbox_client, attempt, render_bootstrap_script(plan))
            await self._await_sentinel(sandbox_client, attempt)
            await self._verify_installed(sandbox_client, attempt, plan)
            checks = await run_preflight(sandbox_client, attempt.sandbox_id)
            ensure_preflight_passed(attempt, checks)
            await self._check_workdir(sandbox_client, attempt)
            await self._install_skills(sandbox_client, attempt)
            await self._write_launch_file(sandbox_client, attempt)
        except HardeningFailedError:
            raise
        except Exception as exc:  # noqa: BLE001 - every failure is hardening_failed
            if not isinstance(exc, SandboxClientError | ValueError):
                detail = f"unexpected {type(exc).__name__}"
                raise HardeningFailedError(attempt.attempt_id, checks, detail) from exc
            raise HardeningFailedError(
                attempt.attempt_id, checks, f"{type(exc).__name__}: {_short(str(exc))}"
            ) from exc
        return PreparedWorker(
            attempt=attempt, preflight=checks, agent_binary=AGENT_BINARIES[attempt.harness]
        )

    # --- steps ---------------------------------------------------------------------------

    @staticmethod
    def _fail(attempt: WorkerAttempt, detail: str) -> NoReturn:
        raise HardeningFailedError(attempt.attempt_id, (), detail)

    async def _exec(
        self, client: SandboxClient, attempt: WorkerAttempt, argv: tuple[str, ...], step: str
    ) -> str:
        res = await client.exec(attempt.sandbox_id, argv, timeout_seconds=EXEC_TIMEOUT_SECONDS)
        if res.exit_code != 0:
            self._fail(attempt, f"{step} failed (exit {res.exit_code}): {_short(res.stderr)}")
        return res.stdout

    async def _warehouse(self, client: SandboxClient, attempt: WorkerAttempt) -> str:
        if self.settings.warehouse_id:
            return self.settings.warehouse_id
        cached = self._warehouses.get(attempt.workspace_host)
        if cached:
            return cached
        argv = (
            "/usr/bin/python3",
            "-I",
            "-c",
            DISCOVER_WAREHOUSE_PY,
            attempt.workspace_host,
            fixed_files.SANDBOX_DATABRICKS_CLI,
        )
        out = (await self._exec(client, attempt, argv, "warehouse discovery")).strip()
        if not out:
            self._fail(attempt, "no serverless PRO warehouse is available for the injection judge")
        warehouse_id = validate_warehouse_id(out)
        self._warehouses[attempt.workspace_host] = warehouse_id
        return warehouse_id

    async def _install_and_start(
        self, client: SandboxClient, attempt: WorkerAttempt, script_text: str
    ) -> None:
        data = script_text.encode("utf-8")
        staged = staging_path(attempt.attempt_id)
        await client.upload(attempt.sandbox_id, staged, data, mode=0o600)
        digest = hashlib.sha256(data).hexdigest()
        install = ("sudo", "-n", "/bin/sh", "-c", INSTALL_SH, "pf-install", digest, staged,
                   BOOTSTRAP_SCRIPT_PATH)
        await self._exec(client, attempt, install, "bootstrap install")
        start = ("/bin/sh", "-c", START_SH, "pf-start", BOOTSTRAP_SCRIPT_PATH)
        await self._exec(client, attempt, start, "bootstrap start")

    async def _await_sentinel(self, client: SandboxClient, attempt: WorkerAttempt) -> None:
        argv = ("/bin/sh", "-c", POLL_SH, "pf-poll", BOOTSTRAP_SENTINEL_PATH, BOOTSTRAP_FAILED_PATH)
        deadline = self._clock() + self._timeout
        while True:
            out = await self._exec(client, attempt, argv, "sentinel poll")
            status, _, rest = out.partition("\n")
            status = status.strip()
            if status == "DONE":
                if rest.strip() != attempt.attempt_id:
                    self._fail(attempt, "bootstrap sentinel does not match this attempt")
                return
            if status == "FAILED":
                self._fail(attempt, f"bootstrap failed: {_short(rest)}")
            if status != "PENDING":
                self._fail(attempt, "unexpected sentinel poll output")
            if self._clock() >= deadline:
                self._fail(attempt, f"bootstrap sentinel not seen within {self._timeout:.0f} s")
            await self._sleep(self._poll)

    async def _verify_installed(
        self, client: SandboxClient, attempt: WorkerAttempt, plan: BootstrapPlan
    ) -> None:
        expected: dict[str, str] = {d: "0:0:755:d -" for d in MANAGED_DIRS}
        items = [(f.path, f.mode, f.content) for f in plan.files]
        items.append((BOOTSTRAP_SENTINEL_PATH, 0o644, attempt.attempt_id.encode()))
        for path, mode, content in items:
            expected[path] = f"0:0:{mode:o}:f {hashlib.sha256(content).hexdigest()}"
        argv = ("/bin/sh", "-c", VERIFY_SH, "pf-verify", *expected)
        out = await self._exec(client, attempt, argv, "install verification")
        seen: dict[str, str] = {}
        for line in out.splitlines():
            state, _, rest = line.partition(" ")
            digest, _, path = rest.partition(" ")
            seen[path] = f"{state} {digest}"
        wrong = sorted(p for p, want in expected.items() if seen.get(p) != want)
        if wrong:
            self._fail(attempt, f"installed files do not match: {', '.join(wrong)[:300]}")

    async def _check_workdir(self, client: SandboxClient, attempt: WorkerAttempt) -> None:
        argv = ("/bin/sh", "-c", WORKDIR_SH, "pf-workdir", *WORKER_WORK_DIRS[-1:])
        out = (await self._exec(client, attempt, argv, "work dir check")).strip()
        if out != "PF_OK":
            self._fail(attempt, f"worker work dir is not writable by the agent: {_short(out)}")

    async def _install_skills(self, client: SandboxClient, attempt: WorkerAttempt) -> None:
        extra: tuple[AddedSkill, ...] = ()
        if self.added_skills is not None:
            try:
                extra = tuple(await self.added_skills())
            except Exception as exc:  # the run still gets every vendored skill
                logger.warning("Added skills not loaded for the worker (%s)", type(exc).__name__)
        builtin = True
        if self.builtin_skills_on is not None:
            try:
                builtin = await self.builtin_skills_on(attempt.run_id)
            except Exception as exc:  # never the skills the owner turned off, nor silently none
                self._fail(attempt, "couldn't read whether the built-in skills are on "
                                    f"({type(exc).__name__})")
        archive = build_worker_skills_archive(attempt.track, extra, builtin=builtin)
        staged = skills_staging_path(attempt.attempt_id)
        await client.upload(attempt.sandbox_id, staged, archive.data, mode=0o600)
        argv = ("/bin/sh", "-c", SKILLS_SH, "pf-skills", archive.sha256, staged, *archive.skills)
        out = await self._exec(client, attempt, argv, "skills install")
        try:
            check_skills_listing(out, archive)
        except ValueError as exc:
            self._fail(attempt, str(exc))

    async def _write_launch_file(self, client: SandboxClient, attempt: WorkerAttempt) -> None:
        launch = fixed_files.render_launch_files(attempt, self.settings)
        content = (
            launch.claude_settings if attempt.harness is AgentHarness.CLAUDE
            else launch.codex_config
        )
        rel = USER_LAUNCH_PATHS[attempt.harness]
        assert not posixpath.isabs(rel)
        argv = ("/bin/sh", "-c", WRITE_USER_SH, "pf-user", rel,
                base64.b64encode(content).decode("ascii"))
        await self._exec(client, attempt, argv, "launch config write")
