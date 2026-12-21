"""The one root bootstrap script, ``/opt/partyfact/bootstrap.sh`` (spec §9.0 steps 1-7).

The script is generated per attempt, but its only variable parts are the attempt ID (validated
``[A-Za-z0-9_-]``) and base64 payloads that are decoded into files and never executed. It:

1. creates PartyFact's directories ``0755 root:root``;
2. writes each fixed file through a temp file in the same directory, ``chown root:root``,
   ``chmod`` 0644 (scripts 0755), then an atomic ``mv``;
3. creates the worker's ``/workspace/codaf`` owned by ``sandbox-agent`` (the image has none);
   then installs the pinned test toolchain (``files.WORKER_TOOLCHAIN``, #250) into the system
   Python with the image's uv, only if that uv is a root-owned regular file nobody else can
   write. Best effort: a failure is logged and the bootstrap goes on;
4. removes ``sandbox-agent`` from every privileged group it is in (root, docker, sudo, admin,
   wheel, disk, lxd, shadow) and deletes ``/etc/sudoers.d/sandbox-agent``;
5. writes the sentinel ``/opt/partyfact/bootstrap.done`` (the attempt ID) last.

Any failing command trips the ``ERR`` trap, which writes ``bootstrap.failed`` and stops before
the sentinel. ``prefix`` and ``path_env`` exist so tests can execute the real script under a
temp directory with stubbed ``chown``/``gpasswd``/``id``; production uses the defaults (sudo
also resets the environment, so nothing from the caller reaches the script).
"""

from __future__ import annotations

import base64
import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass

from codaf.execution.worker_bootstrap.files import WORKER_TOOLCHAIN_PATH, InstalledFile
from codaf.interfaces.worker import (
    BOOTSTRAP_SENTINEL_PATH,
    HOOKS_DIR,
    PARTYFACT_BIN_DIR,
    PARTYFACT_ROOT,
    WORKER_USER,
)

BOOTSTRAP_LOG_PATH = f"{PARTYFACT_ROOT}/bootstrap.log"
BOOTSTRAP_FAILED_PATH = f"{PARTYFACT_ROOT}/bootstrap.failed"
SUDOERS_PATH = f"/etc/sudoers.d/{WORKER_USER}"
DEFAULT_PATH_ENV = "/usr/sbin:/usr/bin:/sbin:/bin"
PRIVILEGED_GROUPS = ("root", "docker", "sudo", "admin", "wheel", "disk", "lxd", "shadow")
# The image's uv and Python (#250); the toolchain step runs uv only if root owns it.
IMAGE_UV_PATH = "/usr/local/bin/uv"
IMAGE_PYTHON_PATH = "/usr/bin/python3"
TOOLCHAIN_TIMEOUT_SECONDS = 30  # live: 0.37 s; where pypi.org is blocked, the most it costs
# The run's working directory. The image has no /workspace and sandbox-agent cannot create it
# under the root-owned / (verified live, #140), so root creates it, owned by sandbox-agent.
WORKER_WORK_DIRS = ("/workspace", "/workspace/codaf")

MANAGED_DIRS = (
    PARTYFACT_ROOT,
    HOOKS_DIR,
    PARTYFACT_BIN_DIR,
    "/etc/claude-code",
    "/etc/claude-code/managed-settings.d",
    "/etc/codex",
    "/etc/codex/rules",
)
_ALLOWED_MODES = frozenset({0o644, 0o755})
_SAFE_PATH = re.compile(r"^/[A-Za-z0-9._/-]+$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")


@dataclass(frozen=True, slots=True)
class BootstrapPlan:
    """What the script installs. Every path must sit directly in one of ``MANAGED_DIRS``."""

    attempt_id: str
    files: tuple[InstalledFile, ...]

    def __post_init__(self) -> None:
        if not _ID_RE.match(self.attempt_id):
            raise ValueError(f"unsafe attempt_id: {self.attempt_id!r}")
        object.__setattr__(self, "files", tuple(self.files))
        seen: set[str] = set()
        for item in self.files:
            if not _SAFE_PATH.match(item.path) or posixpath.normpath(item.path) != item.path:
                raise ValueError(f"unsafe install path: {item.path!r}")
            if posixpath.dirname(item.path) not in MANAGED_DIRS:
                raise ValueError(f"install path outside PartyFact's directories: {item.path!r}")
            if item.path in seen or item.path in {BOOTSTRAP_SENTINEL_PATH, BOOTSTRAP_FAILED_PATH}:
                raise ValueError(f"duplicate or reserved install path: {item.path!r}")
            if item.mode not in _ALLOWED_MODES:
                raise ValueError(f"mode must be 0644 or 0755: {item.path} {oct(item.mode)}")
            seen.add(item.path)


