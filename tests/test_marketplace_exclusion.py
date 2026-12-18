"""TDD tests for Marketplace build exclusion audit and public-registry lockfile rewriter."""

from __future__ import annotations

import shutil
from pathlib import Path

from scripts.audit_marketplace_build import audit_repo
from scripts.rewrite_lockfiles import rewrite_lockfiles


def _copy_minimal_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "backend" / "codaf").mkdir(parents=True)
    (root / "backend" / "codaf" / "__init__.py").write_text('__version__ = "0.1.0"\n')
    (root / "frontend").mkdir(parents=True)
    shutil.copy(Path("databricks.yml"), root / "databricks.yml")
    shutil.copy(Path("app.yaml"), root / "app.yaml")
    (root / "uv.lock").write_text(
        'url = "https://files.pythonhosted.org/packages/x/foo-1.0.whl"\n'
    )
    (root / "frontend" / "package-lock.json").write_text(
        '{"resolved": "https://registry.npmjs.org/react/-/react-19.0.0.tgz"}\n'
    )
    return root


def test_audit_passes_on_clean_marketplace_repo(tmp_path: Path) -> None:
    root = _copy_minimal_repo(tmp_path)
    assert audit_repo(root) == []


def test_audit_fails_when_night_owl_or_pat_rotator_leaks_into_core(tmp_path: Path) -> None:
    root = _copy_minimal_repo(tmp_path)
    (root / "backend" / "codaf" / "night_owl.py").write_text("# forbidden\n")
    (root / "backend" / "codaf" / "leak.py").write_text("from codaf_night_owl import pat_rotator\n")
    errors = audit_repo(root)
    assert any("night_owl" in e for e in errors)
    assert any("pat_rotator" in e for e in errors)


def test_audit_fails_if_marketplace_dab_missing_extras_exclude(tmp_path: Path) -> None:
    root = _copy_minimal_repo(tmp_path)
    dab = root / "databricks.yml"
    dab.write_text(dab.read_text().replace("- extras/**", "- nothing/**"))
    errors = audit_repo(root)
    assert any("extras/**" in e for e in errors)


def test_audit_fails_on_internal_databricks_proxy_in_lockfiles_and_rewriter_fixes_it(
    tmp_path: Path,
) -> None:
    root = _copy_minimal_repo(tmp_path)
    (root / "uv.lock").write_text(
        'registry = "https://pypi-proxy.cloud.databricks.com/simple"\n'
        'url = "https://pypi-proxy.cloud.databricks.com/packages/ab/cd/pkg-1.0.whl"\n'
    )
    (root / "frontend" / "package-lock.json").write_text(
        '{"resolved": "https://npm-proxy.cloud.databricks.com/react/-/react-19.0.0.tgz"}\n'
    )

    errors = audit_repo(root)
    assert any("uv.lock" in e for e in errors)
    assert any("package-lock.json" in e for e in errors)

    changed = rewrite_lockfiles(root)
    assert len(changed) == 2
    assert "cloud.databricks.com" not in (root / "uv.lock").read_text()
    assert "cloud.databricks.com" not in (root / "frontend" / "package-lock.json").read_text()
    assert audit_repo(root) == []


def test_audit_verifies_marketplace_default_target_and_blocks_internal_fevm_in_staged_tree(
    tmp_path: Path,
) -> None:
    root = _copy_minimal_repo(tmp_path)
    # Staged file containing an internal FEVM hostname MUST be rejected
    (root / "backend" / "codaf" / "leaked_host.py").write_text(
        'HOST = "https://fevm-serverless-9cefok.cloud.databricks.com"\n'
    )
    errors = audit_repo(root)
    assert any("internal_fevm_host" in e for e in errors)
    (root / "backend" / "codaf" / "leaked_host.py").unlink()

    # Removing default: true from marketplace target MUST fail
    dab = root / "databricks.yml"
    dab.write_text(dab.read_text().replace("default: true", "default: false"))
    errors2 = audit_repo(root)
    assert any("default: true" in e for e in errors2)


def test_audit_requires_marketplace_terminal_and_agent_auto_install_opt_in(
    tmp_path: Path,
) -> None:
    """#120 ruling: Marketplace never downloads third-party agent binaries without consent."""
    root = _copy_minimal_repo(tmp_path)
    dab = root / "databricks.yml"
    original = dab.read_text()
    dab.write_text(original.replace('auto_install_ug: "false"', 'auto_install_ug: "true"'))
    errors = audit_repo(root)
    assert any("auto_install_ug" in e for e in errors)

    dab.write_text(original.replace('enable_terminal: "false"', 'enable_terminal: "true"'))
    errors2 = audit_repo(root)
    assert any("enable_terminal" in e for e in errors2)


def test_audit_fails_on_any_night_owl_spelling_in_core(tmp_path: Path) -> None:
    """#122: core stays neutral; every spelling of the plugin's name is a leak."""
    root = _copy_minimal_repo(tmp_path)
    for i, spelling in enumerate(("NightOwl", "night-owl", "Night Owl", "NIGHT_OWL")):
        (root / "backend" / "codaf" / f"leak{i}.py").write_text(f"LABEL = '{spelling}'\n")
    errors = audit_repo(root)
    leaked = [e for e in errors if "night_owl" in e]
    assert len(leaked) == 4, errors


