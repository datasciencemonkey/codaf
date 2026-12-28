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
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from pathlib import Path

import uvicorn

from codaf.app import create_main_app
from codaf.auth.cred_key import SecretsBackend
from codaf.auth.install_owner import CreatorLookup, InstallOwnerBinding
from codaf.auth.middleware import JwksVerifier
from codaf.config import Settings, load_settings
from codaf.editions import load_parts
from codaf.protocols import CredentialBroker
from codaf.tasks import stop_tasks

logger = logging.getLogger(__name__)

PR_SET_DUMPABLE = 4
# Databricks Apps kills the app 15 s after it asks it to stop
EXIT_SECONDS = 14.0
BackgroundCoroutine = Callable[[asyncio.Event], Awaitable[None]]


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
    """Runs the main TCP app, the 6-route Path A Unix-socket app and each part's background work
    on one asyncio loop.

    ``background`` maps a task name to what it runs (``codaf.part.PartRuntime.run``). Only the
    developer part has a Path A app: without it (the validation app, #373) ``path_a_app`` is None
    and no socket is bound.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        broker: CredentialBroker | None = None,
        jwks_verifier: JwksVerifier | None = None,
        background: Mapping[str, BackgroundCoroutine] | None = None,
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
        path_a = next((p.path_a_app for p in load_parts(self.settings) if p.path_a_app), None)
        self.path_a_app = (
            path_a(settings=self.settings, broker=broker, install_owner=binding) if path_a else None
        )
        self._background = dict(background or {})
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
        """Signal both ASGI servers and the background work to shut down cleanly."""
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

        async def _supervised(name: str, run: BackgroundCoroutine) -> None:
            backoff = 0.1
            while not self._stop_event.is_set():
                try:
                    await run(self._stop_event)
                    return
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    logger.exception("%s crashed; restarting after %.2fs: %s", name, backoff, exc)
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(backoff):
                            await self._stop_event.wait()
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
        background_tasks = [
            asyncio.create_task(_supervised(name, run), name=name)
            for name, run in self._background.items()
        ]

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
            all_tasks = [*asgi_tasks, *background_tasks]
            remaining = max(0.5, shutdown_deadline - time.monotonic())
            try:
                # Here and below not wait_for: on Python 3.11 it can drop a cancel (#409)
                async with asyncio.timeout(min(8.5, remaining)):
                    await asyncio.gather(*all_tasks, return_exceptions=True)
            except TimeoutError:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(max(0.2, shutdown_deadline - time.monotonic())):
                        await stop_tasks(all_tasks)
            for finished in done:
                exc = finished.exception()
                if exc is not None:
                    raise exc
        finally:
            await stop_tasks([ready_task])
            deadline = shutdown_deadline or (time.monotonic() + 10.0)
            # Cleanly terminate active PTYs, Omnigent & A2UI tasks within single 10s budget (B6)
            term_mgr = getattr(self.main_app.state, "terminal_manager", None)
            if term_mgr is not None:
                for sess in list(term_mgr.list_sessions()):
                    rem = max(0.1, deadline - time.monotonic())
                    with contextlib.suppress(Exception):
                        async with asyncio.timeout(min(1.0, rem)):
                            await term_mgr.close_session(str(sess["session_id"]))
            omni_sup = getattr(self.main_app.state, "omnigent_supervisor", None)
            if omni_sup is not None:
                rem = max(0.1, deadline - time.monotonic())
                with contextlib.suppress(Exception):
                    # More than the 2 s it waits itself before it force-kills the host
                    async with asyncio.timeout(min(3.0, rem)):
                        await omni_sup.stop()
            a2ui_tasks = getattr(self.main_app.state, "a2ui_turn_tasks", None)
            if a2ui_tasks:
                rem = max(0.1, deadline - time.monotonic())
                with contextlib.suppress(Exception):
                    async with asyncio.timeout(min(1.0, rem)):
                        await stop_tasks(list(a2ui_tasks))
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
    screen says what to do. It never serves without the key. The same goes for a database that
    belongs to another install (#448). A database that cannot be used, or a migration that fails,
    stops the boot, so there is no screen: the log says what to do, and the error goes on. Nothing
    listens before the migrations are done, so the health check in app.yaml fails and Databricks
    can keep the version that works.
    """
    import psycopg

    from codaf.auth.cred_key import CredKeyUnavailableError
    from codaf.auth.setup_help import (
        DATABASE_OF_ANOTHER_INSTALL,
        DATABASE_UNREACHABLE_LOG,
        SetupHelp,
    )
    from codaf.db.migrations import SchemaOfAnotherInstallError
    from codaf.runtime import bootstrap_runtime

    async def _serve(server: DualListenerServer) -> None:
        if on_server is not None:
            on_server(server)
        await server.serve()

    async def _serve_locked(reason: str, words: SetupHelp) -> None:
        logger.error("Install locked: %s", reason)
        locked = InstallOwnerBinding.locked(reason, settings, words)
        await _serve(
            DualListenerServer(
                settings=settings, jwks_verifier=jwks_verifier, install_owner=locked
            )
        )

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
            await _serve_locked(exc.reason, exc.help)
            return
        except SchemaOfAnotherInstallError as exc:
            await _serve_locked(str(exc), DATABASE_OF_ANOTHER_INSTALL)
            return
        except (psycopg.OperationalError, psycopg.errors.InsufficientPrivilege) as exc:
            logger.error("%s (%s)", DATABASE_UNREACHABLE_LOG, type(exc).__name__)
            raise
        server = DualListenerServer(
            settings=rt.settings,
            broker=rt.broker,
            jwks_verifier=jwks_verifier,
            background=rt.background,
            install_owner=rt.install_owner,
        )
        rt.attach_to(server.main_app, server.path_a_app)
        await _serve(server)


def _leave_by(deadline: float, code: int) -> None:
    """End the process at ``deadline`` (monotonic) if it has not ended by itself.

    ``asyncio.run`` and the interpreter wait without a limit for tasks that ignore a cancel and
    for threads (a file check, a slow SDK call). Everything the app owns is closed by now, so
    nothing is waited for longer than the platform would have allowed.
    """

    def _leave() -> None:
        left = sorted(t.name for t in threading.enumerate() if t is not threading.current_thread())
        logger.error("Did not end by itself; leaving now. Threads left: %s", ", ".join(left))
        logging.shutdown()
        os._exit(code)

    timer = threading.Timer(max(1.0, deadline - time.monotonic()), _leave)
    timer.daemon = True
    timer.start()


def main() -> None:
    """Entrypoint for `python -m codaf.server` with automatic Postgres runtime bootstrap."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    from codaf.runtime import resolve_pg_dsn

    settings = load_settings()
    dsn = resolve_pg_dsn()
    asked_at: list[float] = []

    def _stop(server: DualListenerServer) -> None:
        asked_at.append(time.monotonic())
        server.request_shutdown()

    def _install_signals(server: DualListenerServer) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, _stop, server)

    async def _serve() -> None:
        code = 1
        try:
            await serve_app(settings, dsn, on_server=_install_signals)
            code = 0
        except Exception:
            logger.exception("The app stopped on an error")  # said even if the process then hangs
            raise
        finally:
            _leave_by((asked_at or [time.monotonic()])[0] + EXIT_SECONDS, code)

    asyncio.run(_serve())


if __name__ == "__main__":
    main()
