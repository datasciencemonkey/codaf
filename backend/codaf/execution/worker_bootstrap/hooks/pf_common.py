"""Shared helpers for the PartyFact worker hooks (spec §9.1-§9.3). Standard library only.

Installed root-owned at ``/opt/partyfact/hooks/pf_common.py`` next to ``pf-guard`` and
``pf-judge``. Both hooks run as ``sandbox-agent`` under ``/usr/bin/python3 -I`` (isolated mode:
no ``PYTHON*`` env, no user site, no script dir on ``sys.path``), and import this module from
their own root-owned directory.

Nothing here prints or logs a token. The token comes from the Sandbox's DEFAULT profile through
the absolute ``databricks_cli`` path written into the root-owned ``guard.json`` (never ``PATH``:
the agent can put a fake ``databricks`` earlier on ``PATH``).
"""

from __future__ import annotations

import json
import os
import pwd
import re
import signal
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any

GUARD_CONFIG_PATH = "/opt/partyfact/guard.json"
APPROVED_COMMANDS_PATH = "/opt/partyfact/approved.json"
HOOK_EVENTS_FILE = "hook_events.jsonl"
APPROVAL_REQUESTS_FILE = "approval_requests.jsonl"
MAX_STDIN_BYTES = 8 * 1024 * 1024
TOKEN_TIMEOUT_SECONDS = 15.0


class HookError(RuntimeError):
    """A judge or token call failed. Messages never contain the token."""


class TokenUnavailableError(HookError):
    """The DEFAULT profile token could not be read (the agent can cause this)."""


class HookDeadlineError(BaseException):
    """The hook's own deadline passed. A BaseException so no ``except Exception`` swallows it."""


def _on_deadline(signum: int, frame: Any) -> None:
    raise HookDeadlineError("hook deadline")


def arm_deadline(seconds: int) -> None:
    """Raise ``HookDeadlineError`` after ``seconds``: a hook that is killed by its timeout is a
    non-blocking error (the call goes through), so every hook decides before that."""
    signal.signal(signal.SIGALRM, _on_deadline)
    signal.alarm(seconds)


def disarm_deadline() -> None:
    signal.alarm(0)


def read_payload(stream: Any) -> dict[str, Any]:
    """Parse the hook's stdin JSON; anything that is not a JSON object raises ValueError."""
    raw = stream.read(MAX_STDIN_BYTES + 1)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    if len(raw) > MAX_STDIN_BYTES:
        raise ValueError("hook payload too large")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("hook payload is not a JSON object")
    return payload


