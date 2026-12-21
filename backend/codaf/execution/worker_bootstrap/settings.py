"""Install-level settings for worker hardening (spec §9.1, §9.2, §7.3).

These come from the app's environment, never from a run plan. ``codaf.config`` belongs to
build-plan issue 3, so the settings live here and are read with ``from_env``:

* ``CODAF_JUDGE_WAREHOUSE_ID``: the serverless PRO warehouse for ``ai_decide``. When unset,
  ``prepare_worker`` discovers the first serverless PRO warehouse the user can use (§9.2).
* ``CODAF_WORKER_JUDGE_MODEL``: the pf-guard judge model (default ``system.ai.claude-haiku-5-5``).
  pf-guard sends it ``thinking: disabled`` (#250); a model that rejects that field fails every
  judged call closed, so check a replacement on ``/ai-gateway/anthropic/v1/messages`` first.
* ``CODAF_WORKER_CLAUDE_MODEL`` / ``CODAF_WORKER_CODEX_MODEL``: pinned worker models (§7.3).
* ``CODAF_APP_SOURCE_PATH``: comma-separated workspace paths holding PartyFact's app source.
  The DAB wires it to ``${workspace.file_path}`` on every target (#145); a path given as
  ``/Users/...``, ``/Shared/...`` or ``/Repos/...`` is read as ``/Workspace/...``.
  ``/Workspace/Users/<owner>/.bundle`` (where ``databricks bundle deploy`` puts it) is always
  protected as well.
* ``PGHOST`` (set by the Apps runtime for the Lakebase resource) and ``CODAF_LAKEBASE_HOSTS``:
  PartyFact's Lakebase host(s), which workers must never connect to.

Every value is validated against a strict pattern because it ends up in root-owned JSON and
TOML files inside the Sandbox.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_JUDGE_MODEL = "system.ai.claude-haiku-5-5"
DEFAULT_CLAUDE_MODEL = "system.ai.claude-opus-5-5"
DEFAULT_CODEX_MODEL = "system.ai.gpt-5-6-sol"

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_WAREHOUSE_RE = re.compile(r"^[A-Za-z0-9]{1,64}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}\.)+[A-Za-z0-9-]{1,63}$")
_PATH_RE = re.compile(r"^/(?:Workspace|Volumes)/[A-Za-z0-9@._+ /-]{1,1000}$")
_OWNER_RE = re.compile(r"^[A-Za-z0-9@._+-]{1,255}$")


def validate_model(value: str) -> str:
    if not _MODEL_RE.match(value):
        raise ValueError(f"invalid model name: {value!r}")
    return value


def validate_warehouse_id(value: str) -> str:
    if not _WAREHOUSE_RE.match(value):
        raise ValueError("invalid warehouse id")
    return value


def validate_host(value: str) -> str:
    if not _HOST_RE.match(value):
        raise ValueError(f"invalid host name: {value!r}")
    return value.lower()


# Workspace-file roots that a DAB may render without the /Workspace prefix (#145: older CLIs
# give ``${workspace.file_path}`` as /Users/<u>/.bundle/...).
_WORKSPACE_RELATIVE_ROOTS = ("/Users/", "/Shared/", "/Repos/")


def validate_protected_path(value: str) -> str:
    path = value.rstrip("/")
    if path.startswith(_WORKSPACE_RELATIVE_ROOTS):
        path = f"/Workspace{path}"
    if not _PATH_RE.match(path) or "/../" in f"{path}/" or "/./" in f"{path}/":
        raise ValueError(
            f"protected path must be a normalized /Workspace or /Volumes path: {value!r}"
        )
    return path


def _split(raw: str | None) -> list[str]:
    return [p.strip() for p in (raw or "").split(",") if p.strip()]


@dataclass(frozen=True, slots=True)
class WorkerGuardSettings:
    judge_model: str = DEFAULT_JUDGE_MODEL
    claude_model: str = DEFAULT_CLAUDE_MODEL
    codex_model: str = DEFAULT_CODEX_MODEL
    warehouse_id: str | None = None
    protected_paths: tuple[str, ...] = ()
    lakebase_hosts: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("judge_model", "claude_model", "codex_model"):
            validate_model(getattr(self, name))
        if self.warehouse_id is not None:
            validate_warehouse_id(self.warehouse_id)
        object.__setattr__(
            self,
            "protected_paths",
            tuple(dict.fromkeys(validate_protected_path(p) for p in self.protected_paths)),
        )
        hosts = tuple(dict.fromkeys(validate_host(h) for h in self.lakebase_hosts))
        object.__setattr__(self, "lakebase_hosts", hosts)

    @classmethod
    def from_env(
        cls, env: Mapping[str, str], *, owner_workspace_user: str = ""
    ) -> WorkerGuardSettings:
        protected = _split(env.get("CODAF_APP_SOURCE_PATH"))
        if owner_workspace_user and _OWNER_RE.match(owner_workspace_user):
            protected.append(f"/Workspace/Users/{owner_workspace_user}/.bundle")
        hosts = _split(env.get("PGHOST")) + _split(env.get("CODAF_LAKEBASE_HOSTS"))
        return cls(
            judge_model=env.get("CODAF_WORKER_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL,
            claude_model=env.get("CODAF_WORKER_CLAUDE_MODEL") or DEFAULT_CLAUDE_MODEL,
            codex_model=env.get("CODAF_WORKER_CODEX_MODEL") or DEFAULT_CODEX_MODEL,
            warehouse_id=env.get("CODAF_JUDGE_WAREHOUSE_ID") or None,
            protected_paths=tuple(protected),
            lakebase_hosts=tuple(hosts),
        )
