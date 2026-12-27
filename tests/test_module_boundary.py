"""#394: the validation app and the developer app are separate parts over a shared core.

Both parts may import core. Core imports neither part, and the parts never import each other.
Every import counts: at the top of a file, inside a function, under ``TYPE_CHECKING``, and a
module named in a string (``"codaf.x"``, ``-m codaf.x``). Importing ``codaf.a.b`` also runs
``codaf/a/__init__.py``, so that counts too when it holds code.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import warnings
from collections.abc import Mapping, Set
from functools import cache
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent / "backend"

# A name covers the module and everything under it; the longest match wins. A module that is on
# no list is core, so a new developer or validation file outside these folders is added here.
DEVELOPER = (
    "agentbricks.routing",
    "api.attention",
    "api.auth_secure_code",
    "api.factories",
    "api.floor_stream",
    "api.floor_views",
    "api.github",
    "api.mcp",
    "api.omnigent",
    "api.path_a_app",
    "api.run_archive",
    "api.run_chat",
    "api.run_terminal",
    "api.run_terminal_control",
    "api.runs",
    "api.sandboxes",
    "api.skills_write",
    "api.terminal",
    "auth.secure_code",
    "cli",
    "db.repos",
    "evidence",
    "execution",
    "gate",
    "github",
    "llm.client",
    "llm.plan_handoff",
    "llm.ticket_drafter",
    "omnigent",
    "publisher",
    "skills.publish",
    "skills.sources",
    "terminal",
    "worker",
)
VALIDATION = ("api._validation_signals", "api.validations", "validation")
CORE_INSIDE_A_PART = ("evidence.tree", "github.public_repo")

# Today's exceptions, (importer, imported). Never add one: this list only shrinks, and #394 is
# done when it is empty.
ALLOWED = frozenset(
    {
        ("agentbricks", "agentbricks.routing"),
        ("agentbricks", "github.vault"),
        ("agentbricks.agent", "agentbricks.routing"),
        ("agentbricks.agent", "github.vault"),
        ("agentbricks.agent", "llm.plan_handoff"),
        ("agentbricks.agent", "llm.ticket_drafter"),
        ("agentbricks.bounded", "db.repos"),
        ("agentbricks.bounded", "execution.sandbox_sdk"),
        ("agentbricks.bounded", "llm.ticket_drafter"),
        ("agentbricks.cards", "db.repos"),
        ("agentbricks.cards", "llm.plan_handoff"),
        ("agentbricks.guidance", "validation.gateway"),
        ("agentbricks.tools", "db.repos"),
        ("agentbricks.tools", "evidence"),
        ("agentbricks.tools", "evidence.store"),
        ("agentbricks.tools", "github.parser"),
        ("api.floorplan", "api.attention"),
        ("api.floorplan", "api.sandboxes"),
        ("api.floorplan", "auth.secure_code"),
        ("api.floorplan", "github.vault"),
        ("api.setup", "execution.sandbox_sdk"),
        ("api.setup", "execution.worker_bootstrap"),
        ("api.setup", "execution.worker_bootstrap.files"),
        ("github.public_repo", "execution.sandbox"),
        ("interfaces.components", "auth.secure_code"),
        ("interfaces.components", "execution.sandbox"),
        ("interfaces.components", "execution.worker_bootstrap"),
        ("interfaces.components", "publisher.run_publisher"),
        ("memory.conversation", "db.repos"),
        ("runtime", "execution.sandbox"),
        ("runtime", "github.vault"),
        ("runtime", "llm.ticket_drafter"),
        ("runtime", "omnigent.supervisor"),
        ("runtime", "terminal.bearer_sidecar"),
        ("runtime", "terminal.bearer_source"),
        ("runtime", "terminal.manager"),
        ("runtime", "terminal.metadata_service"),
        ("runtime", "terminal.ug_wiring"),
        ("runtime", "worker.loop"),
        ("server", "api.path_a_app"),
        ("skills.service", "auth.secure_code"),
        ("skills.service", "skills.publish"),
        ("validation.file_checks", "evidence"),
        ("validation.findings", "evidence"),
        ("validation.findings", "publisher.bundle_checker"),
        ("validation.repo_source", "evidence"),
        ("validation.repo_source", "evidence.runner"),
        ("validation.review", "evidence"),
        ("validation.runner", "terminal.bearer_sidecar"),
    }
)
# Exceptions an open pull request brings, with its number. Each may be present or absent, so the
# order they land in does not matter; move a landed one to ALLOWED.
PENDING: dict[tuple[str, str], int] = {}
# Developer modules the validation app still loads at boot. This list only shrinks too.
LOADED_WITH_DEVELOPER_MODE_OFF = frozenset(
    """
    api.attention api.auth_secure_code api.factories api.floor_stream api.floor_views api.github
    api.mcp api.omnigent api.path_a_app api.run_archive api.run_chat api.run_terminal
    api.run_terminal_control api.runs api.sandboxes api.skills_write api.terminal
    auth.secure_code db.repos evidence evidence.pack evidence.pwaf evidence.pwaf.validator
    evidence.runner evidence.store evidence.templates evidence.url_scan evidence.user_agent
    evidence.validate execution execution.approvals execution.artifacts execution.base
    execution.codaf_wrapper execution.compiler execution.omni execution.reusable
    execution.run_results execution.sandbox execution.sandbox_sdk execution.worker_bootstrap
    execution.worker_bootstrap.files execution.worker_bootstrap.preflight
    execution.worker_bootstrap.preparer execution.worker_bootstrap.script
    execution.worker_bootstrap.settings gate gate.evaluator gate.holds github github.client
    github.errors github.links github.parser github.service github.vault llm.client
    llm.ticket_drafter omnigent omnigent.supervisor publisher publisher.bundle_checker
    publisher.github_publisher publisher.matters publisher.run_publisher skills.publish
    skills.sources terminal terminal.backends terminal.bearer_sidecar terminal.bearer_source
    terminal.capacity terminal.control terminal.env terminal.manager terminal.metadata_service
    terminal.run_relay terminal.sandbox_bridge terminal.setup_errors terminal.tool_install
    terminal.ug_wiring worker worker.boxes worker.chats worker.launch worker.loop
    worker.messaging
    """.split()
)


def _read_modules() -> tuple[dict[str, str], frozenset[str]]:
    """Source text by dotted name without the ``codaf.`` prefix, and which names are packages
    (read from an ``__init__.py``)."""
    found = {}
    packages = set()
    for path in (BACKEND / "codaf").rglob("*.py"):
        parts = path.relative_to(BACKEND).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
            packages.add(".".join(parts[1:]))
        found[".".join(parts[1:])] = path.read_text(encoding="utf-8")
    return found, frozenset(packages)


MODULES, PACKAGES = _read_modules()


def _part(module: str) -> str:
    names = {
        **dict.fromkeys(DEVELOPER, "developer"),
        **dict.fromkeys(VALIDATION, "validation"),
        **dict.fromkeys(CORE_INSIDE_A_PART, "core"),
    }
    while module:
        if module in names:
            return names[module]
        module = module.rpartition(".")[0]
    return "core"


# The whole string is a module (or ``module:attribute``), or a command runs one with ``-m``
MODULE_STRING = re.compile(r"^(codaf(?:\.\w+)+)(?::\w+)?$|-m\s*(codaf(?:\.\w+)+)")


def _is_docstring(node: ast.AST) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)


@cache
def _named_in_code(module: str, source: str, is_package: bool) -> frozenset[str]:
    """Every absolute dotted name the file imports or holds as a module string."""
    tree = ast.parse(source)
    names: set[str] = set()
    docstrings = {id(n.value) for n in ast.walk(tree) if _is_docstring(n)}
    package = ["codaf", *module.split(".")] if module else ["codaf"]
    if not is_package:
        package = package[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            origin = ".".join([*base, *([node.module] if node.module else [])])
            names.update(f"{origin}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings:
                names.update(m[1] or m[2] for m in MODULE_STRING.finditer(node.value))
    return frozenset(names)


@cache
def _runs_code(source: str) -> bool:
    return any(not _is_docstring(node) for node in ast.parse(source).body)


def _imports(module: str, sources: Mapping[str, str], packages: Set[str]) -> set[str]:
    """The ``codaf`` modules that loading or running ``module`` can load directly."""
    found: set[str] = set()
    for name in _named_in_code(module, sources[module], module in packages):
        if not name.startswith("codaf."):
            continue
        target = name.removeprefix("codaf.")
        while target and target not in sources:  # drop the class or function name
            target = target.rpartition(".")[0]
        if not target:
            continue
        found.add(target)
        while target := target.rpartition(".")[0]:
            if _runs_code(sources.get(target, "")):
                found.add(target)
    return found - {module}


def _crossings(sources: Mapping[str, str], packages: Set[str]) -> set[tuple[str, str]]:
    return {
        (module, target)
        for module in sources
        for target in _imports(module, sources, packages)
        if _part(target) not in ("core", _part(module))
    }


def _complaints(
    found: Set[tuple[str, str]], allowed: Set[tuple[str, str]], pending: Set[tuple[str, str]]
) -> list[str]:
    # The top package has no name of its own once ``codaf.`` is dropped
    return [
        *(
            f"{a or 'codaf/__init__.py'} must not import {b}"
            for a, b in sorted(found - allowed - pending)
        ),
        *(f"{a} no longer imports {b}: delete the entry" for a, b in sorted(allowed - found)),
    ]


def test_no_part_imports_across_the_boundary() -> None:
    complaints = _complaints(_crossings(MODULES, PACKAGES), ALLOWED, PENDING.keys())
    help_text = (
        "To fix a new import, move the shared piece to core, or list the new file in DEVELOPER or "
        "VALIDATION if it belongs to that part. Never add to ALLOWED."
    )
    assert not complaints, "\n".join([*complaints, help_text])


def test_a_landed_pending_exception_gets_a_reminder() -> None:
    """Only a warning, so merge order stays free. Silent without history (CI's shallow clone)."""
    log = subprocess.run(
        ["git", "log", "--format=%s"],  # noqa: S607 - git from PATH, as in CI
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout
    for pair, number in PENDING.items():
        if re.search(rf"\(#{number}\)$", log, re.MULTILINE):
            warnings.warn(f"#{number} landed: move {pair} to ALLOWED or delete it", stacklevel=1)


def test_every_listed_part_still_exists() -> None:
    """A renamed module would otherwise turn into core without a word."""
    listed = {*DEVELOPER, *VALIDATION, *CORE_INSIDE_A_PART}
    assert sorted(listed - MODULES.keys()) == []


@pytest.mark.parametrize(
    ("importer", "code", "imported"),
    [
        ("app", "from codaf.worker.loop import FactoryWorker", "worker.loop"),
        ("app", "def f():\n    import codaf.worker.loop", "worker.loop"),
        ("app", "if TYPE_CHECKING:\n    from codaf.worker import loop", "worker.loop"),
        ("genie.client", "from ..worker import loop", "worker.loop"),
        ("claim_page", "from ..worker import loop", "worker.loop"),  # only an __init__.py
        ("app", 'PROVIDERS = ("codaf.worker.loop",)', "worker.loop"),
        ("app", 'CMD = "python -m  codaf.worker.loop --once"', "worker.loop"),
        ("app", 'CMD = "python -mcodaf.worker.loop"', "worker.loop"),
        ("app", "from codaf.evidence.tree import HeadTree", "evidence"),  # the package's own code
        ("app", "from codaf.validation import status", "validation.status"),
        ("validation.status", "import codaf.worker.loop", "worker.loop"),
        ("worker.loop", "import codaf.validation.status", "validation.status"),
    ],
)
def test_a_crossing_is_found_however_it_is_written(
    importer: str, code: str, imported: str
) -> None:
    empty = ("app", "genie", "genie.client", "worker", "worker.loop", "validation.status")
    tree = {**dict.fromkeys(empty, ""), "evidence": "LIMIT = 1", "evidence.tree": ""}
    packages = {"claim_page", "evidence", "genie", "worker"}
    assert _crossings({**tree, importer: code}, packages) == {(importer, imported)}


def test_new_and_stale_pairs_are_reported_and_pending_ones_may_come_and_go() -> None:
    old, new, pending = ("app", "gate"), ("app", "worker"), ("app", "cli")
    assert _complaints({old, pending}, {old}, {pending}) == []
    assert _complaints({("", "worker")}, set(), set()) == [
        "codaf/__init__.py must not import worker"
    ]
    assert _complaints({new}, {old}, {pending}) == [
        "app must not import worker",
        "app no longer imports gate: delete the entry",
    ]


BOOT = """
import importlib, json, pkgutil, sys
from types import SimpleNamespace
import codaf.server, codaf.runtime
from codaf.api.registry import discover_builtin_routers
discover_builtin_routers(SimpleNamespace(developer_mode=False))
codaf.runtime.build_component_registry().load_providers()
loaded = [m for m in sys.modules if m.startswith("codaf.")]

# Every route module's real flag, and whether that flag can be on with developer mode off
from codaf.config import load_settings
codaf.api.__path__.append(sys.argv[1])
developer_only = []
for info in pkgutil.iter_modules(codaf.api.__path__):
    flag = getattr(importlib.import_module(f"codaf.api.{info.name}"), "MOUNTED_WHEN", None)
    if flag is not None:
        env = {"CODAF_DEV_MODE": "true", "CODAF_BUILD_VARIANT": "dev"}
        env |= {"CODAF_" + flag.upper(): "true", "CODAF_DEVELOPER_MODE": "false"}
        if not getattr(load_settings(env), flag, False):
            developer_only.append(f"api.{info.name}")
print(json.dumps([loaded, developer_only]))
"""
PROBES = {
    "probe_quotes": "MOUNTED_WHEN = 'developer_mode'",
    "probe_name": "FLAG = 'developer_mode'\nMOUNTED_WHEN = FLAG",
    "probe_own_flag": "MOUNTED_WHEN = 'enable_run_terminal'",  # forced off without developer mode
    "probe_open": "",
}


@pytest.fixture(scope="module")
def boot(tmp_path_factory: pytest.TempPathFactory) -> tuple[set[str], set[str]]:
    """The import steps of a boot, in a fresh process with developer mode off: the modules it
    loaded, and the route modules (``PROBES`` too) that can only be mounted in developer mode."""
    probes = tmp_path_factory.mktemp("probes")
    for name, code in PROBES.items():
        (probes / f"{name}.py").write_text(code, encoding="utf-8")
    done = subprocess.run(  # noqa: S603 - this test's own code
        [sys.executable, "-c", BOOT, str(probes)],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    loaded, developer_only = json.loads(done.stdout.splitlines()[-1])
    return {m.removeprefix("codaf.") for m in loaded}, set(developer_only)


def test_every_developer_only_route_is_listed_as_developer(
    boot: tuple[set[str], set[str]],
) -> None:
    """A new developer route would otherwise count as core."""
    probes = {m for m in boot[1] if m.startswith("api.probe_")}
    assert probes == {"api.probe_quotes", "api.probe_name", "api.probe_own_flag"}
    unlisted = sorted(m for m in boot[1] - probes if _part(m) != "developer")
    assert not unlisted, f"list these in DEVELOPER: {unlisted}"


def test_the_validation_boot_loads_exactly_the_developer_modules_it_still_needs(
    boot: tuple[set[str], set[str]],
) -> None:
    developer = {m for m in boot[0] if _part(m) == "developer"}
    new = sorted(developer - LOADED_WITH_DEVELOPER_MODE_OFF)
    gone = sorted(LOADED_WITH_DEVELOPER_MODE_OFF - developer)
    assert not new, f"load these only with developer mode on: {new}"
    assert not gone, f"no longer loaded, so delete them from the list: {gone}"
