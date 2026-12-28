#!/usr/bin/env python3
"""Audit the CoDAF repo for Marketplace compliance: the DAB-synced working tree (#39), or with
``--git-ref <ref>`` the tree a listing ships at a release ref (#195)."""

from __future__ import annotations

import fnmatch
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

import yaml

FORBIDDEN_CORE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Every spelling (night_owl, NightOwl, night-owl, "Night Owl"). Night Owl was removed (#160);
    # this ban keeps it out of core, the shipped SPA and the staged tree.
    ("night_owl", re.compile(r"night[\s_-]?owl", re.IGNORECASE)),
    ("pat_rotator", re.compile(r"\bpat_rotator\b|\brotate_pat\b", re.IGNORECASE)),
    ("token_create_api", re.compile(r"/api/2\.0/token/create", re.IGNORECASE)),
    ("forbidden_all_apis_scope", re.compile(r"\ball-apis\b", re.IGNORECASE)),
    ("forbidden_databricks_cli_client", re.compile(r"\bdatabricks-cli\b", re.IGNORECASE)),
)

# #136 / PartyFact §6, §19: secure-code sign-in (`databricks-cli` public client, `all-apis
# offline_access`) lives in ONE identity module; only there may those two strings appear.
SECURE_CODE_MODULE = "backend/codaf/auth/secure_code.py"
SECURE_CODE_ALLOWED_LABELS = frozenset(
    {"forbidden_all_apis_scope", "forbidden_databricks_cli_client"}
)

FORBIDDEN_STAGED_HOST_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("internal_proxy_host", re.compile(r"(?:pypi|npm)-proxy\.cloud\.databricks\.com", re.I)),
    ("internal_fevm_host", re.compile(r"fevm-serverless-[a-z0-9]+\.cloud\.databricks\.com", re.I)),
)

REQUIRED_MARKETPLACE_EXCLUDES: tuple[str, ...] = (
    "extras/**",
    "docs/**",
    "project-knowhow/**",
    "tests/**",
)

FORBIDDEN_LOCKFILE_HOST = "cloud.databricks.com"
STAGED_TEXT_SUFFIXES = frozenset(
    {".py", ".yml", ".yaml", ".json", ".toml", ".md", ".lock", ".js", ".ts", ".tsx", ".css",
     ".html", ".txt", ".cfg", ".ini", ".sh"}
)


# enable_terminal is covered by OFF_ON_EVERY_TARGET below; enable_run_terminal (#348) and
# developer_mode (#373) are also checked as LABS_ONLY_FLAGS entries (default false, wired once).
MARKETPLACE_OPT_IN_VARIABLES = ("auto_install_ug", "enable_run_terminal", "developer_mode")
MARKETPLACE_PINNED_VARIABLES = {"build_variant": "marketplace"}
# #257: the packages the Agent Bricks main agent imports at boot. They must be unconditional
# [project].dependencies (no environment marker), not a dependency group or an extra.
MAIN_AGENT_PACKAGES = ("databricks-agentbricks", "openai-agents")
_REQUIREMENT_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
# #136 / PartyFact §11, §19: these stay "false" on EVERY target (default and overrides),
# each wired to the app env var it controls so the app never falls back to code defaults.
OFF_ON_EVERY_TARGET = {
    "enable_terminal": "CODAF_ENABLE_TERMINAL",
    # #348: the app-container terminal, parked behind its own flag (the app refuses it on)
    "enable_local_terminal": "CODAF_ENABLE_LOCAL_TERMINAL",
}
# #348: on for labs (the dev target), "false" by default and on the marketplace target
# (MARKETPLACE_OPT_IN_VARIABLES), each wired to its env var exactly once; the app refuses it on a
# marketplace build variant.
LABS_ONLY_FLAGS = {
    "enable_run_terminal": "CODAF_ENABLE_RUN_TERMINAL",
    "developer_mode": "CODAF_DEVELOPER_MODE",
}
LABS_TARGET = "dev"
# #373: a listing boots from app.yaml, so the edition is written there, exactly once and "false"
OFF_IN_APP_YAML = "CODAF_DEVELOPER_MODE"
# #448: exactly this. Without it a version that never started replaces a working one, and
# /api/health/ready would fail an install that is up but not ready. 300 s is the maximum.
APP_YAML_HEALTH_CHECK = {"path": "/api/health", "timeout_seconds": 300}
MANIFEST_NAMES = frozenset({"manifest.yaml", "manifest.yml"})  # at the root, any case
# #348: a Marketplace listing boots from app.yaml, so these never appear there, not even "false"
ABSENT_FROM_APP_YAML = ("CODAF_ENABLE_RUN_TERMINAL", "CODAF_ENABLE_LOCAL_TERMINAL")


