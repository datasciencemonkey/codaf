"""PartyFact v1 contracts (#137): the seams issues 4, 5 and 6 build against in parallel.

* ``credentials``: ``CredentialProvider`` and the §6.4 background identity matrix.
* ``sandbox``: ``SandboxClient`` (create/exec/stream/upload/download/delete), spec §7.
* ``fake_sandbox``: ``InMemorySandboxClient``, the test fake honouring the same contract.
* ``main_agent``: ``MainAgent`` (§5.1); contract only.
* ``worker``: ``prepare_worker(sandbox_client, attempt) -> PreparedWorker`` (§9.0).
* ``components``: named slots behind ``codaf.runtime.register_component`` (§18).

Read each module's docstring for the invariants implementations must keep.
"""

from codaf.interfaces.components import (
    COMPONENT_PROVIDER_MODULES,
    COMPONENT_SLOTS,
    ComponentConflictError,
    ComponentContext,
    ComponentFactory,
    ComponentRegistry,
    ComponentTypeError,
)
from codaf.interfaces.credentials import (
    OBO_POLICY,
    SECURE_CODE_POLICY,
    BackgroundPolicy,
    BrokerCredentialProvider,
    CredentialKind,
    CredentialProvider,
    CredentialUnavailableError,
    policy_for,
)
from codaf.interfaces.main_agent import (
    MAIN_AGENT_TOOLS,
    MainAgent,
    MainAgentEvent,
    MainAgentEventKind,
    MainAgentResult,
    MainAgentTurn,
)
from codaf.interfaces.sandbox import (
    ExecEvent,
    ExecEventKind,
    ExecResult,
    SandboxClient,
    SandboxClientError,
    SandboxFileNotFoundError,
    SandboxFileTooLargeError,
    SandboxInfo,
    SandboxNotFoundError,
    SandboxNotRunningError,
    SandboxSpec,
    SandboxState,
    is_reapable_sandbox_name,
    run_sandbox_name,
)
from codaf.interfaces.worker import (
    AgentHarness,
    HardeningFailedError,
    PreflightCheck,
    PreflightCheckName,
    PreparedWorker,
    PrepareWorker,
    WorkerAttempt,
    WorkerHardeningUnavailableError,
    ensure_preflight_passed,
    require_prepare_worker,
    run_folder_path,
)

__all__ = [
    "COMPONENT_PROVIDER_MODULES",
    "COMPONENT_SLOTS",
    "MAIN_AGENT_TOOLS",
    "OBO_POLICY",
    "SECURE_CODE_POLICY",
    "AgentHarness",
    "BackgroundPolicy",
    "BrokerCredentialProvider",
    "ComponentConflictError",
    "ComponentContext",
    "ComponentFactory",
    "ComponentRegistry",
    "ComponentTypeError",
    "CredentialKind",
    "CredentialProvider",
    "CredentialUnavailableError",
    "ExecEvent",
    "ExecEventKind",
    "ExecResult",
    "HardeningFailedError",
    "MainAgent",
    "MainAgentEvent",
    "MainAgentEventKind",
    "MainAgentResult",
    "MainAgentTurn",
    "PreflightCheck",
    "PreflightCheckName",
    "PrepareWorker",
    "PreparedWorker",
    "SandboxClient",
    "SandboxClientError",
    "SandboxFileNotFoundError",
    "SandboxFileTooLargeError",
    "SandboxInfo",
    "SandboxNotFoundError",
    "SandboxNotRunningError",
    "SandboxSpec",
    "SandboxState",
    "WorkerAttempt",
    "WorkerHardeningUnavailableError",
    "ensure_preflight_passed",
    "is_reapable_sandbox_name",
    "policy_for",
    "require_prepare_worker",
    "run_folder_path",
    "run_sandbox_name",
]
