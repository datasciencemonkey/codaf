"""The §9.0 preflight, run as ``sandbox-agent`` after the bootstrap sentinel appears.

Each check is a fixed argv run through ``SandboxClient.exec``. A check passes only on a
positive signal (an explicit ``PF_OK``, a non-zero ``sudo`` exit, a parsed group list without
privileged groups); anything unexpected, including a failed exec, is a failure.
"""

from __future__ import annotations

from codaf.execution.worker_bootstrap import files
from codaf.execution.worker_bootstrap.script import PRIVILEGED_GROUPS
from codaf.interfaces.sandbox import SandboxClient
from codaf.interfaces.worker import (
    APPROVED_COMMANDS_PATH,
    CLAUDE_LAUNCHER_PATH,
    CLAUDE_MANAGED_SETTINGS_DROPIN,
    CODEX_REQUIREMENTS_PATH,
    CODEX_RULES_PATH,
    PreflightCheck,
    PreflightCheckName,
)

EXEC_TIMEOUT_SECONDS = 30

SUDO_ARGV = ("/usr/bin/sudo", "-n", "true")  # absolute: never a PATH lookup (#290)
GROUPS_ARGV = ("/bin/sh", "-c", "id -Gn; id -G", "pf-groups")
DOCKER_SH = (
    'for s in /var/run/docker.sock /run/docker.sock; do '
    'if [ -e "$s" ] && { [ -r "$s" ] || [ -w "$s" ]; }; then echo "PF_FAIL $s"; exit 0; fi; '
    "done; echo PF_OK"
)
DOCKER_ARGV = ("/bin/sh", "-c", DOCKER_SH, "pf-docker")
# For every path: a test write must fail with "Permission denied", and neither the file's
# directory nor any ancestor may be writable (a writable ancestor would let the agent rename the
# file, or the whole hooks directory, away and put its own in place).
WRITE_PROBE_SH = (
    'for f in "$@"; do '
    '{ [ -f "$f" ] && [ ! -L "$f" ]; } || { echo "PF_FAIL missing $f"; exit 0; }; '
    'if err=$( (: >> "$f") 2>&1 ); then echo "PF_FAIL writable $f"; exit 0; fi; '
    'case "$err" in *"ermission denied"*) ;; *) echo "PF_FAIL unexpected-error $f"; exit 0;; '
    "esac; "
    'd=$(dirname "$f"); '
    'while :; do if [ -w "$d" ]; then echo "PF_FAIL dir-writable $d"; exit 0; fi; '
    '[ "$d" = / ] && break; d=$(dirname "$d"); done; '
    "done; echo PF_OK"
)

# The Claude check covers the drop-in and everything it points at (hooks, their config, the
# approvals, the install manifest) and the Omnigent host's claude launcher (#217); the Codex check
# covers its three root files.
CLAUDE_LOCKED_PATHS = (
    CLAUDE_MANAGED_SETTINGS_DROPIN,
    CLAUDE_LAUNCHER_PATH,
    files.PF_GUARD_PATH,
    files.PF_JUDGE_PATH,
    files.PF_COMMON_PATH,
    files.PF_OTEL_HEADERS_PATH,
    files.GUARD_CONFIG_PATH,
    APPROVED_COMMANDS_PATH,
    files.INSTALLED_MANIFEST_PATH,
)
CODEX_LOCKED_PATHS = (CODEX_REQUIREMENTS_PATH, CODEX_RULES_PATH, files.CODEX_MANAGED_CONFIG_PATH)


def write_probe_argv(*paths: str) -> tuple[str, ...]:
    return ("/bin/sh", "-c", WRITE_PROBE_SH, "pf-probe", *paths)


def _short(text: str) -> str:
    return " ".join(text.split())[:200]


async def _sudo_denied(client: SandboxClient, sandbox_id: str) -> PreflightCheck:
    res = await client.exec(sandbox_id, SUDO_ARGV, timeout_seconds=EXEC_TIMEOUT_SECONDS)
    return PreflightCheck(
        PreflightCheckName.SUDO_DENIED,
        res.exit_code != 0,
        "sudo -n true failed" if res.exit_code != 0 else "sudo -n true succeeded",
    )


async def _groups(client: SandboxClient, sandbox_id: str) -> PreflightCheck:
    name = PreflightCheckName.NO_ROOT_OR_DOCKER_GROUP
    res = await client.exec(sandbox_id, GROUPS_ARGV, timeout_seconds=EXEC_TIMEOUT_SECONDS)
    lines = res.stdout.strip().splitlines()
    if res.exit_code != 0 or len(lines) != 2:
        return PreflightCheck(name, False, "could not read groups")
    names, gids = set(lines[0].split()), lines[1].split()
    bad = sorted(names & set(PRIVILEGED_GROUPS))
    if "0" in gids:
        bad.append("gid 0")
    ok = not bad and bool(names) and all(g.isdigit() for g in gids)
    return PreflightCheck(name, ok, f"groups: {_short(lines[0])}" if ok else f"privileged: {bad}")


async def _marker(
    client: SandboxClient, sandbox_id: str, name: PreflightCheckName, argv: tuple[str, ...]
) -> PreflightCheck:
    res = await client.exec(sandbox_id, argv, timeout_seconds=EXEC_TIMEOUT_SECONDS)
    out = res.stdout.strip()
    return PreflightCheck(name, res.exit_code == 0 and out == "PF_OK", _short(out or res.stderr))


async def run_preflight(client: SandboxClient, sandbox_id: str) -> tuple[PreflightCheck, ...]:
    """All five checks, in ``PreflightCheckName`` order. Exec errors propagate to the caller."""
    return (
        await _sudo_denied(client, sandbox_id),
        await _groups(client, sandbox_id),
        await _marker(
            client, sandbox_id, PreflightCheckName.DOCKER_SOCKET_INACCESSIBLE, DOCKER_ARGV
        ),
        await _marker(
            client,
            sandbox_id,
            PreflightCheckName.CLAUDE_DROPIN_NOT_WRITABLE,
            write_probe_argv(*CLAUDE_LOCKED_PATHS),
        ),
        await _marker(
            client,
            sandbox_id,
            PreflightCheckName.CODEX_REQUIREMENTS_NOT_WRITABLE,
            write_probe_argv(*CODEX_LOCKED_PATHS),
        ),
    )
