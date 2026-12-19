"""TDD tests for Marketplace build exclusion audit and public-registry lockfile rewriter."""

from __future__ import annotations

import shutil
from pathlib import Path

from scripts.audit_marketplace_build import audit_repo
from scripts.rewrite_lockfiles import rewrite_lockfiles

REPO_ROOT = Path(__file__).resolve().parents[1]


def _copy_minimal_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "backend" / "codaf").mkdir(parents=True)
    (root / "backend" / "codaf" / "__init__.py").write_text('__version__ = "0.1.0"\n')
    (root / "frontend").mkdir(parents=True)
    shutil.copy(REPO_ROOT / "databricks.yml", root / "databricks.yml")
    shutil.copy(REPO_ROOT / "app.yaml", root / "app.yaml")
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
    # `rotate_pat` is the ban's other spelling and reports under the same label, so the
    # assertion below names its own file.
    (root / "backend" / "codaf" / "leak_rotate.py").write_text("rotate_pat()\n")
    errors = audit_repo(root)
    assert any("night_owl" in e for e in errors)
    assert any("pat_rotator" in e for e in errors)
    assert any("pat_rotator" in e and e.endswith("backend/codaf/leak_rotate.py") for e in errors)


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
    """Night Owl is removed (#160); every spelling of its name in core is a leak."""
    root = _copy_minimal_repo(tmp_path)
    for i, spelling in enumerate(("NightOwl", "night-owl", "Night Owl", "NIGHT_OWL")):
        (root / "backend" / "codaf" / f"leak{i}.py").write_text(f"LABEL = '{spelling}'\n")
    errors = audit_repo(root)
    leaked = [e for e in errors if "night_owl" in e]
    assert len(leaked) == 4, errors


def test_audit_scans_shipped_frontend_source_but_not_its_tests(tmp_path: Path) -> None:
    """frontend/dist ships to Marketplace, so frontend/src must not name Night Owl either."""
    root = _copy_minimal_repo(tmp_path)
    src = root / "frontend" / "src" / "terminal"
    src.mkdir(parents=True)
    (src / "Knob.test.tsx").write_text("const label = 'Night Owl';\n")
    assert audit_repo(root) == []
    (src / "Knob.tsx").write_text("export const L = 'Night Owl';\n")
    errors = audit_repo(root)
    assert any("frontend/src/terminal/Knob.tsx" in e for e in errors)


def test_audit_pins_the_marketplace_build_variant(tmp_path: Path) -> None:
    root = _copy_minimal_repo(tmp_path)
    dab = root / "databricks.yml"
    original = dab.read_text()
    assert audit_repo(root) == []
    dab.write_text(original.replace('build_variant: "marketplace"', 'build_variant: "dev"'))
    assert any("build_variant" in e for e in audit_repo(root))


def test_dab_wires_the_opt_in_knobs_with_unchanged_defaults() -> None:
    import yaml

    dab = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text())
    variables = dab["variables"]
    assert variables["build_variant"]["default"] == "marketplace"
    assert variables["enable_offline_oauth"]["default"] == "false"
    assert variables["oauth_client_id"]["default"] == "unconfigured"
    app_env = dab["resources"]["apps"]["codaf_app"]["config"]["env"]
    env = {e["name"]: e.get("value") for e in app_env}
    assert env["CODAF_BUILD_VARIANT"] == "${var.build_variant}"
    assert env["CODAF_ENABLE_OFFLINE_OAUTH"] == "${var.enable_offline_oauth}"
    assert env["CODAF_OAUTH_CLIENT_ID"] == "${var.oauth_client_id}"


def test_audit_scans_every_staged_non_doc_file_for_night_owl(tmp_path: Path) -> None:
    """Review M3: anything synced to Marketplace (bar prose docs) must not name Night Owl."""
    root = _copy_minimal_repo(tmp_path)
    (root / "README.md").write_text("Night Owl was removed.\n")
    assert audit_repo(root) == []  # prose docs may mention it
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


# --- #136 / PartyFact §11, §12, §19: terminal, in_app and passkey are OFF on every target ---

OFF_EVERYWHERE = {
    "enable_terminal": "CODAF_ENABLE_TERMINAL",
    "enable_in_app": "CODAF_ENABLE_IN_APP",
    "require_passkey": "CODAF_REQUIRE_WEBAUTHN",
}


def _effective_vars(dab: dict, target: str) -> dict[str, str]:
    values = {name: str(spec.get("default")) for name, spec in dab["variables"].items()}
    overrides = (dab["targets"][target] or {}).get("variables") or {}
    values.update({name: str(value) for name, value in overrides.items()})
    return values