def test_audit_scans_shipped_frontend_source_but_not_its_tests(tmp_path: Path) -> None:
    """frontend/dist ships to Marketplace, so frontend/src must stay plugin-neutral too."""
    root = _copy_minimal_repo(tmp_path)
    src = root / "frontend" / "src" / "terminal"
    src.mkdir(parents=True)
    (src / "Knob.test.tsx").write_text("const label = 'Night Owl';\n")
    assert audit_repo(root) == []
    (src / "Knob.tsx").write_text("export const L = 'Night Owl';\n")
    errors = audit_repo(root)
    assert any("frontend/src/terminal/Knob.tsx" in e for e in errors)


def test_audit_pins_marketplace_to_no_auth_plugins(tmp_path: Path) -> None:
    """#122: Marketplace never loads an auth plugin (build variant + plugin paths pinned)."""
    root = _copy_minimal_repo(tmp_path)
    dab = root / "databricks.yml"
    original = dab.read_text()
    assert audit_repo(root) == []
    dab.write_text(original.replace('build_variant: "marketplace"', 'build_variant: "dev"'))
    assert any("build_variant" in e for e in audit_repo(root))
    dab.write_text(
        original.replace('auth_plugin_paths: "none"', 'auth_plugin_paths: "extras/x"')
    )
    assert any("auth_plugin_paths" in e for e in audit_repo(root))


def test_dab_wires_the_opt_in_knobs_with_unchanged_defaults() -> None:
    import yaml

    dab = yaml.safe_load(Path("databricks.yml").read_text())
    variables = dab["variables"]
    assert variables["build_variant"]["default"] == "marketplace"
    assert variables["auth_plugin_paths"]["default"] == "none"
    assert variables["enable_offline_oauth"]["default"] == "false"
    assert variables["oauth_client_id"]["default"] == "unconfigured"
    app_env = dab["resources"]["apps"]["codaf_app"]["config"]["env"]
    env = {e["name"]: e.get("value") for e in app_env}
    assert env["CODAF_BUILD_VARIANT"] == "${var.build_variant}"
    assert env["CODAF_AUTH_PLUGIN_PATHS"] == "${var.auth_plugin_paths}"
    assert env["CODAF_ENABLE_OFFLINE_OAUTH"] == "${var.enable_offline_oauth}"
    assert env["CODAF_OAUTH_CLIENT_ID"] == "${var.oauth_client_id}"


def test_audit_scans_every_staged_non_doc_file_for_the_plugin_name(tmp_path: Path) -> None:
    """Review M3: anything synced to Marketplace (bar prose docs) must not ship the plugin name."""
    root = _copy_minimal_repo(tmp_path)
    (root / "README.md").write_text("Night Owl is an optional dev plugin.\n")
    assert audit_repo(root) == []  # prose docs may describe it
    (root / "skills").mkdir()
    (root / "skills" / "manifest.json").write_text('{"label": "Night Owl"}\n')
    errors = audit_repo(root)
    assert any("skills/manifest.json" in e for e in errors), errors


def test_audit_allows_secure_code_strings_only_in_the_secure_code_module(
    tmp_path: Path,
) -> None:
    """#136 / PartyFact §6, §19: the secure-code sign-in module is the one allowlisted home."""
    root = _copy_minimal_repo(tmp_path)
    auth = root / "backend" / "codaf" / "auth"
    auth.mkdir()
    (auth / "secure_code.py").write_text(
        'CLIENT_ID = "databricks-cli"\nSCOPES = "all-apis offline_access"\n'
    )
    assert audit_repo(root) == []


def test_audit_still_bans_secure_code_strings_outside_the_allowlisted_file(
    tmp_path: Path,
) -> None:
    """Neighbours, look-alike names and nested copies of secure_code.py are not allowlisted."""
    root = _copy_minimal_repo(tmp_path)
    leak = 'CLIENT_ID = "databricks-cli"\nSCOPES = "all-apis offline_access"\n'
    for rel in (
        "auth/broker.py",
        "auth/secure_code_helpers.py",
        "auth/Secure_Code.py",
        "terminal/auth/secure_code.py",
        "secure_code.py",
    ):
        path = root / "backend" / "codaf" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(leak)
    errors = audit_repo(root)
    for rel in (
        "auth/broker.py",
        "auth/secure_code_helpers.py",
        "auth/Secure_Code.py",
        "terminal/auth/secure_code.py",
        "secure_code.py",
    ):
        core_rel = f"backend/codaf/{rel}"
        assert any("all_apis" in e and e.endswith(core_rel) for e in errors), (rel, errors)
        assert any("databricks_cli" in e and e.endswith(core_rel) for e in errors), (rel, errors)


def test_secure_code_allowlist_does_not_exempt_other_core_bans(tmp_path: Path) -> None:
    """The allowlist covers only the two secure-code strings, never Night Owl or PAT minting."""
    root = _copy_minimal_repo(tmp_path)
    auth = root / "backend" / "codaf" / "auth"
    auth.mkdir()
    (auth / "secure_code.py").write_text(
        'CLIENT_ID = "databricks-cli"\nLABEL = "Night Owl"\nURL = "/api/2.0/token/create"\n'
    )
    errors = audit_repo(root)
    rel = "backend/codaf/auth/secure_code.py"
    assert any("night_owl" in e and e.endswith(rel) for e in errors), errors
    assert any("token_create_api" in e and e.endswith(rel) for e in errors), errors
    assert not any("databricks_cli" in e for e in errors), errors
