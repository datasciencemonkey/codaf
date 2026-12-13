"""Auto-router discovery for backend/codaf/api/*.py and optional codaf.auth_plugins."""

from __future__ import annotations

import importlib
import pkgutil
from importlib.metadata import entry_points

from fastapi import APIRouter, FastAPI

import codaf.api as api_pkg

EXCLUDED_MODULES = frozenset({"registry", "path_a_app", "__init__"})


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


def discover_plugin_routers(build_variant: str) -> list[tuple[str, APIRouter]]:
    """Discover optional auth plugin routers (never loaded in marketplace builds)."""
    if build_variant == "marketplace":
        return []
    found: list[tuple[str, APIRouter]] = []
    for ep in entry_points(group="codaf.auth_plugins"):
        plugin_factory = ep.load()
        plugin = plugin_factory() if callable(plugin_factory) else plugin_factory
        get_router = getattr(plugin, "get_router", None)
        if callable(get_router):
            router = get_router()
            if isinstance(router, APIRouter):
                found.append((ep.name, router))
    return found


def register_routers(app: FastAPI, *, build_variant: str = "marketplace") -> list[str]:
    """Mount all discovered built-in and (non-marketplace) plugin routers onto app."""
    mounted: list[str] = []
    for name, router in discover_builtin_routers():
        app.include_router(router)
        mounted.append(name)
    for name, router in discover_plugin_routers(build_variant):
        app.include_router(router)
        mounted.append(f"plugin:{name}")
    return mounted
