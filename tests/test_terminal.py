"""TDD tests for PTY env scrubbing, cgroup capacity guard, and PTY lifecycle."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.terminal.capacity import (
    CapacityExceededError,
    CapacityGuard,
    MemorySnapshot,
    read_cgroup_memory,
)
from codaf.terminal.env import build_safe_pty_env
from codaf.terminal.manager import PtySessionManager

pytestmark = pytest.mark.terminal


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
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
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


async def test_pty_manager_reaps_exited_shell_releases_capacity_and_enforces_single_ws() -> None:
    import asyncio
    import os

    cap = CapacityGuard(max_sessions=1, memory_reader=lambda: None)
    mgr = PtySessionManager(capacity=cap)

    created = await mgr.create_session()
    sid = created["session_id"]
    sess = mgr.get_session(sid)
    assert sess is not None

    # Single active WS attachment enforced
    assert mgr.try_attach_ws(sid) is True
    assert mgr.try_attach_ws(sid) is False
    mgr.detach_ws(sid)
    assert mgr.try_attach_ws(sid) is True
    mgr.detach_ws(sid)

    # Exit the shell voluntarily; manager must reap it and free the capacity slot
    os.write(sess.master_fd, b"exit\n")
    for _ in range(40):
        await mgr.reap_exited_sessions()
        if mgr.get_session(sid) is None:
            break
        await asyncio.sleep(0.05)

    assert mgr.get_session(sid) is None
    assert mgr.list_sessions() == []

    # Creating a new session with max_sessions=1 MUST succeed (no capacity leak!)
    created2 = await mgr.create_session()
    assert created2["session_id"] != sid
    await mgr.close_session(created2["session_id"])


def test_close_session_detaches_ws_with_4410_and_never_touches_reused_fd() -> None:
    """P0 security regression (A1): closing a PTY detaches WS (4410) BEFORE closing master_fd."""
    import socket

    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    mgr = PtySessionManager(capacity=CapacityGuard(max_sessions=2, memory_reader=lambda: None))
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    app.state.terminal_manager = mgr
    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    hdrs = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }

    with TestClient(app, base_url="http://localhost:8000") as client:
        ls = client.get("/api/terminal/sessions", headers=hdrs)
        assert ls.status_code == 200
        assert ls.json()["max_sessions"] == 2

        created = client.post("/api/terminal/sessions", json={}, headers=hdrs)
        assert created.status_code == 200
        sid = created.json()["session_id"]
        sess = mgr.get_session(sid)
        assert sess is not None
        original_fd = sess.master_fd

        with client.websocket_connect(
            f"/ws/terminal/{sid}",
            headers={"X-Forwarded-User": "owner-42", "Origin": "http://localhost:8000"},
        ) as ws:
            # Close the session while WS is still open & attached
            del_r = client.delete(f"/api/terminal/sessions/{sid}", headers=hdrs)
            assert del_r.status_code == 200

            # Allocate a new socketpair so the kernel can reuse original_fd
            s1, s2 = socket.socketpair()
            try:
                secret = b"GET /api/runs HTTP/1.1\r\nX-Forwarded-Access-Token: secret-jwt\r\n\r\n"
                s2.sendall(secret)

                # WS MUST close with code 4410 and NEVER receive the secret bytes
                received = ""
                close_code: int | None = None
                try:
                    for _ in range(10):
                        received += ws.receive_text()
                except WebSocketDisconnect as exc:
                    close_code = exc.code
                assert "X-Forwarded-Access-Token" not in received
                assert "secret-jwt" not in received
                assert close_code == 4410

                # Peer socket MUST NOT have had anything drained or injected
                s1.setblocking(False)
                intact = s1.recv(4096)
                assert intact == secret
                assert original_fd >= 0
            finally:
                s1.close()
                s2.close()


async def test_close_session_escalates_to_sigkill_and_reaps_term_trapping_child() -> None:
    """P1 lifecycle regression (A4): TERM-trapping PTY child is SIGKILLed and reaped (no zombie)."""
    import asyncio
    import os

    mgr = PtySessionManager(capacity=CapacityGuard(max_sessions=2, memory_reader=lambda: None))
    created = await mgr.create_session()
    sid = created["session_id"]
    sess = mgr.get_session(sid)
    assert sess is not None
    pid = sess.pid

    # Make the shell ignore SIGTERM
    os.write(sess.master_fd, b"trap '' TERM; sleep 30\n")
    await asyncio.sleep(0.15)

    assert await mgr.close_session(sid) is True

    # Process must be completely gone & reaped (not even a zombie!)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)



async def test_terminate_never_signals_the_servers_own_process_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child that hasn't reached `setsid()` yet still reports the server's group as its pgid;
    killpg on that would SIGTERM CoDAF itself (seen as a flaky SIGTERM of pytest)."""
    import os
    import subprocess

    from codaf.terminal import manager as manager_mod

    child = subprocess.Popen(["/bin/sleep", "30"])  # same process group as this test
    killed_groups: list[tuple[int, int]] = []
    real_killpg = os.killpg

    def _spy_killpg(pgid: int, sig: int) -> None:
        killed_groups.append((pgid, sig))
        if pgid == os.getpgrp():
            return  # never actually signal ourselves, even if the guard regresses
        real_killpg(pgid, sig)

    monkeypatch.setattr(manager_mod.os, "killpg", _spy_killpg)
    monkeypatch.setattr(manager_mod, "_SIGTERM_GRACE_SECONDS", 0.2)
    try:
        await PtySessionManager()._terminate_and_reap(child.pid)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    assert all(pgid != os.getpgrp() for pgid, _ in killed_groups), killed_groups
    with pytest.raises(ChildProcessError):  # the manager signalled and reaped the child itself
        os.waitpid(child.pid, os.WNOHANG)