def load_json(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_config(path: str = GUARD_CONFIG_PATH) -> dict[str, Any]:
    cfg = load_json(path)
    if not isinstance(cfg, dict):
        raise ValueError("guard config is not a JSON object")
    return cfg


def load_approved(path: str = APPROVED_COMMANDS_PATH, attempt_id: str = "") -> frozenset[str]:
    """Approved ``sha256`` hashes for THIS attempt only; any problem means none (§9.5)."""
    try:
        data = load_json(path)
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(data, dict) or data.get("attempt_id") != attempt_id:
        return frozenset()
    hashes = data.get("sha256")
    if not isinstance(hashes, list):
        return frozenset()
    return frozenset(h for h in hashes if isinstance(h, str) and len(h) == 64)


def _clean_env() -> dict[str, str]:
    home = pwd.getpwuid(os.getuid()).pw_dir
    return {"HOME": home, "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}


def resolve_cli(cfg: dict[str, Any]) -> str:
    """The first ``databricks_cli`` candidate that resolves to a root-owned, unwritable file.

    A candidate the agent could replace (writable, or not owned by root) is skipped, so a
    planted binary can never receive the hook's token request. Tests may configure a single
    non-root path through ``databricks_cli_trust_any_owner``.
    """
    raw = cfg.get("databricks_cli")
    candidates = [raw] if isinstance(raw, str) else list(raw or [])
    trust_any = bool(cfg.get("databricks_cli_trust_any_owner"))
    for cand in candidates:
        if not isinstance(cand, str) or not cand.startswith("/"):
            continue
        real = os.path.realpath(cand)
        try:
            st = os.stat(real)
        except OSError:
            continue
        if trust_any or (st.st_uid == 0 and not st.st_mode & 0o022):
            return real
    raise HookError("no trusted databricks CLI found")


def get_token(cfg: dict[str, Any], timeout: float = TOKEN_TIMEOUT_SECONDS) -> str:
    """The DEFAULT profile's token via ``databricks auth describe`` (AGENTS.md §6 helper)."""
    cli = resolve_cli(cfg)
    argv = [cli, "auth", "describe", "--profile", "DEFAULT", "--sensitive", "--output", "json"]
    try:
        proc = subprocess.run(  # noqa: S603
            argv, capture_output=True, timeout=timeout, env=_clean_env(), check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TokenUnavailableError(f"token helper failed: {type(exc).__name__}") from None
    if proc.returncode != 0:
        raise TokenUnavailableError(f"token helper exited {proc.returncode}")
    try:
        token = json.loads(proc.stdout)["details"]["configuration"]["token"]["value"]
    except (ValueError, KeyError, TypeError):
        raise TokenUnavailableError("token helper output had no token") from None
    if not isinstance(token, str) or not token:
        raise TokenUnavailableError("token helper output had no token")
    return token


def post_json(
    url: str, body: dict[str, Any], token: str, *, timeout: float, headers: dict[str, str]
) -> dict[str, Any]:
    """POST JSON and return the decoded object; HTTP and decode errors raise HookError."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")  # noqa: S310
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {token}")
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            raw = resp.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        raise HookError(f"HTTP {exc.code} from {url.split('?')[0]}") from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise HookError(f"request to {url.split('?')[0]} failed: {type(exc).__name__}") from None
    try:
        out = json.loads(raw)
    except ValueError:
        raise HookError("response was not JSON") from None
    if not isinstance(out, dict):
        raise HookError("response was not a JSON object")
    return out


_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")


def log_folder(cfg: dict[str, Any], cwd: str | None = None) -> str | None:
    """The run folder this hook logs into.

    A reused Sandbox (#290, ``shared_sandbox`` in its root config) hosts many runs, but its root
    config was written once, by its own bootstrap. So the run comes from the wrapper's
    ``PF_RUN_ID`` (#315: Omnigent passes it on to the session, as pf-guard reads it), then its
    ``CODAF_RUN_FOLDER``, or, where the hook gets neither (a host started before #315, live in
    #290), from the work dir the hook runs in (``<home>/.partyfact/<run_id>/…``, the payload's
    ``cwd``). Only a sibling of the configured folder is ever taken: these logs are convenience
    (the agent can write its run folder anyway), and never land anywhere else.
    """
    folder = cfg.get("run_folder")
    if not isinstance(folder, str) or not folder.startswith("/"):
        return None
    if cfg.get("shared_sandbox") is not True:
        return folder
    parent = os.path.dirname(folder)
    run_id = os.environ.get("PF_RUN_ID", "")
    if _RUN_ID.fullmatch(run_id):
        return os.path.join(parent, run_id)
    env = os.environ.get("CODAF_RUN_FOLDER", "")
    if env and os.path.dirname(env) == parent and _RUN_ID.match(os.path.basename(env)):
        return env
    home = cfg.get("user_home")
    if isinstance(cwd, str) and isinstance(home, str) and home.startswith("/"):
        work_root = os.path.normpath(home) + "/.partyfact/"
        here = os.path.normpath(cwd)
        if here.startswith(work_root):
            run_id = here[len(work_root):].split("/", 1)[0]
            if _RUN_ID.match(run_id):
                return os.path.join(parent, run_id)
    return folder


def append_jsonl(
    cfg: dict[str, Any], filename: str, record: dict[str, Any], cwd: str | None = None
) -> None:
    """Best-effort append to ``<run_folder>/<filename>``. Convenience only, not an audit record."""
    folder = log_folder(cfg, cwd)
    if folder is None:
        return
    line = json.dumps({"ts": time.time(), "attempt_id": cfg.get("attempt_id"), **record})
    try:
        os.makedirs(folder, exist_ok=True)
        fd = os.open(
            os.path.join(folder, filename),
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
        )
        try:
            os.write(fd, (line + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except OSError:
        pass
