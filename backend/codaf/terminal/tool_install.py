"""Rootless, checksum-verified installs of Browser Terminal tools into ``~/.local/bin`` (#120).

Databricks Apps containers have no ``sudo``, no ``databricks`` CLI, and a root-owned npm global
prefix. ``ug`` would otherwise run ``curl <setup-cli> | sudo sh`` and fail. Every download here
is an official release artifact, SHA-256 verified against its publisher's checksum source before
it is atomically moved into place. All network access goes through injectable callables so unit
tests never touch the network.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
import ssl
import tarfile
import tempfile
import zipfile
from collections.abc import Awaitable, Callable
from pathlib import Path

DATABRICKS_CLI_VERSION = "1.31.0"
DATABRICKS_CLI_RELEASE_BASE = "https://github.com/databricks/cli/releases/download"
# ug needs >= 1.0.0; its skills MCP needs >= 1.11.0. Anything older gets a private copy.
DATABRICKS_CLI_MIN_VERSION: tuple[int, int, int] = (1, 11, 0)
CODEX_RELEASE_BASE = "https://github.com/openai/codex/releases/download"
# >= ug 0.2.5's MINIMUM_CODEX_VERSION (0.156.0); only used when npm is unavailable.
CODEX_FALLBACK_VERSION = "0.178.0"
CLAUDE_RELEASES_BASE = "https://downloads.claude.ai/claude-code-releases"
MAX_DOWNLOAD_BYTES = 600 * 1024 * 1024

Downloader = Callable[[str, Path], Awaitable[None]]
TextFetcher = Callable[[str], Awaitable[str]]
VersionProbe = Callable[[str], Awaitable[str | None]]

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


class ToolInstallError(RuntimeError):
    """A tool could not be installed; the message is short and safe to show the owner."""


def linux_release_arch(machine: str | None = None) -> str:
    """Map ``platform.machine()`` to the ``amd64`` / ``arm64`` release asset suffix."""
    raw = (machine if machine is not None else platform.machine()).strip().lower()
    if raw in {"x86_64", "amd64"}:
        return "amd64"
    if raw in {"aarch64", "arm64"}:
        return "arm64"
    raise ToolInstallError(f"Unsupported CPU architecture: {raw or 'unknown'}")


def parse_sha256sums(text: str) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) != 2:
            continue
        digest, name = parts[0].lower(), parts[1].lstrip("*")
        if _SHA256_RE.match(digest):
            sums[name] = digest
    return sums


def parse_semver(text: str | None) -> tuple[int, int, int] | None:
    match = _SEMVER_RE.search(text or "")
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify(path: Path, expected: str | None, label: str) -> None:
    want = (expected or "").strip().lower()
    if not _SHA256_RE.match(want):
        raise ToolInstallError(f"{label}: no published SHA-256 checksum found")
    if _sha256_file(path) != want:
        raise ToolInstallError(f"{label}: checksum mismatch (download rejected)")


def _install_file_atomically(src: Path, dest: Path) -> Path:
    """Copy ``src`` beside ``dest`` (same filesystem), chmod 0755, then atomically rename."""
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
            shutil.copyfileobj(inp, out, 1024 * 1024)
        os.chmod(tmp_name, 0o755)  # noqa: S103 - owner-writable executable, like any CLI
        os.replace(tmp_name, dest)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return dest


def _extract_zip_member(archive: Path, member: str, out: Path) -> None:
    try:
        with zipfile.ZipFile(archive) as zf, zf.open(member) as inp, out.open("wb") as fh:
            shutil.copyfileobj(inp, fh, 1024 * 1024)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ToolInstallError("Databricks CLI: release archive is malformed") from exc


_HAS_TAR_DATA_FILTER = hasattr(tarfile, "data_filter")


def _safe_extract_tar(archive: Path, dest: Path) -> None:
    """Extract with the stdlib ``data`` filter, or an equivalent check on Python < 3.11.4."""
    with tarfile.open(archive, mode="r:gz") as tf:
        if _HAS_TAR_DATA_FILTER:
            tf.extractall(dest, filter="data")
            return
        root = dest.resolve()
        members = tf.getmembers()
        for m in members:
            target = (dest / m.name).resolve()
            if not (m.isfile() or m.isdir()) or not target.is_relative_to(root):
                raise tarfile.TarError(f"unsafe archive member: {m.name}")
        tf.extractall(dest, members=members)  # noqa: S202 - every member validated above


def _local_bin(home_dir: Path) -> Path:
    return home_dir / ".local" / "bin"


async def find_databricks_cli(
    *,
    search_path: str,
    probe: VersionProbe,
    minimum: tuple[int, int, int] = DATABRICKS_CLI_MIN_VERSION,
) -> tuple[str, tuple[int, int, int]] | None:
    """Newest ``databricks`` on ``search_path`` meeting ``minimum``, or None."""
    best: tuple[str, tuple[int, int, int]] | None = None
    seen: set[str] = set()
    for directory in search_path.split(os.pathsep):
        if not directory:
            continue
        candidate = os.path.join(directory, "databricks")
        real = os.path.realpath(candidate)
        if real in seen or not os.path.isfile(candidate) or not os.access(candidate, os.X_OK):
            continue
        seen.add(real)
        version = parse_semver(await probe(candidate))
        if version is None or version < minimum:
            continue
        if best is None or version > best[1]:
            best = (candidate, version)
    return best


async def install_databricks_cli(
    *,
    home_dir: Path,
    download: Downloader,
    fetch_text: TextFetcher,
    version: str = DATABRICKS_CLI_VERSION,
    machine: str | None = None,
) -> Path:
    """Install the official Databricks CLI release zip into ``~/.local/bin/databricks``."""
    arch = linux_release_arch(machine)
    base = f"{DATABRICKS_CLI_RELEASE_BASE}/v{version}"
    asset = f"databricks_cli_{version}_linux_{arch}.zip"
    sums = parse_sha256sums(await fetch_text(f"{base}/databricks_cli_{version}_SHA256SUMS"))
    with tempfile.TemporaryDirectory(prefix="codaf-dbcli-") as tmp:
        archive = Path(tmp) / asset
        await download(f"{base}/{asset}", archive)
        # Hashing/unzipping ~100 MB runs off the event loop serving HTTP, WS & the sidecar.
        await asyncio.to_thread(_verify, archive, sums.get(asset), "Databricks CLI")
        member = Path(tmp) / "databricks"
        await asyncio.to_thread(_extract_zip_member, archive, "databricks", member)
        return await asyncio.to_thread(
            _install_file_atomically, member, _local_bin(home_dir) / "databricks"
        )


def _codex_triple(machine: str | None) -> str:
    arch = linux_release_arch(machine)
    return "x86_64-unknown-linux-musl" if arch == "amd64" else "aarch64-unknown-linux-musl"


async def install_codex_release(
    *,
    home_dir: Path,
    download: Downloader,
    fetch_text: TextFetcher,
    machine: str | None = None,
    version: str = CODEX_FALLBACK_VERSION,
) -> Path:
    """Fallback when npm is absent: pinned official Codex release package, SHA256SUMS-verified.

    Uses release *download* URLs only: the GitHub REST API is rate limited (60/h) per shared
    egress IP. The package is extracted intact (``bin/codex`` + bundled ``codex-resources``)
    under ``~/.local/share/codaf/codex-<version>`` and symlinked into ``~/.local/bin``.
    """
    triple = _codex_triple(machine)
    base = f"{CODEX_RELEASE_BASE}/rust-v{version}"
    asset = f"codex-package-{triple}.tar.gz"
    sums = parse_sha256sums(await fetch_text(f"{base}/codex-package_SHA256SUMS"))
    install_root = home_dir / ".local" / "share" / "codaf" / f"codex-{version}"
    with tempfile.TemporaryDirectory(prefix="codaf-codex-") as tmp:
        archive = Path(tmp) / asset
        await download(f"{base}/{asset}", archive)
        await asyncio.to_thread(_verify, archive, sums.get(asset), "Codex")
        staging = Path(tmp) / "pkg"
        staging.mkdir()
        try:
            # Rejects traversal, links pointing outside, and device nodes.
            await asyncio.to_thread(_safe_extract_tar, archive, staging)
        except (tarfile.TarError, OSError) as exc:
            raise ToolInstallError("Codex: release archive is malformed or unsafe") from exc
        if not (staging / "bin" / "codex").is_file():
            raise ToolInstallError("Codex: release archive is missing bin/codex")

        def _place() -> None:
            install_root.parent.mkdir(parents=True, exist_ok=True)
            if install_root.exists():
                shutil.rmtree(install_root)
            shutil.move(str(staging), str(install_root))

        await asyncio.to_thread(_place)
    target = install_root / "bin" / "codex"
    os.chmod(target, 0o755)  # noqa: S103 - owner-writable executable, like any CLI
    link = _local_bin(home_dir) / "codex"
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp_link = link.with_name(f".codex.{os.getpid()}.lnk")
    with contextlib.suppress(FileNotFoundError):
        tmp_link.unlink()
    tmp_link.symlink_to(target)
    os.replace(tmp_link, link)
    return link


def _is_musl() -> bool:
    libs = ("/lib/libc.musl-x86_64.so.1", "/lib/libc.musl-aarch64.so.1")
    return any(Path(p).exists() for p in libs)


async def install_claude_native(
    *,
    home_dir: Path,
    download: Downloader,
    fetch_text: TextFetcher,
    machine: str | None = None,
    musl: bool | None = None,
) -> Path:
    """Fallback when npm is absent: official Claude Code native binary, manifest-verified."""
    arch = "x64" if linux_release_arch(machine) == "amd64" else "arm64"
    plat = f"linux-{arch}{'-musl' if (_is_musl() if musl is None else musl) else ''}"
    version = (await fetch_text(f"{CLAUDE_RELEASES_BASE}/latest")).strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?", version):
        raise ToolInstallError("Claude Code: unexpected release version")
    try:
        manifest = json.loads(await fetch_text(f"{CLAUDE_RELEASES_BASE}/{version}/manifest.json"))
        checksum = str(manifest["platforms"][plat]["checksum"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ToolInstallError(f"Claude Code: no published checksum for {plat}") from exc
    with tempfile.TemporaryDirectory(prefix="codaf-claude-") as tmp:
        binary = Path(tmp) / "claude"
        await download(f"{CLAUDE_RELEASES_BASE}/{version}/{plat}/claude", binary)
        await asyncio.to_thread(_verify, binary, checksum, "Claude Code")
        return await asyncio.to_thread(
            _install_file_atomically, binary, _local_bin(home_dir) / "claude"
        )


def _system_tls() -> ssl.SSLContext:
    """System CA bundle (what curl/uv/npm use) so TLS-intercepting egress proxies still verify."""
    return ssl.create_default_context()


async def httpx_fetch_text(url: str) -> str:
    """Default small-text fetcher (HTTPS only, redirects followed)."""
    import httpx

    if not url.startswith("https://"):
        raise ToolInstallError("Refusing non-HTTPS download")
    try:
        async with httpx.AsyncClient(
            follow_redirects=True, timeout=30.0, verify=_system_tls()
        ) as client:
            resp = await client.get(url, headers={"Accept": "application/json, text/plain"})
            resp.raise_for_status()
            return resp.text
    except httpx.HTTPError as exc:
        raise ToolInstallError(f"Download failed ({type(exc).__name__})") from exc


async def httpx_download(url: str, dest: Path) -> None:
    """Default streaming downloader with a hard size cap (HTTPS only, redirects followed)."""
    import httpx

    if not url.startswith("https://"):
        raise ToolInstallError("Refusing non-HTTPS download")
    total = 0
    try:
        async with (
            httpx.AsyncClient(
                follow_redirects=True, timeout=120.0, verify=_system_tls()
            ) as client,
            client.stream("GET", url) as resp,
        ):
            resp.raise_for_status()
            with dest.open("wb") as fh:
                async for chunk in resp.aiter_bytes(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise ToolInstallError("Download exceeded size limit")
                    fh.write(chunk)
    except httpx.HTTPError as exc:
        raise ToolInstallError(f"Download failed ({type(exc).__name__})") from exc


__all__ = [
    "DATABRICKS_CLI_MIN_VERSION",
    "CODEX_FALLBACK_VERSION",
    "DATABRICKS_CLI_VERSION",
    "ToolInstallError",
    "find_databricks_cli",
    "httpx_download",
    "httpx_fetch_text",
    "install_claude_native",
    "install_codex_release",
    "install_databricks_cli",
    "linux_release_arch",
    "parse_semver",
    "parse_sha256sums",
]
