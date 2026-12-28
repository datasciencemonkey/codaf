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
    shutil.copy(REPO_ROOT / "pyproject.toml", root / "pyproject.toml")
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


def test_dab_wires_the_build_variant_with_its_default() -> None:
    import yaml

    dab = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text())
    variables = dab["variables"]
    assert variables["build_variant"]["default"] == "marketplace"
    app_env = dab["resources"]["apps"]["codaf_app"]["config"]["env"]
    env = {e["name"]: e.get("value") for e in app_env}
    assert env["CODAF_BUILD_VARIANT"] == "${var.build_variant}"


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


# --- #136 / PartyFact §11, §19: the terminal is OFF on every target ---

OFF_EVERYWHERE = {
    "enable_terminal": "CODAF_ENABLE_TERMINAL",
    # #348: the app-container terminal is parked behind its own flag (PR5 brings it back)
    "enable_local_terminal": "CODAF_ENABLE_LOCAL_TERMINAL",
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


def test_every_target_keeps_the_terminal_off() -> None:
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


def test_every_target_boots_with_the_terminal_off() -> None:
    """The env each target deploys, read by the real settings loader, keeps it off.

    Also forced to the dev build variant, where the terminal defaults ON when its env line is
    missing, so a dropped wiring line cannot hide behind the marketplace default.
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


def test_the_run_terminal_boots_on_in_dev_and_off_in_marketplace() -> None:
    """#348: the env each target deploys, read by the real settings loader."""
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
    booted = {t: load_settings({**_target_app_env(dab, t), **runtime}) for t in dab["targets"]}
    assert {t: s.enable_run_terminal for t, s in booted.items()} == {
        "dev": True, "marketplace": False
    }
    # #373: the edition: everything on dev, the validation app on Marketplace
    assert {t: s.developer_mode for t, s in booted.items()} == {"dev": True, "marketplace": False}


def _rewrite_dab(root: Path, mutate) -> None:
    import yaml

    dab_path = root / "databricks.yml"
    dab = yaml.safe_load(dab_path.read_text())
    mutate(dab)
    dab_path.write_text(yaml.safe_dump(dab, sort_keys=False))


def test_audit_fails_when_any_target_turns_the_terminal_on(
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
        "dev enable_terminal": (
            "enable_terminal",
            lambda d: d["targets"]["dev"]
            .setdefault("variables", {})
            .update(enable_terminal="true"),
        ),
        "new target enable_terminal": (
            "enable_terminal",
            lambda d: d["targets"].update(staging={"variables": {"enable_terminal": "TRUE"}}),
        ),
        "missing enable_terminal variable": (
            "enable_terminal",
            lambda d: d["variables"].pop("enable_terminal"),
        ),
    }
    for case, (var_name, mutate) in cases.items():
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any(var_name in e for e in errors), (case, errors)


def test_audit_fails_when_app_env_drops_or_hardcodes_the_off_flags(tmp_path: Path) -> None:
    """Without the env wiring the app falls back to code defaults (terminal on in dev)."""
    root = _copy_minimal_repo(tmp_path)
    original = (root / "databricks.yml").read_text()

    def _app_env(d: dict) -> list:
        return d["resources"]["apps"]["codaf_app"]["config"]["env"]

    def _drop_terminal(d: dict) -> None:
        env = _app_env(d)
        env[:] = [e for e in env if e["name"] != "CODAF_ENABLE_TERMINAL"]

    def _hardcode_terminal(d: dict) -> None:
        for e in _app_env(d):
            if e["name"] == "CODAF_ENABLE_TERMINAL":
                e["value"] = "true"

    for mutate in (_drop_terminal, _hardcode_terminal):
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any("CODAF_ENABLE_TERMINAL" in e for e in errors), (mutate.__name__, errors)


def test_audit_keeps_the_run_terminal_off_on_marketplace(tmp_path: Path) -> None:
    """#348: default false, false on the marketplace target, wired once, absent from app.yaml
    (a Marketplace listing boots from it)."""
    import yaml

    root = _copy_minimal_repo(tmp_path)
    original = (root / "databricks.yml").read_text()
    assert audit_repo(root) == []

    def _app_env(d: dict) -> list:
        return d["resources"]["apps"]["codaf_app"]["config"]["env"]

    def _drop_wiring(d: dict) -> None:
        _app_env(d)[:] = [e for e in _app_env(d) if e["name"] != "CODAF_ENABLE_RUN_TERMINAL"]

    cases = {
        "marketplace on": lambda d: d["targets"]["marketplace"]["variables"].update(
            enable_run_terminal="true"),
        "default on": lambda d: d["variables"]["enable_run_terminal"].update(default="true"),
        "wiring dropped": _drop_wiring,
    }
    for case, mutate in cases.items():
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any("enable_run_terminal" in e or "CODAF_ENABLE_RUN_TERMINAL" in e
                   for e in errors), (case, errors)
    (root / "databricks.yml").write_text(original)
    for env_name in ("CODAF_ENABLE_RUN_TERMINAL", "CODAF_ENABLE_LOCAL_TERMINAL"):
        app = yaml.safe_load((REPO_ROOT / "app.yaml").read_text())
        app["env"].append({"name": env_name, "value": "false"})
        (root / "app.yaml").write_text(yaml.safe_dump(app, sort_keys=False))
        errors = audit_repo(root)
        assert any(env_name in e and "app.yaml" in e for e in errors), (env_name, errors)


def test_audit_keeps_developer_mode_off_everywhere_but_dev(tmp_path: Path) -> None:
    """#373: default false, on only for the dev target, wired once, and "false" in app.yaml."""
    import yaml

    root = _copy_minimal_repo(tmp_path)
    original = (root / "databricks.yml").read_text()
    flag = "CODAF_DEVELOPER_MODE"

    def _app_env(d: dict) -> list:
        return d["resources"]["apps"]["codaf_app"]["config"]["env"]

    def _drop_wiring(d: dict) -> None:
        _app_env(d)[:] = [e for e in _app_env(d) if e["name"] != flag]

    for case, mutate in {
        "marketplace on": lambda d: d["targets"]["marketplace"]["variables"].update(
            developer_mode="true"),
        "marketplace unset": lambda d: d["targets"]["marketplace"]["variables"].pop(
            "developer_mode"),
        "another target on": lambda d: d["targets"].update(
            staging={"variables": {"developer_mode": "true"}}),
        "default on": lambda d: d["variables"]["developer_mode"].update(default="true"),
        "wiring dropped": _drop_wiring,
    }.items():
        (root / "databricks.yml").write_text(original)
        _rewrite_dab(root, mutate)
        errors = audit_repo(root)
        assert any("developer_mode" in e or flag in e for e in errors), (case, errors)
    (root / "databricks.yml").write_text(original)

    others = [
        e for e in yaml.safe_load((REPO_ROOT / "app.yaml").read_text())["env"] if e["name"] != flag
    ]
    for entries in ([], ["true"], ["false", "false"]):
        app = yaml.safe_load((REPO_ROOT / "app.yaml").read_text())
        app["env"] = others + [{"name": flag, "value": v} for v in entries]
        (root / "app.yaml").write_text(yaml.safe_dump(app, sort_keys=False))
        errors = audit_repo(root)
        assert any(flag in e and "app.yaml" in e for e in errors), (entries, errors)
    shutil.copy(REPO_ROOT / "app.yaml", root / "app.yaml")

    # A listing's manifest, once there is one, has no business naming the edition at all
    for name, text in (
        ("manifest.yaml", f"env:\n  - name: {flag}\n    value: 'true'\n"),
        ("Manifest.yml", "developer_mode: true\n"),
    ):
        (root / name).write_text("version: 1\nname: codaf\n")
        assert audit_repo(root) == []
        (root / name).write_text(text)
        errors = audit_repo(root)
        assert any(name in e and "developer mode" in e for e in errors), (name, errors)
        (root / name).unlink()


# --- #136 review fixes: no way to turn the flags back on that the audit cannot see ---


def test_audit_rejects_any_target_level_app_env_override(tmp_path: Path) -> None:
    """A target env list can replace the base one and silently drop both wiring lines."""
    root = _copy_minimal_repo(tmp_path)

    def _dev_env_without_wiring(d: dict) -> None:
        base = d["resources"]["apps"]["codaf_app"]["config"]["env"]
        kept = [e for e in base if e["name"] not in OFF_EVERYWHERE.values()]
        d["targets"]["dev"]["resources"] = {"apps": {"codaf_app": {"config": {"env": kept}}}}

    def _dev_env_turns_terminal_on(d: dict) -> None:
        env = [{"name": "CODAF_ENABLE_TERMINAL", "value": "true"}]
        d["targets"]["dev"]["resources"] = {"apps": {"codaf_app": {"config": {"env": env}}}}

    original = (root / "databricks.yml").read_text()
    for mutate in (_dev_env_without_wiring, _dev_env_turns_terminal_on):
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
    """Outside the marketplace variant, the terminal defaults ON when its env is unset."""
    root = _copy_minimal_repo(tmp_path)
    app = root / "app.yaml"
    app.write_text(app.read_text().replace("value: marketplace", "value: dev"))
    errors = audit_repo(root)
    assert any("CODAF_BUILD_VARIANT" in e and "app.yaml" in e for e in errors), errors
    (root / "app.yml").write_text("env: []\n")  # #195: Databricks Apps reads either name
    assert any("app.yml" in e for e in audit_repo(root))


def test_audit_requires_the_health_check_in_app_yaml(tmp_path: Path) -> None:
    """#448: without it Databricks replaces a working app with one that never started."""
    import yaml

    root = _copy_minimal_repo(tmp_path)
    original = yaml.safe_load((root / "app.yaml").read_text())
    assert not [e for e in audit_repo(root) if "health_check" in e]
    good = {"path": "/api/health", "timeout_seconds": 300}
    for bad in (
        None,
        "/api/health",
        {**good, "path": "/api/health/ready"},
        {**good, "timeout_seconds": 60},
        {**good, "timeout_seconds": "300"},
        {"path": "/api/health"},
        {**good, "timeout": 300},
    ):
        app = {k: v for k, v in original.items() if k != "health_check"}
        if bad is not None:
            app["health_check"] = bad
        (root / "app.yaml").write_text(yaml.safe_dump(app, sort_keys=False))
        assert any("health_check" in e and "app.yaml" in e for e in audit_repo(root)), bad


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


def test_audit_requires_the_agent_bricks_packages_as_runtime_dependencies(tmp_path: Path) -> None:
    """#257: Marketplace runs the Agent Bricks main agent, so its packages ship as runtime deps."""
    root = _copy_minimal_repo(tmp_path)
    pyproject = root / "pyproject.toml"
    text = pyproject.read_text()
    line = next(ln for ln in text.splitlines() if ln.strip().startswith('"databricks-agentbricks'))
    pyproject.write_text(text.replace(line + "\n", "").replace('dev = [\n', f"dev = [\n{line}\n"))
    assert any("databricks-agentbricks" in e for e in audit_repo(root))
    # A marker that skips the Apps runtime (Linux, Python 3.11) is not a runtime dependency
    pyproject.write_text(text.replace(line, line.replace('",', '; sys_platform == \'win32\'",')))
    assert any("databricks-agentbricks" in e for e in audit_repo(root))
    pyproject.unlink()
    assert "Missing root pyproject.toml" in audit_repo(root)


def test_audit_requires_the_project_readme_in_the_marketplace_sync(tmp_path: Path) -> None:
    """#257: building the project needs [project].readme, so the Marketplace target syncs it."""
    root = _copy_minimal_repo(tmp_path)
    pyproject = root / "pyproject.toml"
    text = pyproject.read_text()
    pyproject.write_text(text.replace('readme = "README.md"', 'readme = "AGENTS.md"'))
    assert any("readme" in e and "AGENTS.md" in e for e in audit_repo(root))


# --- #195 / PartyFact §11, §20 item 5: the release tag tree, read with `git ls-tree -r <ref>` ---

_GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def _git(root: Path, *args: str) -> str:
    import os
    import subprocess

    env = {**os.environ, **_GIT_ENV}
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout


def _commit_all(root: Path, message: str = "c") -> str:
    _git(root, "add", "-A", "-f")
    _git(root, "commit", "-q", "--no-gpg-sign", "-m", message)
    return _git(root, "rev-parse", "HEAD").strip()


def _tag_tree_repo(tmp_path: Path) -> Path:
    """A git repo shaped like a release tree: runtime code plus the data zones it carries."""
    root = _copy_minimal_repo(tmp_path)
    _git(root, "init", "-q", "-b", "main")
    # Data zones legitimately name the removed plugin, the secure-code strings, PAT minting
    # and the internal proxy hosts (they document or test the bans), and skills ship icons.
    banned_prose = (
        "Night Owl was removed. The databricks-cli client asks for all-apis.\n"
        "Never call /api/2.0/token/create. Never commit pypi-proxy.cloud.databricks.com.\n"
    )
    for rel in (
        "docs/notes.md",
        "tests/test_x.py",
        "project-knowhow/night-owl.md",
        "scripts/spike.py",
        "AGENTS.md",
    ):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(banned_prose)
    # Vendored skills document the public CLI client (and may mention the removed plugin)
    skill = root / "skills" / "databricks" / "x"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("Night Owl is gone. Log in with databricks-cli (all-apis).\n")
    (skill / "run.py").write_text('CLIENT, SCOPES = "databricks-cli", "all-apis"\n')
    (root / "skills" / "databricks" / "x" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff")
    _commit_all(root)
    return root


def test_tag_tree_audit_treats_docs_tests_skills_knowhow_and_scripts_as_data(
    tmp_path: Path,
) -> None:
    from scripts.audit_marketplace_build import audit_git_ref

    root = _tag_tree_repo(tmp_path)
    assert audit_git_ref(root, "HEAD") == []
    # #373: the manifest rule holds for the tree a listing ships too
    (root / "manifest.yaml").write_text("CODAF_DEVELOPER_MODE: 'true'\n")
    _commit_all(root)
    assert any("manifest.yaml" in e for e in audit_git_ref(root, "HEAD"))


def test_tag_tree_audit_reads_the_ref_not_the_working_tree(tmp_path: Path) -> None:
    """A banned string committed in backend/codaf fails at the ref even after it leaves disk."""
    from scripts.audit_marketplace_build import audit_git_ref, main

    root = _tag_tree_repo(tmp_path)
    leak = root / "backend" / "codaf" / "leak.py"
    leak.write_text("LABEL = 'Night Owl'\n")
    bad = _commit_all(root)
    leak.unlink()  # gone from disk, still in the commit
    errors = audit_git_ref(root, bad)
    assert any("night_owl" in e and e.endswith("backend/codaf/leak.py") for e in errors), errors
    assert main(["--git-ref", "HEAD", str(root)]) == 1
    assert main(["--git-ref", "HEAD~1", str(root)]) == 0


def test_tag_tree_audit_keeps_the_strict_rules_on_runtime_code(tmp_path: Path) -> None:
    from scripts.audit_marketplace_build import audit_git_ref

    root = _tag_tree_repo(tmp_path)
    auth = root / "backend" / "codaf" / "auth"
    auth.mkdir()
    (auth / "secure_code.py").write_text('CLIENT = "databricks-cli"\nSCOPES = "all-apis"\n')
    (auth / "broker.py").write_text('SCOPES = "all-apis"\n')
    spa = root / "frontend" / "src"
    spa.mkdir(parents=True)
    (spa / "Knob.tsx").write_text("export const L = 'night-owl';\n")
    (spa / "Knob.test.tsx").write_text("const L = 'night-owl';\n")
    (spa / "client.fake.ts").write_text("const S = ['all-apis'];\n")  # a test double
    (spa / "scopes.ts").write_text("export const S = 'all-apis';\n")
    dist = root / "frontend" / "dist"
    dist.mkdir()
    (dist / "index.js").write_text("const L='NightOwl';\n")
    (dist / "mint.js").write_text("fetch('/api/2.0/token/create')\n")
    # A NUL byte does not make a text file binary (JS allows one in a comment)
    (dist / "nul.js").write_bytes(b"/*\x00*/const u='https://pypi-proxy.cloud.databricks.com'\n")
    (dist / "notes.md").write_text("Night Owl\n")
    (root / "shared").mkdir()
    (root / "shared" / "catalog.json").write_text('{"u": "https://npm-proxy.cloud.databricks.com"}')
    (root / "shared" / "rot.py").write_text("pat_rotator()\n")
    # skills/ ships and is loaded at runtime: hosts and Night Owl code are still banned there
    (root / "skills" / "codaf").mkdir()
    (root / "skills" / "codaf" / "SKILL.md").write_text(
        "https://fevm-serverless-abc123.cloud.databricks.com\n"
    )
    (root / "skills" / "codaf" / "tool.py").write_text("NAME = 'night_owl'\n")
    (root / "skills" / "codaf" / "mint.py").write_text("URL = '/api/2.0/token/create'\n")
    (dist / "evil.js.png").write_text("const L='Night Owl';\n")  # a text file named like an image
    (dist / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n Night Owl")  # a real PNG is skipped
    app = root / "app.yaml"
    app.write_text(app.read_text().replace("value: marketplace", "value: dev"))
    (root / "App.yml").write_text("env: []\n")  # Databricks Apps reads app.yml too
    _commit_all(root)

    errors = audit_git_ref(root, "HEAD")
    for needle in (
        "backend/codaf/auth/broker.py",
        "frontend/src/Knob.tsx",
        "frontend/src/scopes.ts",
        "frontend/dist/index.js",
        "frontend/dist/mint.js",
        "frontend/dist/nul.js",
        "frontend/dist/notes.md",
        "shared/catalog.json",
        "shared/rot.py",
        "skills/codaf/SKILL.md",
        "skills/codaf/tool.py",
        "skills/codaf/mint.py",
        "frontend/dist/evil.js.png",
        "CODAF_BUILD_VARIANT",
        "App.yml",
    ):
        assert any(needle in e for e in errors), (needle, errors)
    for allowed in (
        "secure_code.py", "Knob.test.tsx", "client.fake.ts", "skills/databricks", "logo.png"
    ):
        assert not any(allowed in e for e in errors), (allowed, errors)


def test_tag_tree_audit_scans_every_zone_for_credentials(tmp_path: Path) -> None:
    from scripts.audit_marketplace_build import audit_git_ref

    root = _tag_tree_repo(tmp_path)
    fake_pat = "dapi" + "0123456789abcdef" * 2
    (root / "tests" / "fixture.txt").write_text(f"token = {fake_pat}\n")
    (root / "skills" / "databricks" / "x" / "key.md").write_text(
        "-----BEGIN " + "RSA PRIVATE KEY-----\n"
    )
    _commit_all(root)
    errors = audit_git_ref(root, "HEAD")
    assert any("tests/fixture.txt" in e and "databricks_pat" in e for e in errors), errors
    assert any("skills/databricks/x/key.md" in e and "private_key" in e for e in errors), errors
    assert not any(fake_pat in e for e in errors)  # the audit never echoes the value


def test_tag_tree_audit_rejects_content_it_cannot_read(tmp_path: Path) -> None:
    """Symlinks, submodules, LFS pointers and non-UTF-8 core files hide what ships."""
    from scripts.audit_marketplace_build import audit_git_ref

    root = _tag_tree_repo(tmp_path)
    core = root / "backend" / "codaf"
    (core / "alias.py").symlink_to(root / "docs" / "notes.md")
    (core / "wide.py").write_bytes("LABEL = 'Night Owl'\n".encode("utf-16"))
    (root / "skills" / "big.bin").write_text(
        "version https://git-lfs.github.com/spec/v1\noid sha256:" + "0" * 64 + "\nsize 1\n"
    )
    _commit_all(root)
    sub_sha = _git(root, "rev-parse", "HEAD").strip()
    _git(root, "update-index", "--add", "--cacheinfo", f"160000,{sub_sha},vendor/sub")
    _git(root, "commit", "-q", "--no-gpg-sign", "-m", "sub")

    errors = audit_git_ref(root, "HEAD")
    for needle in ("backend/codaf/alias.py", "backend/codaf/wide.py", "skills/big.bin",
                   "vendor/sub"):
        assert any(needle in e for e in errors), (needle, errors)


def test_tag_tree_audit_refuses_unknown_or_option_like_refs(tmp_path: Path) -> None:
    from scripts.audit_marketplace_build import audit_git_ref

    root = _tag_tree_repo(tmp_path)
    for ref in ("no-such-ref", "--output=/tmp/x"):
        errors = audit_git_ref(root, ref)
        assert len(errors) == 1 and "git ref" in errors[0], (ref, errors)


def test_audit_pins_the_v1_user_api_scopes(tmp_path: Path) -> None:
    """#195 / PartyFact §11: adding a scope later forces re-consent and a Marketplace re-review."""
    root = _copy_minimal_repo(tmp_path)
    original = (root / "databricks.yml").read_text()
    assert audit_repo(root) == []

    def _scopes(d: dict) -> list:
        return d["resources"]["apps"]["codaf_app"]["user_api_scopes"]

    _rewrite_dab(root, lambda d: _scopes(d).append("unity-catalog"))
    assert any("user_api_scopes" in e for e in audit_repo(root))
    (root / "databricks.yml").write_text(original)
    _rewrite_dab(root, lambda d: _scopes(d).remove("sandbox"))
    assert any("user_api_scopes" in e for e in audit_repo(root))
