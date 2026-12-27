"""Single-process dual-listener ASGI server (main TCP + pre-bound 0600 Unix socket)."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import logging
import os
import signal
import socket
import sys
import time
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path

import uvicorn

from codaf.api.path_a_app import create_path_a_app
from codaf.app import create_main_app
from codaf.auth.cred_key import SecretsBackend
from codaf.auth.install_owner import CreatorLookup, InstallOwnerBinding
from codaf.auth.middleware import JwksVerifier
from codaf.config import Settings, load_settings
from codaf.protocols import CredentialBroker

logger = logging.getLogger(__name__)

PR_SET_DUMPABLE = 4
WorkerCoroutine = Callable[[asyncio.Event], Awaitable[None]]


def harden_process_dumpable() -> bool:
    """Best-effort Linux prctl(PR_SET_DUMPABLE, 0) to harden /proc/<pid>/environ."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        rc = int(libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0))
        return rc == 0
    except OSError:
        return False


def bind_path_a_socket(sock_path: Path | str) -> socket.socket:
    """Pre-bind a 0600 Unix socket inside a 0700 directory so uvicorn cannot chmod 0666."""
    target = Path(sock_path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target.parent, 0o700)
    if target.exists():
        target.unlink()

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o077)
    try:
        sock.bind(str(target))
        os.chmod(target, 0o600)
        sock.listen(128)
        sock.setblocking(False)
    except Exception:
        sock.close()
        raise
    finally:
        os.umask(old_umask)
    return sock


class _NoSignalUvicornServer(uvicorn.Server):
    """Uvicorn server whose signal handling is delegated to the shared DualListenerServer."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


class DualListenerServer:
    """Runs the main TCP app, 6-route Path A Unix-socket app, and worker on one asyncio loop.

    Without ``settings.developer_mode`` (the validation app, #373) there is only the TCP app:
    ``path_a_app`` is None, no socket is bound, and ``serve_app`` passes no worker.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        broker: CredentialBroker | None = None,
        jwks_verifier: JwksVerifier | None = None,
        worker_coro: WorkerCoroutine | None = None,
        install_owner: InstallOwnerBinding | None = None,
    ) -> None:
        self.settings = load_settings() if settings is None else settings
        # One binding for both listeners: Path A acts for the same owner, and is closed until
        # the install is claimed (#189)
        binding = install_owner or InstallOwnerBinding.from_settings(self.settings)
        self.main_app = create_main_app(
            settings=self.settings,
            broker=broker,
            jwks_verifier=jwks_verifier,
            install_owner=binding,
        )
        self.path_a_app = (
            create_path_a_app(settings=self.settings, broker=broker, install_owner=binding)
            if self.settings.developer_mode
            else None
        )
        self._worker_coro = worker_coro
        self._stop_event = asyncio.Event()
        self.ready = asyncio.Event()

        self._tcp_server = _NoSignalUvicornServer(
            uvicorn.Config(
                self.main_app,
                host=self.settings.bind_host,
                port=self.settings.bind_port,
                proxy_headers=False,
                timeout_graceful_shutdown=8,
                log_level="warning",
            )
        )
        self._uds_server = (
            _NoSignalUvicornServer(
                uvicorn.Config(
                    self.path_a_app,
                    proxy_headers=False,
                    timeout_graceful_shutdown=8,
                    log_level="warning",
                )
            )
            if self.path_a_app is not None
            else None
        )

    def request_shutdown(self) -> None:
        """Signal both ASGI servers and the background worker to shut down cleanly."""
        self._tcp_server.should_exit = True
        if self._uds_server is not None:
            self._uds_server.should_exit = True
        self._stop_event.set()

    async def serve(self) -> None:
        dumpable_ok = harden_process_dumpable()
        non_root = os.getuid() != 0
        hardened = dumpable_ok and non_root
        self.main_app.state.process_hardened = hardened
        self.main_app.state.enforce_process_hardening = not self.settings.dev_mode
        if not hardened and not self.settings.dev_mode:
            logger.warning(
                "Process isolation degraded (prctl_ok=%s, non_root=%s); PTY/Omnigent gated",
                dumpable_ok,
                non_root,
            )
        sock_path = Path(self.settings.path_a_socket)
        unix_sock = bind_path_a_socket(sock_path) if self._uds_server is not None else None

        async def _supervised_worker() -> None:
            assert self._worker_coro is not None
            backoff = 0.1
            while not self._stop_event.is_set():
                try:
                    await self._worker_coro(self._stop_event)
                    return
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    logger.exception(
                        "Worker task crashed; restarting after %.2fs: %s", backoff, exc
                    )
                    worker_obj = getattr(self.main_app.state, "worker", None)
                    if worker_obj is not None:
                        worker_obj.degraded_reason = f"worker_crash:{type(exc).__name__}"
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                    backoff = min(backoff * 2.0, 5.0)

        tcp_task = asyncio.create_task(self._tcp_server.serve(), name="codaf-tcp")
        servers = [self._tcp_server]
        asgi_tasks: list[asyncio.Task[object]] = [tcp_task]
        if self._uds_server is not None and unix_sock is not None:
            servers.append(self._uds_server)
            asgi_tasks.append(
                asyncio.create_task(
                    self._uds_server.serve(sockets=[unix_sock]), name="codaf-path-a-uds"
                )
            )
        worker_task = (
            asyncio.create_task(_supervised_worker(), name="codaf-worker")
            if self._worker_coro is not None
            else None
        )

        async def _wait_ready() -> None:
            while not all(server.started for server in servers):
                if any(task.done() for task in asgi_tasks) or self._stop_event.is_set():
                    return
                await asyncio.sleep(0.02)
            self.ready.set()

        ready_task = asyncio.create_task(_wait_ready(), name="codaf-ready")

        shutdown_deadline: float | None = None
        try:
            done, _ = await asyncio.wait(asgi_tasks, return_when=asyncio.FIRST_COMPLETED)
            shutdown_deadline = time.monotonic() + 10.0
            self.request_shutdown()
            all_tasks = list(asgi_tasks)
            if worker_task is not None:
                all_tasks.append(worker_task)
            remaining = max(0.5, shutdown_deadline - time.monotonic())
            try:
                await asyncio.wait_for(
                    asyncio.gather(*all_tasks, return_exceptions=True),
                    timeout=min(8.5, remaining),
                )
            except TimeoutError:
                for t in all_tasks:
                    if not t.done():
                        t.cancel()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        asyncio.gather(*all_tasks, return_exceptions=True),
                        timeout=max(0.2, shutdown_deadline - time.monotonic()),
                    )
            for finished in done:
                exc = finished.exception()
                if exc is not None:
                    raise exc
        finally:
            ready_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await ready_task
            deadline = shutdown_deadline or (time.monotonic() + 10.0)
            # Cleanly terminate active PTYs, Omnigent & A2UI tasks within single 10s budget (B6)
            term_mgr = getattr(self.main_app.state, "terminal_manager", None)
            if term_mgr is not None:
                for sess in list(term_mgr.list_sessions()):
                    rem = max(0.1, deadline - time.monotonic())
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(
                            term_mgr.close_session(str(sess["session_id"])),
                            timeout=min(1.0, rem),
                        )
            omni_sup = getattr(self.main_app.state, "omnigent_supervisor", None)
            if omni_sup is not None:
                rem = max(0.1, deadline - time.monotonic())
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(omni_sup.stop(), timeout=min(2.0, rem))
            a2ui_tasks = getattr(self.main_app.state, "a2ui_turn_tasks", None)
            if a2ui_tasks:
                for t in list(a2ui_tasks):
                    t.cancel()
                rem = max(0.1, deadline - time.monotonic())
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(
                        asyncio.gather(*list(a2ui_tasks), return_exceptions=True),
                        timeout=min(1.0, rem),
                    )
            if unix_sock is not None:
                unix_sock.close()
                if sock_path.exists():
                    with contextlib.suppress(OSError):
                        sock_path.unlink()


