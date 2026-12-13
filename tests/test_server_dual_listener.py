"""TDD tests for dual-listener uvicorn server, 0600 pre-bound Unix socket & proxy_headers=False."""

from __future__ import annotations

import asyncio
import socket
import stat
from pathlib import Path

import httpx

from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore
from codaf.server import DualListenerServer, bind_path_a_socket, harden_process_dumpable


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_harden_process_dumpable_returns_bool() -> None:
    result = harden_process_dumpable()
    assert isinstance(result, bool)


def test_bind_path_a_socket_creates_0700_dir_and_0600_socket(tmp_path: Path) -> None:
    sock_path = tmp_path / "private-run" / "path-a.sock"
    sock = bind_path_a_socket(sock_path)
    try:
        dir_mode = stat.S_IMODE(sock_path.parent.stat().st_mode)
        sock_mode = stat.S_IMODE(sock_path.stat().st_mode)
        assert dir_mode == 0o700
        assert sock_mode == 0o600
    finally:
        sock.close()


async def test_dual_listener_real_uvicorn_blocks_xff_and_127_0_0_2_and_keeps_0600_socket(
    tmp_path: Path,
) -> None:
    port = _free_tcp_port()
    sock_path = tmp_path / "codaf-sock" / "path-a.sock"
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
            "CODAF_PORT": str(port),
            "CODAF_PATH_A_SOCKET": str(sock_path),
        }
    )

    worker_started = asyncio.Event()
    worker_stopped = asyncio.Event()

    async def fake_worker(stop_event: asyncio.Event) -> None:
        worker_started.set()
        await stop_event.wait()
        worker_stopped.set()

    server = DualListenerServer(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
        worker_coro=fake_worker,
    )

    serve_task = asyncio.create_task(server.serve())
    try:
        await asyncio.wait_for(server.ready.wait(), timeout=5.0)
        await asyncio.wait_for(worker_started.wait(), timeout=5.0)

        # 1. Socket stays 0600 (uvicorn did NOT chmod 0666)
        assert stat.S_IMODE(sock_path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(sock_path.stat().st_mode) == 0o600

        # 2. Real TCP 127.0.0.1 + forged X-Forwarded-For is REJECTED (proxy_headers=False!)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as tcp_client:
            h = await tcp_client.get("/api/health")
            assert h.status_code == 200

            forged = await tcp_client.get(
                "/api/me",
                headers={
                    "X-Forwarded-User": "owner-42",
                    "X-Forwarded-For": "203.0.113.10",
                },
            )
            assert forged.status_code == 403

        # 3. Real TCP from 127.0.0.2 is ALSO REJECTED (full 127.0.0.0/8 blocked)
        transport_127_2 = httpx.AsyncHTTPTransport(local_address="127.0.0.2")
        async with httpx.AsyncClient(
            transport=transport_127_2,
            base_url=f"http://127.0.0.1:{port}",
        ) as c2:
            r2 = await c2.get("/api/me", headers={"X-Forwarded-User": "owner-42"})
            assert r2.status_code == 403

        # 4. Real Unix socket serves Path A and returns 404 on privileged routes
        uds_transport = httpx.AsyncHTTPTransport(uds=str(sock_path))
        async with httpx.AsyncClient(
            transport=uds_transport,
            base_url="http://path-a.local",
        ) as uds_client:
            ok = await uds_client.get(
                "/path-a/factories",
                headers={"X-Forwarded-User": "owner-42"},
            )
            assert ok.status_code == 200
            assert ok.json()["principal"] == "loopback_cli"

            priv = await uds_client.get(
                "/api/me",
                headers={"X-Forwarded-User": "owner-42"},
            )
            assert priv.status_code == 404
    finally:
        server.request_shutdown()
        await asyncio.wait_for(serve_task, timeout=5.0)
        assert worker_stopped.is_set()
        assert not sock_path.exists()