def _target_app_env(dab: dict, target: str) -> dict[str, str]:
    """Resolve the app env a target deploys, with stand-ins for workspace placeholders."""
    import re

    values = _effective_vars(dab, target)
    base_env = dab["resources"]["apps"]["codaf_app"]["config"]["env"]
    target_app = ((dab["targets"][target] or {}).get("resources") or {}).get("apps", {})
    target_env = ((target_app.get("codaf_app") or {}).get("config") or {}).get("env")
    env: dict[str, str] = {}
    for item in target_env if target_env is not None else base_env:
        if "value" not in item:
            continue  # value_from secrets resolve at runtime
        resolved = re.sub(r"\$\{var\.(\w+)\}", lambda m: values[m.group(1)], str(item["value"]))
        env[item["name"]] = (
            resolved.replace("${workspace.current_user.id}", "4242")
            .replace("${workspace.current_user.userName}", "owner@example.com")
            .replace("${workspace.current_user.domain_friendly_name}", "owner")
        )
    return env


def test_every_target_keeps_terminal_in_app_and_passkey_off() -> None:
    import yaml

    dab = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text())
    assert dab["targets"]
    app_env = {
        e["name"]: e.get("value") for e in dab["resources"]["apps"]["codaf_app"]["config"]["env"]
    }
    for var_name, env_name in OFF_EVERYWHERE.items():
        assert dab["variables"][var_name]["default"] == "false", var_name
        assert app_env[env_name] == f"${{var.{var_name}}}", env_name
        for target in dab["targets"]:
            assert _effective_vars(dab, target)[var_name] == "false", (target, var_name)


def test_every_target_boots_with_terminal_in_app_and_passkey_off() -> None:
    """The env each target deploys, read by the real settings loader, keeps all three off.

    Also forced to the dev build variant, where terminal and in_app default ON when their
    env line is missing, so a dropped wiring line cannot hide behind the marketplace default.
    """
    import yaml

    from codaf.config import load_settings

    dab = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text())
    runtime = {
        "DATABRICKS_APP_NAME": "codaf",
        "DATABRICKS_APP_PORT": "8000",
        "DATABRICKS_APP_URL": "https://codaf-1234567890123456.aws.databricksapps.com",
        "DATABRICKS_HOST": "https://ws.cloud.databricks.com",
        "DATABRICKS_WORKSPACE_ID": "1234567890123456",
    }
    for target in dab["targets"]:
        for variant in (None, "dev"):
            env = {**_target_app_env(dab, target), **runtime}
            if variant:
                env["CODAF_BUILD_VARIANT"] = variant
            settings = load_settings(env)
            assert settings.enable_terminal is False, (target, variant)
            assert settings.enable_in_app is False, (target, variant)
            assert settings.require_webauthn is False, (target, variant)


def _rewrite_dab(root: Path, mutate) -> None:
    import yaml

    dab_path = root / "databricks.yml"
    dab = yaml.safe_load(dab_path.read_text())
    mutate(dab)
    dab_path.write_text(yaml.safe_dump(dab, sort_keys=False))


def test_audit_fails_when_any_target_turns_terminal_in_app_or_passkey_on(
    tmp_path: Path,
) -> None:
    root = _copy_minimal_repo(tmp_path)
    original = (root / "databricks.yml").read_text()
    assert audit_repo(root) == []

    cases = {
        "default enable_terminal": (
            "enable_terminal",
            lambda d: d["variables"]["enable_terminal"].update(default="true"),
        ),
        "dev enable_in_app": (
            "enable_in_app",
            lambda d: d["targets"]["dev"].setdefault("variables", {}).update(enable_in_app="true"),
        ),
        "marketplace require_passkey": (
            "require_passkey",
            lambda d: d["targets"]["marketplace"]["variables"].update(require_passkey="true"),
        ),
        "new target enable_terminal": (
            "enable_terminal",
            lambda d: d["targets"].update(staging={"variables": {"enable_terminal": "TRUE"}}),
        ),
        "missing enable_in_app variable": (
            "enable_in_app",
            lambda d: d["variables"].pop("enable_in_app"),
        ),
    }
    for case, (var_name, mutate) in cases.items():
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any(var_name in e for e in errors), (case, errors)


