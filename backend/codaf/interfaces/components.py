"""Named component slots behind ``codaf.runtime.register_component`` (spec §18, #137).

Later v1 issues change what ``bootstrap_runtime`` builds **only** through these slots, never by
editing ``runtime.py``:

* ``broker``: a ``CredentialBroker`` (never None). Provider ``codaf.auth.secure_code``
  (build-plan issue 4, #138).
* ``sandbox_client``: a ``SandboxClient``, or None for "no client" (today). Provider
  ``codaf.execution.sandbox`` (issue 5, #139).
* ``prepare_worker``: a ``PrepareWorker``, or None for "no hardening" (today). Provider
  ``codaf.execution.worker_bootstrap`` (issue 6, #140).
* ``target_resolver``: ``(target_name, factory_cfg) -> ExecutionTarget | None`` (never None).
  Provider ``codaf.execution.sandbox`` (issue 5, #139).
* ``publisher``: the worker's run publisher (an object with an async ``publish_run``), or None
  for "no publisher" (today's default). Provider ``codaf.publisher.run_publisher`` (#145):
  BundleChecker, then the PR in-process through the GitHub token vault.
* ``main_agent``: a ``MainAgent`` (``codaf.interfaces.main_agent``). Provider
  ``codaf.agentbricks`` (#182): the embedded Agent Bricks ``DurableAgentServer`` agent, the only
  main agent since #257. Built last; gets ``a2ui_engine``, ``genie`` and the ``ticket_drafter``.

Slots are built in ``COMPONENT_SLOTS`` order. Each factory receives a ``ComponentContext``
holding the boot inputs plus every slot built before it (``broker`` → ``sandbox_client`` →
``prepare_worker`` → ``target_resolver`` → ``publisher`` → ``main_agent``), so e.g. the
``target_resolver`` factory gets the ``SandboxClient`` and ``PrepareWorker`` to wire its
dispatcher. The ``publisher`` factory gets ``github_vault`` (the in-memory ``GitHubTokenVault``).

**How a provider registers.** A provider module listed in ``COMPONENT_PROVIDER_MODULES`` or by
a loaded part (``codaf.part.Part.providers``) defines
``register_components(registry: ComponentRegistry) -> None`` and calls
``registry.register(slot, factory)`` there. ``bootstrap_runtime`` loads the providers once per
registry. A listed module that does not exist yet is skipped with a WARNING log; a provider
whose own imports fail raises, so a broken provider never silently falls back to the default.
An empty ``prepare_worker`` slot never means "launch unhardened": consumers call
``codaf.interfaces.worker.require_prepare_worker``, which fails closed.

Rules: one owner per slot (a second, different factory raises ``ComponentConflictError``);
factories are sync callables, cheap and side-effect free apart from building the object;
``bootstrap_runtime(broker_override=…)`` (tests) still wins over the ``broker`` slot. Default
factories (in ``codaf.runtime``) reproduce the pre-#137 wiring exactly.
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from codaf.interfaces.main_agent import DEFAULT_MAIN_AGENT_MODEL, MainAgent
from codaf.interfaces.sandbox import SandboxClient
from codaf.protocols import CredentialBroker

if TYPE_CHECKING:
    from codaf.interfaces.worker import PrepareWorker

SLOT_BROKER = "broker"
SLOT_SANDBOX_CLIENT = "sandbox_client"
SLOT_PREPARE_WORKER = "prepare_worker"
SLOT_TARGET_RESOLVER = "target_resolver"
SLOT_PUBLISHER = "publisher"
SLOT_MAIN_AGENT = "main_agent"

COMPONENT_SLOTS: tuple[str, ...] = (
    SLOT_BROKER,
    SLOT_SANDBOX_CLIENT,
    SLOT_PREPARE_WORKER,
    SLOT_TARGET_RESOLVER,
    SLOT_PUBLISHER,
    SLOT_MAIN_AGENT,
)

# Core's own. Each part names the ones it brings (``codaf.part.Part.providers``).
COMPONENT_PROVIDER_MODULES: tuple[str, ...] = ("codaf.agentbricks",)

PROVIDER_HOOK = "register_components"

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ComponentContext:
    """Inputs a slot factory may use. Later-slot fields are None until that slot is built.

    ``settings`` is ``codaf.config.Settings``, ``pool`` the shared ``AsyncConnectionPool``,
    ``cred_store`` the ``EncryptedCredentialStore`` (typed ``Any`` here to keep this module
    free of runtime imports). ``github_vault`` is the in-memory ``GitHubTokenVault`` (#145).
    ``a2ui_engine``, ``genie`` and ``ticket_drafter`` (``codaf.llm.ticket_drafter``, #257) are
    the chat-turn services the ``main_agent`` factory builds on.
    """

    settings: Any
    workspace_host: str
    pool: Any
    cred_store: Any
    owner_workspace_user: str
    broker: CredentialBroker | None = None
    sandbox_client: SandboxClient | None = None
    prepare_worker: PrepareWorker | None = None
    github_vault: Any = None
    a2ui_engine: Any = None
    genie: Any = None
    ticket_drafter: Any = None
    # The pinned Unity Gateway model of the chat agent (``CODAF_ORCHESTRATOR_MODEL``)
    model: str = DEFAULT_MAIN_AGENT_MODEL


ComponentFactory = Callable[[ComponentContext], Any]


class ComponentConflictError(RuntimeError):
    """A second, different factory was registered for an already-owned slot."""


class ComponentTypeError(TypeError):
    """A slot factory returned an object that does not satisfy the slot's contract."""


def _check(slot: str, obj: object) -> None:
    ok: bool
    if slot == SLOT_BROKER:
        ok = isinstance(obj, CredentialBroker)
    elif slot == SLOT_SANDBOX_CLIENT:
        ok = obj is None or isinstance(obj, SandboxClient)
    elif slot == SLOT_PREPARE_WORKER:
        ok = obj is None or callable(obj)
    elif slot == SLOT_PUBLISHER:
        ok = obj is None or callable(getattr(obj, "publish_run", None))
    elif slot == SLOT_MAIN_AGENT:
        ok = obj is None or isinstance(obj, MainAgent)
    else:  # SLOT_TARGET_RESOLVER
        ok = callable(obj)
    if not ok:
        raise ComponentTypeError(f"component slot {slot!r} got {type(obj).__name__}")


def _require_slot(name: str) -> None:
    if name not in COMPONENT_SLOTS:
        raise KeyError(f"unknown component slot {name!r}; slots: {', '.join(COMPONENT_SLOTS)}")


class ComponentRegistry:
    """Default factory per slot plus at most one registered override per slot."""

    def __init__(self, defaults: Mapping[str, ComponentFactory]) -> None:
        missing = [s for s in COMPONENT_SLOTS if s not in defaults]
        if missing:
            raise ValueError(f"default factories missing for slots: {', '.join(missing)}")
        self._defaults = {s: defaults[s] for s in COMPONENT_SLOTS}
        self._overrides: dict[str, ComponentFactory] = {}
        self._loaded: set[str] = set()

    def register(self, name: str, factory: ComponentFactory) -> None:
        """Make ``factory`` build slot ``name``. Re-registering the same factory is a no-op."""
        _require_slot(name)
        if not callable(factory):
            raise TypeError(f"factory for {name!r} must be callable")
        existing = self._overrides.get(name)
        if existing is not None and existing is not factory:
            raise ComponentConflictError(f"component slot {name!r} already has a factory")
        self._overrides[name] = factory

    def is_overridden(self, name: str) -> bool:
        _require_slot(name)
        return name in self._overrides

    def factory_for(self, name: str) -> ComponentFactory:
        _require_slot(name)
        return self._overrides.get(name, self._defaults[name])

    def build(self, name: str, ctx: ComponentContext) -> Any:
        """Build slot ``name`` from ``ctx`` and check the result against the slot contract."""
        obj = self.factory_for(name)(ctx)
        _check(name, obj)
        return obj

    def load_providers(
        self, modules: Iterable[str] = COMPONENT_PROVIDER_MODULES
    ) -> list[str]:
        """Import each provider module once and call its ``register_components(self)``.

        Returns the modules whose hook ran in this call. Modules that do not exist are skipped;
        any other import error propagates.
        """
        ran: list[str] = []
        for module_name in modules:
            if module_name in self._loaded:
                continue
            try:
                module = importlib.import_module(module_name)
            except ModuleNotFoundError as exc:
                missing = exc.name or ""
                if module_name == missing or module_name.startswith(missing + "."):
                    logger.warning(
                        "Component provider %s not found; its slots keep their defaults",
                        module_name,
                    )
                    continue
                raise
            hook = getattr(module, PROVIDER_HOOK, None)
            if callable(hook):
                hook(self)
                ran.append(module_name)
            # Only after the hook succeeded: a hook that raised is retried on the next load.
            self._loaded.add(module_name)
        return ran
