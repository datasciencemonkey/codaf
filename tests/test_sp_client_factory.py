"""The app service principal client factory builds a real SDK client (no fakes).

Regression: the factory passed ``http_timeout_seconds`` / ``retry_timeout_seconds`` to
``WorkspaceClient(...)``, which only accepts them through ``Config``. Every SP call (creator
lookup, credential-key read) then raised ``TypeError`` and the dev install booted locked.
"""

from __future__ import annotations

import pytest
from databricks.sdk import WorkspaceClient
from databricks.sdk.config import Config

from codaf.auth.install_owner import app_service_principal_client


def test_factory_builds_a_real_workspace_client_with_its_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Skip only the network: host-metadata discovery and the OAuth token exchange.
    monkeypatch.setattr(Config, "_resolve_host_metadata", lambda self: None)
    monkeypatch.setattr(Config, "init_auth", lambda self: None)
    factory = app_service_principal_client(
        {
            "DATABRICKS_HOST": "example.cloud.databricks.com",
            "DATABRICKS_CLIENT_ID": "sp-id",
            "DATABRICKS_CLIENT_SECRET": "sp-secret",
        }
    )
    assert factory is not None
    client = factory()
    assert isinstance(client, WorkspaceClient)
    assert client.config.host == "https://example.cloud.databricks.com"
    assert client.config.auth_type == "oauth-m2m"
    assert client.config.http_timeout_seconds == 10
    assert client.config.retry_timeout_seconds == 15
