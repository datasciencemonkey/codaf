# Vendored from github.com/databricks-solutions/partner-ai-dev-kit at commit
# 16d7c18a823c75c60b5df07fcdf07847259e20e3, file mcp/tools/validator.py.
# Copyright (2026) Databricks, Inc. Subject to the Databricks License: see LICENSE.md and
# NOTICE.txt in this directory.
# MODIFIED by PartyFact (datasciencemonkey/codaf #181): only these six comment lines were added;
# everything below is byte-for-byte upstream. Re-sync with skills/partner/VENDORED.md.
"""
tools/validator.py — validate_pwaf: PWAF compliance checker for a connector directory.

Checks a local connector directory against PWAF requirements and returns a
per-item checklist with PASS / FAIL / WARN status.

Tools exposed:
  validate_pwaf(connector_dir) → compliance report dict
"""

import re
import os
import pathlib
from typing import Literal

CheckStatus = Literal["PASS", "FAIL", "WARN", "SKIP"]


def _check(status: CheckStatus, item: str, detail: str = "") -> dict:
    return {"status": status, "item": item, "detail": detail}


def validate_pwaf(connector_dir: str) -> dict:
    """
    Validate a connector directory against PWAF requirements.

    Checks:
      1. User-Agent set on every outbound connection
      2. All 4 auth types implemented (PAT, OAuth M2M, U2M browser, U2M token-env)
      3. run_tests.sh present with env -i isolation
      4. DATABRICKS_AUTH_TYPE never set in test env
      5. APP_AUTH_TYPE used as auth selector (not DATABRICKS_AUTH_TYPE)
      6. .env.template present with required variable placeholders
      7. No hardcoded workspace URLs, tokens, or warehouse IDs in source files
      8. build_report.md present

    Args:
        connector_dir: Absolute or relative path to the connector directory.

    Returns:
        Dict with keys:
          - connector_dir: str
          - overall: "PASS" | "FAIL" | "WARN"
          - checks: list of check dicts (status, item, detail)
          - summary: dict with PASS/FAIL/WARN counts
    """
    root = pathlib.Path(connector_dir).expanduser().resolve()
    checks = []

    if not root.exists():
        return {
            "connector_dir": str(root),
            "overall": "FAIL",
            "checks": [_check("FAIL", "directory-exists", f"Path not found: {root}")],
            "summary": {"PASS": 0, "FAIL": 1, "WARN": 0, "SKIP": 0},
        }

    # Collect source files (exclude node_modules, target, __pycache__, .git)
    _EXCLUDE_DIRS = {
        "node_modules", "target", "__pycache__", ".git", "vendor",
        "dist", "build", ".gradle",
    }
    source_files = []
    for path in root.rglob("*"):
        if path.is_file() and not any(p in _EXCLUDE_DIRS for p in path.parts):
            source_files.append(path)

    def read_sources() -> str:
        """Concatenate all source file contents for pattern matching."""
        parts = []
        for f in source_files:
            try:
                parts.append(f.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                pass
        return "\n".join(parts)

    all_source = read_sources()

    # ── 1. User-Agent telemetry ───────────────────────────────────────────────
    ua_patterns = [
        r"userAgentEntry",           # Node.js, Go SQL
        r"WithUserAgentEntry",       # Go SQL driver
        r"WithProduct|WithPartner",  # Go SDK
        r"with_product|with_partner",# Python SDK
        r"UserAgent=",               # JDBC URL param
        r"UserAgent\.with",          # Java SDK
        r"user.agent",               # REST API header (case-insensitive match below)
        r"User-Agent",
    ]
    ua_found = any(re.search(p, all_source, re.IGNORECASE) for p in ua_patterns)
    checks.append(_check(
        "PASS" if ua_found else "FAIL",
        "user-agent-telemetry",
        "User-Agent / userAgentEntry set on connections" if ua_found
        else "No User-Agent telemetry found — add userAgentEntry / WithProduct / with_product",
    ))

    # ── 2. All 4 auth types ───────────────────────────────────────────────────
    auth_types = {
        # Match any branch on the string "pat" (APP_AUTH_TYPE==, auth_type==, case "pat":, etc.)
        "pat":              r'["\']pat["\']',
        "oauth_m2m":        r'["\']oauth_m2m["\']|oauth.m2m',
        "u2m_custom_oauth": r'u2m_custom_oauth_app|external.browser|ExternalBrowser|browserFlow',
        "u2m_token_env":    r'u2m_token_env|DATABRICKS_ACCESS_TOKEN',
    }
    for auth_key, pattern in auth_types.items():
        found = bool(re.search(pattern, all_source, re.IGNORECASE))
        checks.append(_check(
            "PASS" if found else "FAIL",
            f"auth-type-{auth_key}",
            f"'{auth_key}' auth type found" if found
            else f"'{auth_key}' auth type not found — add branch for APP_AUTH_TYPE=={auth_key}",
        ))

    # ── 3. run_tests.sh with env -i ───────────────────────────────────────────
    run_tests = root / "run_tests.sh"
    if run_tests.exists():
        content = run_tests.read_text(encoding="utf-8", errors="ignore")
        has_env_i = bool(re.search(r"env\s+-i", content))
        checks.append(_check(
            "PASS" if has_env_i else "FAIL",
            "run-tests-env-isolation",
            "run_tests.sh uses env -i isolation" if has_env_i
            else "run_tests.sh found but does not use 'env -i' — each auth test must run in a clean environment",
        ))
        # Check for RESULT: line
        has_result = bool(re.search(r"RESULT:\s*connector=", content))
        checks.append(_check(
            "PASS" if has_result else "WARN",
            "run-tests-result-line",
            "run_tests.sh emits RESULT: line for machine parsing" if has_result
            else "run_tests.sh missing 'RESULT: connector=...' line — add for run_all.sh compatibility",
        ))
    else:
        checks.append(_check("FAIL", "run-tests-env-isolation",
                             "run_tests.sh not found"))
        checks.append(_check("FAIL", "run-tests-result-line",
                             "run_tests.sh not found"))

    # ── 4. DATABRICKS_AUTH_TYPE not set in test env ───────────────────────────
    if run_tests.exists():
        content = run_tests.read_text(encoding="utf-8", errors="ignore")
        bad = bool(re.search(r'DATABRICKS_AUTH_TYPE\s*=', content))
        checks.append(_check(
            "FAIL" if bad else "PASS",
            "no-databricks-auth-type-in-tests",
            "DATABRICKS_AUTH_TYPE found in run_tests.sh — remove it; use APP_AUTH_TYPE instead"
            if bad else "DATABRICKS_AUTH_TYPE correctly absent from test runner",
        ))
    else:
        checks.append(_check("SKIP", "no-databricks-auth-type-in-tests",
                             "run_tests.sh not found"))

    # ── 5. APP_AUTH_TYPE used as selector ─────────────────────────────────────
    app_auth = bool(re.search(r'APP_AUTH_TYPE', all_source))
    checks.append(_check(
        "PASS" if app_auth else "FAIL",
        "app-auth-type-selector",
        "APP_AUTH_TYPE used as connector-level auth selector" if app_auth
        else "APP_AUTH_TYPE not found — connector must use APP_AUTH_TYPE (not DATABRICKS_AUTH_TYPE) to branch on auth type",
    ))

    # ── 6. .env.template ─────────────────────────────────────────────────────
    env_template = root / ".env.template"
    if env_template.exists():
        tmpl = env_template.read_text(encoding="utf-8", errors="ignore")
        # DATABRICKS_HTTP_PATH is only required for SQL-based connectors
        required_vars = [
            "DATABRICKS_HOST",
            "DATABRICKS_TOKEN",
            "DATABRICKS_CLIENT_ID",
            "DATABRICKS_CLIENT_SECRET",
        ]
        missing = [v for v in required_vars if v not in tmpl]
        if missing:
            checks.append(_check(
                "WARN", "env-template",
                f".env.template present but missing placeholders: {', '.join(missing)}",
            ))
        else:
            checks.append(_check("PASS", "env-template",
                                 ".env.template present with all required variable placeholders"))
    else:
        checks.append(_check("FAIL", "env-template",
                             ".env.template not found — add it so partners know what to configure"))

    # ── 7. No hardcoded secrets or workspace URLs ─────────────────────────────
    _HARDCODED_PATTERNS = [
        (r'dapi[0-9a-f]{32}', "hardcoded PAT token (dapi...)"),
        # Only flag workspace URLs that are NOT inside placeholder/example text
        # (i.e. not preceded by "e.g.", "example", "<", or followed by ">")
        (r'(?<!e\.g\. )(?<!example: )(?<!<)https://[a-z0-9-]+\.azuredatabricks\.net(?![>\s]*["\']?\s*#)',
         "hardcoded Azure workspace URL"),
        (r'(?<!e\.g\. )(?<!example: )(?<!<)https://[a-z0-9-]+\.gcp\.databricks\.com(?![>\s]*["\']?\s*#)',
         "hardcoded GCP workspace URL"),
        (r'(?<!e\.g\. )(?<!example: )(?<!<)https://[a-z0-9-]+\.cloud\.databricks\.com(?![>\s]*["\']?\s*#)',
         "hardcoded AWS workspace URL"),
        (r'/sql/1\.0/warehouses/[0-9a-f]{16}', "hardcoded warehouse ID"),
    ]
    hardcoded_issues = []
    for f in source_files:
        if f.suffix in {".md", ".txt", ".template"} or f.name in {
            ".env", ".env.template", "build_report.md", "run_tests.sh",
            "run_all.sh", "CHANGELOG.md", "README.md",
        }:
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for pattern, label in _HARDCODED_PATTERNS:
            if re.search(pattern, text):
                # Skip lines that are clearly comments/docstrings with placeholder examples
                for line in text.splitlines():
                    if re.search(pattern, line):
                        stripped = line.strip()
                        is_example = any(kw in stripped.lower() for kw in
                                         ["e.g.", "example", "placeholder", "#", "//", "*", '"""', "'''"])
                        if not is_example:
                            hardcoded_issues.append(f"{f.name}: {label}")
                            break

    checks.append(_check(
        "FAIL" if hardcoded_issues else "PASS",
        "no-hardcoded-credentials",
        f"Hardcoded values found: {'; '.join(hardcoded_issues)}"
        if hardcoded_issues else "No hardcoded workspace URLs, tokens, or warehouse IDs",
    ))

    # ── 8. build_report.md ────────────────────────────────────────────────────
    build_report = root / "build_report.md"
    checks.append(_check(
        "PASS" if build_report.exists() else "WARN",
        "build-report",
        "build_report.md present" if build_report.exists()
        else "build_report.md not found — generate using the build-report skill after testing",
    ))

    # ── Summary ───────────────────────────────────────────────────────────────
    counts: dict[str, int] = {"PASS": 0, "FAIL": 0, "WARN": 0, "SKIP": 0}
    for c in checks:
        counts[c["status"]] = counts.get(c["status"], 0) + 1

    overall: CheckStatus = (
        "FAIL" if counts["FAIL"] > 0
        else "WARN" if counts["WARN"] > 0
        else "PASS"
    )

    return {
        "connector_dir": str(root),
        "overall": overall,
        "checks": checks,
        "summary": counts,
    }
