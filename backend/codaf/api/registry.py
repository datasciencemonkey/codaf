"""Auto-router discovery for backend/codaf/api/*.py."""

from __future__ import annotations

import importlib
import pkgutil
from typing import Any

from fastapi import APIRouter, FastAPI

import codaf.api as api_pkg
from codaf.editions import routes_left_out

EXCLUDED_MODULES = frozenset({"registry", "path_a_app", "__init__"})


def discover_builtin_routers(settings: Any = None) -> list[tuple[str, APIRouter]]:
    """Discover every APIRouter exported as `router` in codaf.api.* modules.

    With developer mode off, the developer app's modules are not imported, so their routes do not
    exist (#373, #394). A module that names a settings flag in ``MOUNTED_WHEN`` (#348) is mounted
    only while that flag is on."""
    left_out = EXCLUDED_MODULES | routes_left_out(settings)
    found: list[tuple[str, APIRouter]] = []
    for mod_info in sorted(pkgutil.iter_modules(api_pkg.__path__), key=lambda m: m.name):
        if mod_info.name in left_out or mod_info.name.startswith("_"):
            continue
        mod = importlib.import_module(f"codaf.api.{mod_info.name}")
        router = getattr(mod, "router", None)
        flag = getattr(mod, "MOUNTED_WHEN", None)
        if flag is not None and getattr(settings, flag, False) is not True:
            continue
        if isinstance(router, APIRouter):
            found.append((mod_info.name, router))
    return found


def register_routers(app: FastAPI) -> list[str]:
    """Mount all discovered built-in routers onto app (its ``state.settings`` decide flags)."""
    mounted: list[str] = []
    for name, router in discover_builtin_routers(getattr(app.state, "settings", None)):
        app.include_router(router)
        mounted.append(name)
    return mounted