# #195 / PartyFact §11: the v1 OBO scopes, exactly. Adding one later forces every user to
# re-consent and a Marketplace re-review. Never `unity-catalog` (not a valid scope), `all-apis`
# or `*`; `model-serving` and `postgres` are unused (the app SP holds Lakebase).
V1_USER_API_SCOPES = frozenset(
    {"ai-gateway", "genie", "sandbox", "workspace.workspace", "files", "sql"}
)


def _audit_user_api_scopes(dab: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for app_name, app in ((dab.get("resources") or {}).get("apps") or {}).items():
        scopes = (app or {}).get("user_api_scopes") or []
        if len(scopes) != len(set(scopes)) or set(scopes) != V1_USER_API_SCOPES:
            errors.append(
                f"databricks.yml resources.apps.{app_name}.user_api_scopes must be exactly "
                f"{' '.join(sorted(V1_USER_API_SCOPES))}"
            )
    for target_name, target in (dab.get("targets") or {}).items():
        for app_name, app in ((((target or {}).get("resources") or {}).get("apps")) or {}).items():
            if "user_api_scopes" in (app or {}):
                errors.append(
                    f"databricks.yml targets.{target_name}.resources.apps.{app_name} must not "
                    "override user_api_scopes"
                )
    return errors


# #145: values every target must wire exactly once from a base variable that no target
# overrides (each value has to follow the deploy, not a hardcoded path).
WIRED_FROM_VARIABLE = {
    # pf-guard self-protection (PartyFact §9.1): the deployed app source path.
    "app_source_path": ("CODAF_APP_SOURCE_PATH", "${workspace.file_path}"),
}


def _audit_wired_from_variable(dab: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    variables = dab.get("variables") or {}
    targets = dab.get("targets") or {}
    for var_name, (env_name, default) in WIRED_FROM_VARIABLE.items():
        spec = variables.get(var_name)
        if not isinstance(spec, dict) or spec.get("default") != default:
            errors.append(f"databricks.yml variables.{var_name}.default must be {default}")
        for target_name, target in targets.items():
            if var_name in ((target or {}).get("variables") or {}):
                errors.append(
                    f"databricks.yml targets.{target_name}.variables must not override {var_name}"
                )
        for app_name, app in ((dab.get("resources") or {}).get("apps") or {}).items():
            env = [
                e
                for e in ((app or {}).get("config") or {}).get("env") or []
                if isinstance(e, dict) and e.get("name") == env_name
            ]
            if len(env) != 1 or env[0].get("value") != f"${{var.{var_name}}}":
                errors.append(
                    f"databricks.yml resources.apps.{app_name}.config.env must set {env_name} "
                    f"exactly once, to ${{var.{var_name}}}"
                )
    return errors


def _audit_pyproject(pyproject_text: str | None, dab: dict[str, Any]) -> list[str]:
    """The project builds from the Marketplace sync and installs the main agent's packages."""
    if pyproject_text is None:
        return ["Missing root pyproject.toml"]
    project = tomllib.loads(pyproject_text).get("project") or {}
    names = set()
    for dep in project.get("dependencies") or []:
        match = _REQUIREMENT_NAME.match(str(dep))
        if match and ";" not in str(dep):
            names.add(re.sub(r"[-_.]+", "-", match.group(1)).lower())
    errors = [
        f"pyproject.toml [project].dependencies must include {pkg} unconditionally (the main "
        "agent needs it)"
        for pkg in MAIN_AGENT_PACKAGES
        if pkg not in names
    ]
    # Building the project (hatchling) reads the readme; a file the target excludes breaks it.
    readme = project.get("readme")
    readme = readme.get("file") if isinstance(readme, dict) else readme
    mp = ((dab.get("targets") or {}).get("marketplace")) or {}
    excludes = [str(p) for p in ((mp.get("sync") or {}).get("exclude") or [])]
    if isinstance(readme, str) and _matches_any(readme, excludes):
        errors.append(
            f"pyproject.toml [project].readme {readme} is excluded from the marketplace sync, so "
            "the synced project cannot be built"
        )
    return errors


def _audit_off_on_every_target(dab: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if "include" in dab:
        errors.append(
            "databricks.yml must not use include: (the audit reads databricks.yml only)"
        )
    variables = dab.get("variables") or {}
    targets = dab.get("targets") or {}
    for var_name in OFF_ON_EVERY_TARGET:
        spec = variables.get(var_name)
        default = spec.get("default") if isinstance(spec, dict) else None
        if str(default).strip().lower() != "false":
            errors.append(f'databricks.yml variables.{var_name}.default must be "false"')
        for target_name, target in targets.items():
            overrides = (target or {}).get("variables") or {}
            if var_name in overrides and str(overrides[var_name]).strip().lower() != "false":
                errors.append(
                    f'databricks.yml targets.{target_name}.variables.{var_name} must be "false"'
                )

    # Each app env carries each wiring line exactly once, bound to its variable.
    for app_name, app in ((dab.get("resources") or {}).get("apps") or {}).items():
        env = [e for e in ((app or {}).get("config") or {}).get("env") or [] if isinstance(e, dict)]
        for var_name, env_name in OFF_ON_EVERY_TARGET.items():
            entries = [e for e in env if e.get("name") == env_name]
            if len(entries) != 1 or entries[0].get("value") != f"${{var.{var_name}}}":
                errors.append(
                    f"databricks.yml resources.apps.{app_name}.config.env must set {env_name} "
                    f"exactly once, to ${{var.{var_name}}}"
                )

    # A target-level env list (or a whole config map) can replace the base one and drop or
    # re-declare the wiring, so targets may not override app config at all.
    for target_name, target in targets.items():
        target_apps = (((target or {}).get("resources") or {}).get("apps")) or {}
        for app_name, app in target_apps.items():
            if "config" in (app or {}):
                errors.append(
                    f"databricks.yml targets.{target_name}.resources.apps.{app_name} "
                    "must not override config (it carries the flag env wiring)"
                )
    return errors


def _audit_labs_only_flags(dab: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    variables = dab.get("variables") or {}
    for var_name, env_name in LABS_ONLY_FLAGS.items():
        spec = variables.get(var_name)
        default = spec.get("default") if isinstance(spec, dict) else None
        if str(default).strip().lower() != "false":
            errors.append(f'databricks.yml variables.{var_name}.default must be "false"')
        for target_name, target in (dab.get("targets") or {}).items():
            override = ((target or {}).get("variables") or {}).get(var_name, "false")
            if target_name != LABS_TARGET and str(override).strip().lower() != "false":
                errors.append(
                    f'databricks.yml targets.{target_name}.variables.{var_name} must be "false" '
                    f"(labs only: the {LABS_TARGET} target)"
                )
        for app_name, app in ((dab.get("resources") or {}).get("apps") or {}).items():
            env = [
                e
                for e in ((app or {}).get("config") or {}).get("env") or []
                if isinstance(e, dict) and e.get("name") == env_name
            ]
            if len(env) != 1 or env[0].get("value") != f"${{var.{var_name}}}":
                errors.append(
                    f"databricks.yml resources.apps.{app_name}.config.env must set {env_name} "
                    f"exactly once, to ${{var.{var_name}}}"
                )
    return errors


def _audit_app_yaml_flags(app_yaml: dict[str, Any]) -> list[str]:
    """app.yaml boots a Marketplace listing directly; no DAB variable reaches it."""
    errors: list[str] = []
    env = [e for e in app_yaml.get("env") or [] if isinstance(e, dict)]
    for env_name in OFF_ON_EVERY_TARGET.values():
        for e in env:
            if e.get("name") == env_name and str(e.get("value")).strip().lower() != "false":
                errors.append(f'app.yaml env {env_name} must be "false" when set')
    for e in env:
        if e.get("name") in ABSENT_FROM_APP_YAML:
            errors.append(f"app.yaml env must not set {e.get('name')}")
    edition = [e for e in env if e.get("name") == OFF_IN_APP_YAML]
    if len(edition) != 1 or str(edition[0].get("value")).strip().lower() != "false":
        errors.append(f'app.yaml env must set {OFF_IN_APP_YAML} exactly once, to "false"')
    variants = [e for e in env if e.get("name") == "CODAF_BUILD_VARIANT"]
    if len(variants) != 1 or str(variants[0].get("value")).strip().lower() != "marketplace":
        errors.append('app.yaml env must set CODAF_BUILD_VARIANT exactly once, to "marketplace"')
    if app_yaml.get("health_check") != APP_YAML_HEALTH_CHECK:
        errors.append(
            "app.yaml health_check must be exactly path: /api/health and timeout_seconds: 300"
        )
    return errors


def _audit_manifest(name: str, text: str) -> list[str]:
    """#373: a listing's manifest (none exists yet) never names the edition, on or off."""
    if re.search(r"developer_mode", text, re.IGNORECASE):
        return [f"{name} must not set developer mode: app.yaml keeps it off for a listing"]
    return []


def _matches_any(rel_posix: str, patterns: list[str]) -> bool:
    for raw in patterns:
        pat = raw.strip()
        while pat.startswith("./"):
            pat = pat[2:]
        if fnmatch.fnmatch(rel_posix, pat):
            return True
        if pat.endswith("/**"):
            prefix = pat[:-3].rstrip("/")
            if rel_posix == prefix or rel_posix.startswith(prefix + "/"):
                return True
    return False


def stage_marketplace_files(root: Path, dab: dict[str, Any]) -> list[Path]:
    """Compute the concrete file list that the Marketplace DAB target would sync."""
    mp = ((dab.get("targets") or {}).get("marketplace")) or {}
    sync_cfg = mp.get("sync") or {}
    excludes = [str(p) for p in (sync_cfg.get("exclude") or [])]
    # Always exclude VCS internals & python bytecode from staging scan
    excludes.extend([".git/**", "**/__pycache__/**", "*.pyc"])

    staged: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if _matches_any(rel, excludes):
            continue
        staged.append(path)
    return staged


def _audit_config(
    dab_text: str | None, app_yaml_text: str | None, pyproject_text: str | None
) -> tuple[list[str], dict]:
    """databricks.yml, app.yaml and pyproject.toml rules (the working-tree and git-ref audits)."""
    errors: list[str] = []

    # 1. Verify root databricks.yml marketplace target is default & excludes required paths
    dab: dict[str, Any] = {}
    if dab_text is None:
        errors.append("Missing root databricks.yml")
    else:
        dab = yaml.safe_load(dab_text) or {}
        targets = dab.get("targets") or {}
        mp = targets.get("marketplace") or {}
        if not mp.get("default"):
            errors.append("databricks.yml targets.marketplace must set default: true")
        excludes = [str(p) for p in ((mp.get("sync") or {}).get("exclude") or [])]
        for req_ex in REQUIRED_MARKETPLACE_EXCLUDES:
            if req_ex not in excludes:
                errors.append(
                    f"databricks.yml targets.marketplace.sync.exclude must include '{req_ex}'"
                )

        # #120: the Browser Terminal and its zero-click coding-agent install (third-party
        # binaries fetched at runtime) stay opt-in for Marketplace installs.
        mp_vars = mp.get("variables") or {}
        for var_name in MARKETPLACE_OPT_IN_VARIABLES:
            if str(mp_vars.get(var_name, "")).strip().lower() != "false":
                errors.append(
                    f'databricks.yml targets.marketplace.variables.{var_name} must be "false"'
                )

        for var_name, pinned in MARKETPLACE_PINNED_VARIABLES.items():
            if str(mp_vars.get(var_name, "")).strip().lower() != pinned:
                errors.append(
                    f'databricks.yml targets.marketplace.variables.{var_name} must be "{pinned}"'
                )

        errors.extend(_audit_off_on_every_target(dab))
        errors.extend(_audit_labs_only_flags(dab))
        errors.extend(_audit_wired_from_variable(dab))
        errors.extend(_audit_user_api_scopes(dab))

        apps = (dab.get("resources") or {}).get("apps") or {}
        if not apps:
            errors.append("databricks.yml must declare resources.apps")
    errors.extend(_audit_pyproject(pyproject_text, dab))

    if app_yaml_text is None:
        errors.append("Missing root app.yaml")
    else:
        app_yaml = yaml.safe_load(app_yaml_text) or {}
        if "user_api_scopes" in app_yaml:
            errors.append("user_api_scopes belongs in databricks.yml, not app.yaml")
        errors.extend(_audit_app_yaml_flags(app_yaml))
    return errors, dab


def _read_optional(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.exists() else None


def audit_repo(root: Path) -> list[str]:
    """Return a list of Marketplace compliance errors (empty list == PASS)."""
    errors, dab = _audit_config(
        _read_optional(root / "databricks.yml"),
        _read_optional(root / "app.yaml"),
        _read_optional(root / "pyproject.toml"),
    )
    if any(p.name.lower() == "app.yml" for p in root.iterdir() if p.is_file()):
        errors.append("Forbidden app.yml: Databricks Apps reads it too; use app.yaml only")
    for path in root.iterdir():
        if path.is_file() and path.name.lower() in MANIFEST_NAMES:
            errors.extend(_audit_manifest(path.name, path.read_text("utf-8", errors="replace")))

    # 2. Verify zero Night Owl / PAT-rotation files or symbols in ANY file under backend/codaf/
    core_dir = root / "backend" / "codaf"
    if core_dir.exists():
        for path in sorted(core_dir.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                # The secure-code allowlist is keyed on a path, so core paths must be real.
                errors.append(f"Forbidden symlink in core package: {rel}")
                continue
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            if FORBIDDEN_CORE_PATTERNS[0][1].search(rel) or "pat_rotat" in rel.lower():
                errors.append(f"Forbidden Night Owl/PAT filename in core package: {rel}")
            text = path.read_text(encoding="utf-8", errors="replace")
            for label, pattern in FORBIDDEN_CORE_PATTERNS:
                if rel == SECURE_CODE_MODULE and label in SECURE_CODE_ALLOWED_LABELS:
                    continue
                if pattern.search(text):
                    errors.append(f"Forbidden pattern '{label}' found in core file: {rel}")

    # 2b. frontend/dist ships to Marketplace, so its source must not name Night Owl either.
    # Test files never reach the bundle.
    night_owl_pattern = FORBIDDEN_CORE_PATTERNS[0][1]
    spa_dir = root / "frontend" / "src"
    if spa_dir.exists():
        for path in sorted(spa_dir.rglob("*")):
            if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".css"}:
                continue
            if ".test." in path.name:
                continue
            rel = path.relative_to(root).as_posix()
            if night_owl_pattern.search(path.read_text(encoding="utf-8", errors="replace")):
                errors.append(f"Forbidden pattern 'night_owl' found in shipped frontend: {rel}")

    # 3. Audit the actual staged Marketplace sync tree for leaked extras/docs or internal hosts
    if dab:
        for path in stage_marketplace_files(root, dab):
            rel = path.relative_to(root).as_posix()
            if rel.startswith(("extras/", "docs/", "project-knowhow/", "tests/")):
                errors.append(f"Forbidden path leaked into staged Marketplace artifact: {rel}")
                continue
            if path.suffix in STAGED_TEXT_SUFFIXES:
                text = path.read_text(encoding="utf-8", errors="replace")
                for label, pattern in FORBIDDEN_STAGED_HOST_PATTERNS:
                    if pattern.search(text):
                        errors.append(
                            f"Forbidden staged host pattern '{label}' found in {rel}"
                        )
                # Nothing Marketplace ships may name Night Owl; prose docs (README.md, LICENSE)
                # may say it was removed.
                already_scanned = rel.startswith("backend/codaf/")  # step 2 reports those
                if path.suffix != ".md" and not already_scanned and night_owl_pattern.search(text):
                    errors.append(f"Forbidden pattern 'night_owl' found in staged file: {rel}")

    # 4. Verify committed lockfiles contain zero internal Databricks proxy URLs
    for rel_lock in ("uv.lock", "frontend/package-lock.json"):
        lock_path = root / rel_lock
        if lock_path.exists():
            text = lock_path.read_text(encoding="utf-8", errors="replace")
            if FORBIDDEN_LOCKFILE_HOST in text:
                errors.append(
                    f"Internal proxy host '{FORBIDDEN_LOCKFILE_HOST}' found in {rel_lock}; "
                    "run scripts/rewrite_lockfiles.py before committing"
                )

    return errors


# --- #195 / PartyFact §11, §20 item 5: the release tag tree -------------------------------------
# A listing ships `git_url@tag`, so DAB sync.exclude never applies: the tag tree carries docs/,
# tests/, scripts/, project-knowhow/ and the vendored skills/ next to the app. Zones:
#   core    backend/codaf/**    every FORBIDDEN_CORE_PATTERNS ban (secure-code allowlist as in
#                               audit_repo), Night Owl/PAT file names, strict UTF-8, hosts
#   runtime everything else     every FORBIDDEN_CORE_PATTERNS ban and the internal hosts, in every
#           (app.yaml, databricks.yml, pyproject.toml, uv.lock, shared/, frontend/ incl. src and
#           the committed dist/, .github/)
#   skills  skills/**           vendored, but loaded at runtime: hosts, and Night Owl in non-.md
#                               files (as the working-tree audit); the skills document the public
#                               CLI client, so `all-apis` / `databricks-cli` are allowed (PAT
#                               minting and pat_rotator are not)
#   data    DATA_PREFIXES, root prose, frontend test files and test doubles (*.test.*, *.fake.*):
#                               the credential scan only (they record the bans)
# Every zone gets the credential scan; nothing may be a symlink, submodule or LFS pointer, because
# the audit cannot see what those ship, and a root app.yml (Databricks Apps reads it too) is
# refused. Only real images and fonts (BINARY_MAGIC) skip the text rules; a NUL byte does not.
DATA_PREFIXES = ("docs/", "tests/", "project-knowhow/", "scripts/")
SKILLS_PREFIX = "skills/"
# An image or font is skipped only when its bytes start like one, so `evil.js.png` holding text is
# still read as text.
BINARY_MAGIC: dict[str, tuple[bytes, ...]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".webp": (b"RIFF",),
    ".ico": (b"\x00\x00\x01\x00",),
    ".woff": (b"wOFF",),
    ".woff2": (b"wOF2",),
    ".ttf": (b"\x00\x01\x00\x00", b"true"),
    ".otf": (b"OTTO",),
}
# Banned in skills/ too: the vendored skills may document the public CLI client, never PAT minting
SKILLS_BANNED_LABELS = frozenset({"pat_rotator", "token_create_api"})


def _is_binary_asset(rel: str, data: bytes) -> bool:
    return data.startswith(BINARY_MAGIC.get(Path(rel).suffix.lower(), (b"\x00\x00\x00\x00\x00",)))
ROOT_PROSE = frozenset({"LICENSE"})
CORE_PREFIX = "backend/codaf/"

# Same patterns as BundleChecker's worker-commit scan (codaf.publisher.bundle_checker), kept here
# so the audit runs without importing the app, plus Databricks OAuth secrets and JWTs.
CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("databricks_pat", re.compile(r"\bdapi[0-9a-fA-F]{24,}\b")),
    ("databricks_oauth_secret", re.compile(r"\bdose[0-9a-fA-F]{24,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_grained", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("openai_or_anthropic_key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
)
_LFS_POINTER = b"version https://git-lfs.github.com/spec/"
_SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@{}^~-]{0,199}$")


def _zone(rel: str) -> str:
    if rel.startswith(CORE_PREFIX):
        return "core"
    if rel.startswith(DATA_PREFIXES):
        return "data"
    if rel.startswith(SKILLS_PREFIX):
        return "skills"
    if "/" not in rel and (rel.endswith(".md") or rel in ROOT_PROSE):
        return "data"
    name = rel.rsplit("/", 1)[-1]
    if rel.startswith("frontend/src/") and (".test." in name or ".fake." in name):
        return "data"
    return "runtime"


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    import os
    import subprocess

    # No user or system git config: a hostile config cannot alias or hook these read-only calls
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    }
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        input=stdin,
        capture_output=True,
        check=True,
        env=env,
    ).stdout


def _read_tree(root: Path, ref: str) -> tuple[list[tuple[str, str, str]], dict[str, bytes]]:
    """``(mode, sha, path)`` for every entry at ``ref``, plus each blob's bytes by sha."""
    commit = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").decode().strip()
    listing = _git(root, "ls-tree", "-r", "-z", "--full-tree", commit)
    entries: list[tuple[str, str, str]] = []
    for raw in listing.split(b"\0"):
        if not raw:
            continue
        meta, path = raw.split(b"\t", 1)
        mode, _type, sha = meta.decode().split()
        entries.append((mode, sha, path.decode("utf-8", errors="surrogateescape")))
    shas = sorted({sha for mode, sha, _ in entries if mode != "160000"})
    out = _git(root, "cat-file", "--batch", stdin="".join(f"{s}\n" for s in shas).encode())
    blobs: dict[str, bytes] = {}
    pos = 0
    while pos < len(out):
        header_end = out.index(b"\n", pos)
        sha, _type, size = out[pos:header_end].decode().split()
        start = header_end + 1
        blobs[sha] = out[start : start + int(size)]
        pos = start + int(size) + 1
    return entries, blobs


def audit_git_ref(root: Path, ref: str) -> list[str]:
    """Audit the tree a listing ships: ``git ls-tree -r <ref>`` (empty list == PASS)."""
    import subprocess

    if not _SAFE_REF.match(ref):
        return [f"Refusing git ref {ref!r}: not a plain branch, tag or commit name"]
    try:
        entries, blobs = _read_tree(root, ref)
    except subprocess.CalledProcessError:
        return [f"Cannot read git ref {ref!r} in {root}"]

    by_path = {path: blobs.get(sha) for mode, sha, path in entries if mode.startswith("100")}

    def _text(rel: str) -> str | None:
        data = by_path.get(rel)
        return None if data is None else data.decode("utf-8", errors="replace")

    errors, _dab = _audit_config(
        _text("databricks.yml"), _text("app.yaml"), _text("pyproject.toml")
    )
    night_owl = FORBIDDEN_CORE_PATTERNS[0][1]
    for mode, sha, rel in entries:
        if mode == "160000":
            errors.append(f"Forbidden submodule in release tree (content not audited): {rel}")
            continue
        if mode == "120000":
            errors.append(f"Forbidden symlink in release tree: {rel}")
            continue
        if rel.lower() == "app.yml":
            errors.append(f"Forbidden {rel} in release tree: the app config is app.yaml only")
        data = blobs[sha]
        if data.startswith(_LFS_POINTER):
            errors.append(f"Forbidden Git LFS pointer in release tree (content not audited): {rel}")
            continue
        text = data.decode("utf-8", errors="replace")
        if rel.lower() in MANIFEST_NAMES:
            errors.extend(_audit_manifest(rel, text))
        for label, pattern in CREDENTIAL_PATTERNS:
            if pattern.search(text):
                errors.append(f"Credential pattern '{label}' found in release tree file: {rel}")
        zone = _zone(rel)
        if zone == "data":
            continue
        if zone == "core":
            if night_owl.search(rel) or "pat_rotat" in rel.lower():
                errors.append(f"Forbidden Night Owl/PAT filename in core package: {rel}")
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                errors.append(f"Core file is not UTF-8, so the audit cannot read it: {rel}")
        elif _is_binary_asset(rel, data):
            continue  # images and fonts; core files are always read as text
        if zone in ("core", "runtime"):
            for label, pattern in FORBIDDEN_CORE_PATTERNS:
                if rel == SECURE_CODE_MODULE and label in SECURE_CODE_ALLOWED_LABELS:
                    continue
                if pattern.search(text):
                    errors.append(f"Forbidden pattern '{label}' found in {zone} file: {rel}")
        else:  # skills
            if not rel.endswith(".md") and night_owl.search(text):
                errors.append(f"Forbidden pattern 'night_owl' found in skills file: {rel}")
            for label, pattern in FORBIDDEN_CORE_PATTERNS:
                if label in SKILLS_BANNED_LABELS and pattern.search(text):
                    errors.append(f"Forbidden pattern '{label}' found in skills file: {rel}")
        for label, pattern in FORBIDDEN_STAGED_HOST_PATTERNS:
            if pattern.search(text):
                errors.append(f"Forbidden host pattern '{label}' found in release tree: {rel}")

    for rel_lock in ("uv.lock", "frontend/package-lock.json"):
        lock_text = _text(rel_lock)
        if lock_text is not None and FORBIDDEN_LOCKFILE_HOST in lock_text:
            errors.append(f"Internal proxy host '{FORBIDDEN_LOCKFILE_HOST}' found in {rel_lock}")
    return errors


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument(
        "--git-ref",
        help="audit the tree at this git ref (git ls-tree -r <ref>), as a listing ships it, "
        "instead of the DAB-synced working tree",
    )
    args = parser.parse_args(argv)
    root = Path(args.root)
    errors = audit_git_ref(root, args.git_ref) if args.git_ref else audit_repo(root)
    where = f"{root} @ {args.git_ref}" if args.git_ref else str(root)
    if errors:
        print(f"Marketplace build audit FAILED ({where}):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"Marketplace build audit PASSED ({where})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