def test_audit_fails_when_app_env_drops_or_hardcodes_the_off_flags(tmp_path: Path) -> None:
    """Without the env wiring the app falls back to code defaults (passkey on, in_app on in dev)."""
    root = _copy_minimal_repo(tmp_path)
    original = (root / "databricks.yml").read_text()

    def _app_env(d: dict) -> list:
        return d["resources"]["apps"]["codaf_app"]["config"]["env"]

    def _drop_in_app(d: dict) -> None:
        env = _app_env(d)
        env[:] = [e for e in env if e["name"] != "CODAF_ENABLE_IN_APP"]

    def _hardcode_terminal(d: dict) -> None:
        for e in _app_env(d):
            if e["name"] == "CODAF_ENABLE_TERMINAL":
                e["value"] = "true"

    for env_name, mutate in (
        ("CODAF_ENABLE_IN_APP", _drop_in_app),
        ("CODAF_ENABLE_TERMINAL", _hardcode_terminal),
    ):
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any(env_name in e for e in errors), (env_name, errors)


# --- #136 review fixes: no way to turn the flags back on that the audit cannot see ---


def test_audit_rejects_any_target_level_app_env_override(tmp_path: Path) -> None:
    """A target env list can replace the base one and silently drop all three wiring lines."""
    root = _copy_minimal_repo(tmp_path)

    def _dev_env_without_wiring(d: dict) -> None:
        base = d["resources"]["apps"]["codaf_app"]["config"]["env"]
        kept = [e for e in base if e["name"] not in OFF_EVERYWHERE.values()]
        d["targets"]["dev"]["resources"] = {"apps": {"codaf_app": {"config": {"env": kept}}}}

    def _dev_env_turns_passkey_on(d: dict) -> None:
        env = [{"name": "CODAF_REQUIRE_WEBAUTHN", "value": "true"}]
        d["targets"]["dev"]["resources"] = {"apps": {"codaf_app": {"config": {"env": env}}}}

    original = (root / "databricks.yml").read_text()
    for mutate in (_dev_env_without_wiring, _dev_env_turns_passkey_on):
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any("targets.dev.resources.apps.codaf_app" in e for e in errors), errors


def test_audit_requires_each_wiring_line_exactly_once(tmp_path: Path) -> None:
    root = _copy_minimal_repo(tmp_path)

    def _duplicate_terminal(d: dict) -> None:
        env = d["resources"]["apps"]["codaf_app"]["config"]["env"]
        env.insert(0, {"name": "CODAF_ENABLE_TERMINAL", "value": "true"})

    _rewrite_dab(root, _duplicate_terminal)
    errors = audit_repo(root)
    assert any("CODAF_ENABLE_TERMINAL" in e for e in errors), errors


def test_audit_rejects_bundle_include(tmp_path: Path) -> None:
    """`include:` merges other YAML files the audit does not read."""
    root = _copy_minimal_repo(tmp_path)
    _rewrite_dab(root, lambda d: d.update(include=["targets/*.yml"]))
    errors = audit_repo(root)
    assert any("include" in e for e in errors), errors


def test_audit_fails_when_app_yaml_turns_a_flag_on(tmp_path: Path) -> None:
    """A Marketplace listing boots from app.yaml, which no DAB target variable reaches."""
    import yaml

    root = _copy_minimal_repo(tmp_path)
    original = (root / "app.yaml").read_text()
    for env_name in OFF_EVERYWHERE.values():
        app = yaml.safe_load(original)
        app["env"].append({"name": env_name, "value": "true"})
        (root / "app.yaml").write_text(yaml.safe_dump(app, sort_keys=False))
        errors = audit_repo(root)
        assert any(env_name in e and "app.yaml" in e for e in errors), (env_name, errors)


def test_audit_bans_secure_code_strings_in_non_python_core_files(tmp_path: Path) -> None:
    root = _copy_minimal_repo(tmp_path)
    auth = root / "backend" / "codaf" / "auth"
    auth.mkdir()
    (auth / "secure_code.txt").write_text("all-apis\n")
    (auth / "broker.pyi").write_text('CLIENT: str = "databricks-cli"\n')
    (root / "backend" / "codaf" / "defaults.json").write_text('{"client": "databricks-cli"}\n')
    errors = audit_repo(root)
    for rel, label in (
        ("backend/codaf/auth/secure_code.txt", "all_apis"),
        ("backend/codaf/auth/broker.pyi", "databricks_cli"),
        ("backend/codaf/defaults.json", "databricks_cli"),
    ):
        assert any(label in e and e.endswith(rel) for e in errors), (rel, errors)


def test_audit_rejects_symlinks_in_core(tmp_path: Path) -> None:
    """The allowlist is keyed on a path, so that path must be a real file."""
    root = _copy_minimal_repo(tmp_path)
    auth = root / "backend" / "codaf" / "auth"
    auth.mkdir()
    (root / "elsewhere.py").write_text('SCOPES = "all-apis"\n')
    (auth / "secure_code.py").symlink_to(root / "elsewhere.py")
    errors = audit_repo(root)
    assert any("symlink" in e and "secure_code.py" in e for e in errors), errors


