"""Auto-router discovery for backend/codaf/api/*.py and optional codaf.auth_plugins."""

from __future__ import annotations

import importlib
import logging
import pkgutil
import sys
import tomllib
from collections.abc import Iterable
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI

import codaf.api as api_pkg

EXCLUDED_MODULES = frozenset({"registry", "path_a_app", "__init__"})
AUTH_PLUGIN_GROUP = "codaf.auth_plugins"

logger = logging.getLogger(__name__)


def discover_builtin_routers() -> list[tuple[str, APIRouter]]:
    """Discover every APIRouter exported as `router` in codaf.api.* modules."""
    found: list[tuple[str, APIRouter]] = []
    for mod_info in sorted(pkgutil.iter_modules(api_pkg.__path__), key=lambda m: m.name):
        if mod_info.name in EXCLUDED_MODULES or mod_info.name.startswith("_"):
            continue
        mod = importlib.import_module(f"codaf.api.{mod_info.name}")
        router = getattr(mod, "router", None)
        if isinstance(router, APIRouter):
            found.append((mod_info.name, router))
    return found


def _instantiate(factory: Any) -> Any:
    return factory() if callable(factory) else factory


def _path_entry_points(project_dir: Path) -> list[tuple[str, str]]:
    """`(name, "module:attr")` pairs from a plugin project's own pyproject entry-point table."""
    data = tomllib.loads((project_dir / "pyproject.toml").read_text(encoding="utf-8"))
    table = ((data.get("project") or {}).get("entry-points") or {}).get(AUTH_PLUGIN_GROUP) or {}
    return [(str(k), str(v)) for k, v in table.items()]


def _load_target(target: str) -> Any:
    module_name, _, attr = target.partition(":")
    obj: Any = importlib.import_module(module_name.strip())
    for part in attr.strip().split(".") if attr.strip() else ():
        obj = getattr(obj, part)
    return obj


def load_auth_plugins(
    build_variant: str, *, plugin_paths: Iterable[str] = ()
) -> list[tuple[str, Any]]:
    """Instantiate optional auth plugins (never in marketplace builds).

    Installed distributions register via the `codaf.auth_plugins` entry point group. A dev
    deploy may also list unpacked plugin projects in `CODAF_AUTH_PLUGIN_PATHS`; their own
    pyproject entry-point table is read so it stays the single registration source. A plugin
    that fails to load is logged and skipped, never fatal.
    """
    if build_variant == "marketplace":
        return []
    loaded: list[tuple[str, Any]] = []
    seen: set[str] = set()
    for ep in entry_points(group=AUTH_PLUGIN_GROUP):
        try:
            loaded.append((ep.name, _instantiate(ep.load())))
            seen.add(ep.name)
        except Exception:
            logger.exception("Auth plugin %s failed to load; skipping", ep.name)
    for raw in plugin_paths:
        project_dir = Path(raw).expanduser().resolve()
        try:
            targets = _path_entry_points(project_dir)
        except (OSError, tomllib.TOMLDecodeError):
            logger.warning("Auth plugin path %s has no readable pyproject.toml; skipping", raw)
            continue
        if str(project_dir) not in sys.path:
            # Appended, never prepended: a plugin dir must not shadow stdlib or installed packages.
            sys.path.append(str(project_dir))
        for name, target in targets:
            if name in seen:
                continue
            try:
                loaded.append((name, _instantiate(_load_target(target))))
                seen.add(name)
            except Exception:
                logger.exception("Auth plugin %s (%s) failed to load; skipping", name, raw)
    return loaded


def discover_plugin_routers(
    build_variant: str, *, plugin_paths: Iterable[str] = ()
) -> list[tuple[str, APIRouter]]:
    """Discover optional auth plugin routers (never loaded in marketplace builds)."""
    found: list[tuple[str, APIRouter]] = []
    for name, plugin in load_auth_plugins(build_variant, plugin_paths=plugin_paths):
        get_router = getattr(plugin, "get_router", None)
        if callable(get_router):
            router = get_router()
            if isinstance(router, APIRouter):
                found.append((name, router))
    return found


def register_routers(
    app: FastAPI,
    *,
    build_variant: str = "marketplace",
    plugin_paths: Iterable[str] = (),
) -> list[str]:
    """Mount all discovered built-in and (non-marketplace) plugin routers onto app."""
    mounted: list[str] = []
    for name, router in discover_builtin_routers():
        app.include_router(router)
        mounted.append(name)
    for name, router in discover_plugin_routers(build_variant, plugin_paths=plugin_paths):
        app.include_router(router)
        mounted.append(f"plugin:{name}")
    return mounted
