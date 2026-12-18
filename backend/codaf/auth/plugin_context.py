"""The neutral context core hands to `codaf.auth_plugins` plugins at runtime boot (#122)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from codaf.auth.cred_store import EncryptedCredentialStore
    from codaf.auth.databricks_oidc import DatabricksDeviceCodeClient
    from codaf.config import Settings
    from codaf.db.pool import DbTarget
    from codaf.protocols import CredentialBroker
    from codaf.terminal.auth_modes import TerminalAuthModes


@dataclass(frozen=True, slots=True)
class AuthPluginContext:
    """Everything an auth plugin may use. Core never learns what the plugin does with it.

    `terminal_modes` is None when the Browser Terminal is disabled (the plugin then has nothing
    to register). `device_code_client` is None unless offline OAuth is configured.
    """

    settings: Settings
    workspace_host: str
    db: DbTarget = field(repr=False)
    cred_store: EncryptedCredentialStore = field(repr=False)
    broker: CredentialBroker = field(repr=False)
    device_code_client: DatabricksDeviceCodeClient | None = field(default=None, repr=False)
    terminal_modes: TerminalAuthModes | None = None
    extras: dict[str, Any] = field(default_factory=dict)