async def serve_app(
    settings: Settings,
    dsn: str | None,
    *,
    creator_lookup: CreatorLookup | None = None,
    secrets_backend: SecretsBackend | None = None,
    jwks_verifier: JwksVerifier | None = None,
    on_server: Callable[[DualListenerServer], None] | None = None,
) -> None:
    """Boot the runtime (when there is a database) and serve until shutdown.

    Without a credential-encryption key (#195) the server still starts, but locked: every route
    except health and the claim screen answers 403, a configured owner included, and the claim
    screen says what to do. It never serves without the key. A database that cannot be used stops
    the boot, so there is no screen: the log says what to do, and the error goes on.
    """
    import psycopg

    from codaf.auth.cred_key import CredKeyUnavailableError
    from codaf.auth.setup_help import DATABASE_UNREACHABLE_LOG
    from codaf.runtime import bootstrap_runtime

    async def _serve(server: DualListenerServer) -> None:
        if on_server is not None:
            on_server(server)
        await server.serve()

    if not dsn:
        await _serve(DualListenerServer(settings=settings, jwks_verifier=jwks_verifier))
        return
    async with contextlib.AsyncExitStack() as stack:
        try:
            rt = await stack.enter_async_context(
                bootstrap_runtime(
                    settings,
                    dsn=dsn,
                    # The setting, not the raw variable: developer mode off turns it off (#373)
                    enable_omnigent_host=settings.enable_omnigent_host,
                    creator_lookup=creator_lookup,
                    secrets_backend=secrets_backend,
                )
            )
        except CredKeyUnavailableError as exc:
            logger.error("Install locked: %s", exc.reason)
            locked = InstallOwnerBinding.locked(exc.reason, settings, exc.help)
            await _serve(
                DualListenerServer(
                    settings=settings, jwks_verifier=jwks_verifier, install_owner=locked
                )
            )
            return
        except (psycopg.OperationalError, psycopg.errors.InsufficientPrivilege) as exc:
            logger.error("%s (%s)", DATABASE_UNREACHABLE_LOG, type(exc).__name__)
            raise
        server = DualListenerServer(
            settings=rt.settings,
            broker=rt.broker,
            jwks_verifier=jwks_verifier,
            worker_coro=rt.run_worker_loop if rt.worker is not None else None,
            install_owner=rt.install_owner,
        )
        rt.attach_to(server.main_app, server.path_a_app)
        await _serve(server)


def main() -> None:
    """Entrypoint for `python -m codaf.server` with automatic Postgres runtime bootstrap."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    from codaf.runtime import resolve_pg_dsn

    settings = load_settings()
    dsn = resolve_pg_dsn()

    def _install_signals(server: DualListenerServer) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, server.request_shutdown)

    asyncio.run(serve_app(settings, dsn, on_server=_install_signals))


if __name__ == "__main__":
    main()
