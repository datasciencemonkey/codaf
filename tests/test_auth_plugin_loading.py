"""TDD: `codaf.auth_plugins` discovery (#122).

Installed distributions register through the entry point group. A dev deploy can also point
`CODAF_AUTH_PLUGIN_PATHS` at an unpacked plugin project: core then reads that project's own
`[project.entry-points."codaf.auth_plugins"]` table, so the plugin's pyproject stays the single
source of truth. Marketplace builds never load any plugin.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from codaf.api import registry
from codaf.config import load_settings

REPO = Path(__file__).resolve().parent.parent
PLUGIN_PROJECT = REPO / "extras" / "codaf_night_owl"


def _write_plugin(root: Path, *, module: str, body: str, ep: str = "demo") -> Path:
    proj = root / module
    pkg = proj / module
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "plugin.py").write_text(body)
    (proj / "pyproject.toml").write_text(
        "[project]\nname = 'x'\nversion = '0'\n\n"
        '[project.entry-points."codaf.auth_plugins"]\n'
        f'{ep} = "{module}.plugin:Plugin"\n'
    )
    return proj


@pytest.fixture(autouse=True)
def _no_installed_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "entry_points", lambda group: [])


def test_marketplace_never_loads_plugins(tmp_path: Path) -> None:
    proj = _write_plugin(tmp_path, module="mp_plug", body="class Plugin:\n    name = 'mp'\n")
    assert registry.load_auth_plugins("marketplace", plugin_paths=(str(proj),)) == []


def test_plugin_path_reads_the_projects_own_entry_point_table(tmp_path: Path) -> None:
    proj = _write_plugin(tmp_path, module="path_plug", body="class Plugin:\n    name = 'p'\n")
    loaded = registry.load_auth_plugins("dev", plugin_paths=(str(proj),))
    assert [(n, type(p).__name__) for n, p in loaded] == [("demo", "Plugin")]
    assert str(proj) in sys.path
    assert sys.path.index(str(proj)) > 0  # appended: cannot shadow stdlib/site-packages


def test_installed_entry_points_win_over_a_duplicate_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Installed:
        name = "installed"

    ep = SimpleNamespace(name="demo", load=lambda: Installed)
    monkeypatch.setattr(registry, "entry_points", lambda group: [ep])
    proj = _write_plugin(tmp_path, module="dup_plug", body="class Plugin:\n    name = 'p'\n")
    loaded = registry.load_auth_plugins("dev", plugin_paths=(str(proj),))
    assert [(n, type(p).__name__) for n, p in loaded] == [("demo", "Installed")]


def test_a_broken_plugin_is_skipped_not_fatal(tmp_path: Path) -> None:
    proj = _write_plugin(tmp_path, module="bad_plug", body="raise RuntimeError('boom')\n")
    missing = tmp_path / "nowhere"
    assert registry.load_auth_plugins("dev", plugin_paths=(str(proj), str(missing))) == []


def test_the_repo_plugin_project_loads_by_path() -> None:
    loaded = registry.load_auth_plugins("dev", plugin_paths=(str(PLUGIN_PROJECT),))
    assert [n for n, _ in loaded] == ["night-owl"]


def test_settings_parse_plugin_paths_and_treat_none_as_empty() -> None:
    base = {"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "o"}
    assert load_settings(base).auth_plugin_paths == ()
    assert load_settings({**base, "CODAF_AUTH_PLUGIN_PATHS": "none"}).auth_plugin_paths == ()
    got = load_settings({**base, "CODAF_AUTH_PLUGIN_PATHS": "extras/a, extras/b"})
    assert got.auth_plugin_paths == ("extras/a", "extras/b")


def test_unconfigured_oauth_client_id_is_treated_as_absent() -> None:
    base = {"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "o"}
    cfg = load_settings({**base, "CODAF_OAUTH_CLIENT_ID": "unconfigured"})
    assert cfg.oauth_client_id is None and cfg.enable_offline_oauth is False