def test_audit_pins_app_yaml_to_the_marketplace_build_variant(tmp_path: Path) -> None:
    """Outside the marketplace variant, terminal and in_app default ON when their env is unset."""
    root = _copy_minimal_repo(tmp_path)
    app = root / "app.yaml"
    app.write_text(app.read_text().replace("value: marketplace", "value: dev"))
    errors = audit_repo(root)
    assert any("CODAF_BUILD_VARIANT" in e and "app.yaml" in e for e in errors), errors


def test_audit_rejects_target_level_app_config_without_env(tmp_path: Path) -> None:
    """If a target's config map replaced the base one, the env wiring would vanish with it."""
    root = _copy_minimal_repo(tmp_path)
    _rewrite_dab(
        root,
        lambda d: d["targets"]["dev"].update(
            resources={"apps": {"codaf_app": {"config": {"command": ["python", "-m", "x"]}}}}
        ),
    )
    errors = audit_repo(root)
    assert any("targets.dev.resources.apps.codaf_app" in e for e in errors), errors


# --- #145: pf-guard's self-protection covers the deployed app source path ---


def test_dab_wires_the_app_source_path_once_to_the_bundle_file_path() -> None:
    import yaml

    dab = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text())
    assert dab["variables"]["app_source_path"]["default"] == "${workspace.file_path}"
    env = dab["resources"]["apps"]["codaf_app"]["config"]["env"]
    wired = [e for e in env if e["name"] == "CODAF_APP_SOURCE_PATH"]
    assert wired == [{"name": "CODAF_APP_SOURCE_PATH", "value": "${var.app_source_path}"}]
    for target in dab["targets"]:
        assert "app_source_path" not in ((dab["targets"][target] or {}).get("variables") or {})


def test_audit_requires_the_app_source_path_wired_exactly_once(tmp_path: Path) -> None:
    root = _copy_minimal_repo(tmp_path)
    original = (root / "databricks.yml").read_text()

    def _env(d: dict) -> list:
        return d["resources"]["apps"]["codaf_app"]["config"]["env"]

    def _drop(d: dict) -> None:
        _env(d)[:] = [e for e in _env(d) if e["name"] != "CODAF_APP_SOURCE_PATH"]

    def _duplicate(d: dict) -> None:
        _env(d).insert(0, {"name": "CODAF_APP_SOURCE_PATH", "value": "/Workspace/x"})

    def _hardcode(d: dict) -> None:
        for e in _env(d):
            if e["name"] == "CODAF_APP_SOURCE_PATH":
                e["value"] = "/Workspace/Shared/elsewhere"

    def _no_variable(d: dict) -> None:
        d["variables"].pop("app_source_path")

    for mutate in (_drop, _duplicate, _hardcode, _no_variable):
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any("CODAF_APP_SOURCE_PATH" in e or "app_source_path" in e for e in errors), (
            mutate.__name__,
            errors,
        )


def test_audit_keeps_the_orchestrator_main_agent_on_marketplace(tmp_path: Path) -> None:
    """#182: CODAF_MAIN_AGENT is wired once; Marketplace (DAB and app.yaml) stays orchestrator."""
    root = _copy_minimal_repo(tmp_path)
    original = (root / "databricks.yml").read_text()
    original_app_yaml = (root / "app.yaml").read_text()

    def _env(d: dict) -> list:
        return d["resources"]["apps"]["codaf_app"]["config"]["env"]

    def _marketplace_agentbricks(d: dict) -> None:
        d["targets"]["marketplace"]["variables"]["main_agent"] = "agentbricks"

    def _default_agentbricks(d: dict) -> None:
        d["variables"]["main_agent"]["default"] = "agentbricks"

    def _unknown_on_dev(d: dict) -> None:
        d["targets"]["dev"].setdefault("variables", {})["main_agent"] = "langgraph"

    def _drop(d: dict) -> None:
        _env(d)[:] = [e for e in _env(d) if e["name"] != "CODAF_MAIN_AGENT"]

    def _duplicate(d: dict) -> None:
        _env(d).insert(0, {"name": "CODAF_MAIN_AGENT", "value": "agentbricks"})

    for mutate in (_marketplace_agentbricks, _default_agentbricks, _unknown_on_dev, _drop,
                   _duplicate):
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any("main_agent" in e or "CODAF_MAIN_AGENT" in e for e in errors), (
            mutate.__name__,
            errors,
        )

    (root / "databricks.yml").write_text(original)
    assert audit_repo(root) == []
    (root / "app.yaml").write_text(
        original_app_yaml + "  - name: CODAF_MAIN_AGENT\n    value: agentbricks\n"
    )
    assert any("CODAF_MAIN_AGENT" in e for e in audit_repo(root))
