#!/usr/bin/env python3
"""Audit CoDAF repo & staged Marketplace sync tree for Marketplace compliance (#39)."""

from __future__ import annotations

import fnmatch
import re
import sys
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


# enable_terminal is covered by OFF_ON_EVERY_TARGET below.
MARKETPLACE_OPT_IN_VARIABLES = ("auto_install_ug",)
MARKETPLACE_PINNED_VARIABLES = {"build_variant": "marketplace", "main_agent": "orchestrator"}
# #182: the chat main agent. Default and Marketplace stay "orchestrator"; dev may opt in.
MAIN_AGENT_VARIABLE = ("main_agent", "CODAF_MAIN_AGENT")
MAIN_AGENT_CHOICES = ("orchestrator", "agentbricks")
# #136 / PartyFact §11, §12, §19: these stay "false" on EVERY target (default and overrides),
# each wired to the app env var it controls so the app never falls back to code defaults.
OFF_ON_EVERY_TARGET = {
    "enable_terminal": "CODAF_ENABLE_TERMINAL",
    "enable_in_app": "CODAF_ENABLE_IN_APP",
    "require_passkey": "CODAF_REQUIRE_WEBAUTHN",
}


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


def _audit_main_agent(dab: dict[str, Any]) -> list[str]:
    """CODAF_MAIN_AGENT is wired once from var.main_agent; every value is a known choice."""
    var_name, env_name = MAIN_AGENT_VARIABLE
    errors: list[str] = []
    spec = (dab.get("variables") or {}).get(var_name)
    if not isinstance(spec, dict) or str(spec.get("default")).strip() != "orchestrator":
        errors.append(f'databricks.yml variables.{var_name}.default must be "orchestrator"')
    for target_name, target in (dab.get("targets") or {}).items():
        overrides = (target or {}).get("variables") or {}
        if var_name in overrides and str(overrides[var_name]).strip() not in MAIN_AGENT_CHOICES:
            errors.append(
                f"databricks.yml targets.{target_name}.variables.{var_name} must be one of "
                f"{', '.join(MAIN_AGENT_CHOICES)}"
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


def _audit_app_yaml_flags(app_yaml: dict[str, Any]) -> list[str]:
    """app.yaml boots a Marketplace listing directly; no DAB variable reaches it."""
    errors: list[str] = []
    env = [e for e in app_yaml.get("env") or [] if isinstance(e, dict)]
    for env_name in OFF_ON_EVERY_TARGET.values():
        for e in env:
            if e.get("name") == env_name and str(e.get("value")).strip().lower() != "false":
                errors.append(f'app.yaml env {env_name} must be "false" when set')
    for e in env:
        if e.get("name") == MAIN_AGENT_VARIABLE[1] and str(e.get("value")).strip() != (
            "orchestrator"
        ):
            errors.append(f'app.yaml env {MAIN_AGENT_VARIABLE[1]} must be "orchestrator" when set')
    variants = [e for e in env if e.get("name") == "CODAF_BUILD_VARIANT"]
    if len(variants) != 1 or str(variants[0].get("value")).strip().lower() != "marketplace":
        errors.append('app.yaml env must set CODAF_BUILD_VARIANT exactly once, to "marketplace"')
    return errors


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


def audit_repo(root: Path) -> list[str]:
    """Return a list of Marketplace compliance errors (empty list == PASS)."""
    errors: list[str] = []

    # 1. Verify root databricks.yml marketplace target is default & excludes required paths
    dab_path = root / "databricks.yml"
    dab: dict[str, Any] = {}
    if not dab_path.exists():
        errors.append("Missing root databricks.yml")
    else:
        dab = yaml.safe_load(dab_path.read_text(encoding="utf-8")) or {}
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
        errors.extend(_audit_wired_from_variable(dab))
        errors.extend(_audit_main_agent(dab))

        apps = (dab.get("resources") or {}).get("apps") or {}
        if not apps:
            errors.append("databricks.yml must declare resources.apps")

    app_yaml_path = root / "app.yaml"
    if not app_yaml_path.exists():
        errors.append("Missing root app.yaml")
    else:
        app_yaml = yaml.safe_load(app_yaml_path.read_text(encoding="utf-8")) or {}
        if "user_api_scopes" in app_yaml:
            errors.append("user_api_scopes belongs in databricks.yml, not app.yaml")
        errors.extend(_audit_app_yaml_flags(app_yaml))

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


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    errors = audit_repo(root)
    if errors:
        print("Marketplace build audit FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"Marketplace build audit PASSED ({root})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
