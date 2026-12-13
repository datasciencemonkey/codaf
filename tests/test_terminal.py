"""TDD tests for PTY env scrubbing, cgroup capacity guard, and PTY lifecycle."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore
from codaf.terminal.capacity import (
    CapacityExceededError,
    CapacityGuard,
    MemorySnapshot,
    read_cgroup_memory,
)
from codaf.terminal.env import build_safe_pty_env
from codaf.terminal.manager import PtySessionManager


def test_pty_env_builder_strips_secrets_tokens_and_credential_urls() -> None:
    dirty = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/dev",
        "DATABRICKS_CLIENT_SECRET": "super-secret",
        "CODAF_CRED_KEY": "k-secret",
        "GH_TOKEN": "gho_secret",
        "HTTPS_PROXY": "http://user:pass@proxy.corp:3128",
        "EDITOR": "https://user:pass@bad.example",
    }
    clean = build_safe_pty_env(
        dirty,
        extra_safe={"CODAF_MODE": "terminal", "LEAK_TOKEN": "bad"},
    )
    assert clean["PATH"] == "/usr/bin:/bin"
    assert clean["CODAF_MODE"] == "terminal"
    assert "DATABRICKS_CLIENT_SECRET" not in clean
    assert "CODAF_CRED_KEY" not in clean
    assert "GH_TOKEN" not in clean
    assert "HTTPS_PROXY" not in clean
    assert "EDITOR" not in clean
    assert "LEAK_TOKEN" not in clean


async def test_capacity_guard_enforces_session_cap_and_cgroup_memory_excluding_file_cache(
    tmp_path: Path,
) -> None:
    # cgroup v2 fixture: 1000 MB limit, 900 MB current, 500 MB reclaimable file cache -> 400 MB used
    (tmp_path / "memory.max").write_text(str(1000 * 1024 * 1024))
    (tmp_path / "memory.current").write_text(str(900 * 1024 * 1024))
    (tmp_path / "memory.stat").write_text(
        f"inactive_file {300 * 1024 * 1024}\nactive_file {200 * 1024 * 1024}\n"
    )
    snap = read_cgroup_memory(tmp_path)
    assert snap is not None
    assert snap.effective_used_bytes == 400 * 1024 * 1024

    # High pressure: 800 MB effective used of 1000 MB (850 MB budget) + 200 MB reserve -> denied!
    high_guard = CapacityGuard(
        max_sessions=4,
        per_session_reserve_bytes=200 * 1024 * 1024,
        memory_reader=lambda: MemorySnapshot(1000 * 1024 * 1024, 800 * 1024 * 1024),
    )
    with pytest.raises(CapacityExceededError, match="memory pressure"):
        await high_guard.admit("t1")

    # Session cap = 2 enforced
    cap_guard = CapacityGuard(max_sessions=2, memory_reader=lambda: None)
    await cap_guard.admit("s1")
    await cap_guard.admit("s2")
    with pytest.raises(CapacityExceededError, match="session limit"):
        await cap_guard.admit("s3")
    await cap_guard.release("s1")
    await cap_guard.admit("s3")


async def test_pty_session_manager_and_rest_api_lifecycle() -> None:
    mgr = PtySessionManager(capacity=CapacityGuard(max_sessions=2, memory_reader=lambda: None))
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    app.state.terminal_manager = mgr
    assert "terminal" in app.state.mounted_routers

    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        c = await client.post(
            "/api/terminal/sessions",
            json={"ssh_command": "databricks sandbox ssh codaf-r1"},
            headers=headers,
        )
        assert c.status_code == 200
        sid = c.json()["session_id"]

        ls = await client.get("/api/terminal/sessions", headers=headers)
        assert len(ls.json()["sessions"]) == 1

        d = await client.delete(f"/api/terminal/sessions/{sid}", headers=headers)
        assert d.status_code == 200
        assert d.json()["closed"] is True