def _q(value: str) -> str:
    """Single-quote a value already restricted to characters with no shell meaning."""
    if "'" in value or "\n" in value:
        raise ValueError("value cannot be single-quoted safely")
    return f"'{value}'"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _lines(plan: BootstrapPlan, prefix: str, path_env: str) -> Iterable[str]:
    def p(path: str) -> str:
        return _q(prefix + path)

    yield "#!/bin/bash"
    yield f"# PartyFact worker bootstrap, attempt {plan.attempt_id}. Generated; runs once as root."
    yield "# Installs ONLY PartyFact's fixed files, then removes every path back to root."
    yield "set -Eeuo pipefail"
    yield "umask 022"
    yield f"export PATH={_q(path_env)}"
    yield 'if [ "$(id -u)" != 0 ]; then echo "bootstrap must run as root" >&2; exit 1; fi'
    yield f"PF_FAILED={p(BOOTSTRAP_FAILED_PATH)}"
    yield "pf_dir() {"
    yield '  install -d -m 0755 "$1"'
    yield '  chown root:root "$1"'
    yield '  chmod 0755 "$1"'
    yield "}"
    yield "pf_file() {"
    yield "  local tmp"
    yield '  tmp="$(mktemp "$(dirname "$1")/.pf-XXXXXX")"'
    yield "  printf '%s' \"$3\" | base64 -d > \"$tmp\""
    yield '  chown root:root "$tmp"'
    yield '  chmod "$2" "$tmp"'
    yield '  mv -f "$tmp" "$1"'
    yield "}"
    yield f"pf_dir {p(PARTYFACT_ROOT)}"
    yield f"exec > {p(BOOTSTRAP_LOG_PATH)} 2>&1"
    yield "trap 'echo \"bootstrap failed at line $LINENO\" > \"$PF_FAILED\"' ERR"
    yield f"rm -f {p(BOOTSTRAP_SENTINEL_PATH)} \"$PF_FAILED\""
    for directory in MANAGED_DIRS:
        yield f"pf_dir {p(directory)}"
    for item in plan.files:
        yield f"pf_file {p(item.path)} {item.mode:04o} {_q(_b64(item.content))}"
    for directory in WORKER_WORK_DIRS:
        # Only create: never re-own a directory that already exists (it may hold root files).
        yield (
            f"[ -e {p(directory)} ] || "
            f"install -d -o {WORKER_USER} -g {WORKER_USER} -m 0755 {p(directory)}"
        )
    yield "# The test toolchain (#250): best effort, never fails the bootstrap."
    # The `if` below keeps this function's failures non-fatal, but a failing command
    # substitution used as a `case` word still trips the ERR trap (set -E, bash 5.2) and marks
    # the whole bootstrap failed, so the stat result is captured with `|| true` first.
    yield "pf_toolchain() {"
    yield "  local uv_mode"
    yield f"  uv_mode=\"$(stat -c '%u:%F:%A' {p(IMAGE_UV_PATH)} 2>/dev/null || true)\""
    yield '  case "$uv_mode" in'
    yield '    "0:regular file:-"????[!w]??[!w]?) ;;'
    yield "    *) echo 'toolchain: the image uv is missing or not root-only'; return 1 ;;"
    yield "  esac"
    yield "  cd /"
    yield (
        f"  timeout {TOOLCHAIN_TIMEOUT_SECONDS} {p(IMAGE_UV_PATH)} pip install "
        "--no-config --no-cache --system --break-system-packages "
        f"--python {p(IMAGE_PYTHON_PATH)} --only-binary :all: --no-deps --require-hashes "
        f"-r {p(WORKER_TOOLCHAIN_PATH)}"
    )
    yield "}"
    yield "if pf_toolchain; then echo 'toolchain: installed'; else echo 'toolchain: skipped'; fi"
    yield "# Remove privilege (spec §9.0 step 6); the preflight proves it took effect."
    yield f"for g in {' '.join(PRIVILEGED_GROUPS)}; do"
    yield f"  if id -nG {WORKER_USER} | tr ' ' '\\n' | grep -qx \"$g\"; then"
    yield f'    gpasswd -d {WORKER_USER} "$g"'
    yield "  fi"
    yield "done"
    yield f"rm -f {p(SUDOERS_PATH)}"
    yield f"pf_file {p(BOOTSTRAP_SENTINEL_PATH)} 0644 {_q(_b64(plan.attempt_id.encode()))}"


def render_bootstrap_script(
    plan: BootstrapPlan, *, prefix: str = "", path_env: str = DEFAULT_PATH_ENV
) -> str:
    return "\n".join(_lines(plan, prefix, path_env)) + "\n"
