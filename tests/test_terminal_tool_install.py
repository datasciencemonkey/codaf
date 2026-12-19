"""TDD tests for rootless, checksum-verified Browser Terminal tool installs (#120)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import tarfile
import zipfile
from pathlib import Path

import pytest

from codaf.terminal.tool_install import (
    DATABRICKS_CLI_VERSION,
    ToolInstallError,
    find_databricks_cli,
    install_claude_native,
    install_codex_release,
    install_databricks_cli,
    linux_release_arch,
    parse_semver,
    parse_sha256sums,
)

pytestmark = pytest.mark.terminal


def _cli_zip(payload: bytes = b"#!/bin/sh\necho 'Databricks CLI v1.31.0'\n") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("README.md", "readme")
        zf.writestr("databricks", payload)
    return buf.getvalue()


class _FakeNet:
    """Injectable downloader/fetcher pair that never touches the network."""

    def __init__(self, blobs: dict[str, bytes]) -> None:
        self.blobs = blobs
        self.urls: list[str] = []

    async def fetch_text(self, url: str) -> str:
        self.urls.append(url)
        if url not in self.blobs:
            raise ToolInstallError(f"404 {url}")
        return self.blobs[url].decode("utf-8")

    async def download(self, url: str, dest: Path) -> None:
        self.urls.append(url)
        if url not in self.blobs:
            raise ToolInstallError(f"404 {url}")
        dest.write_bytes(self.blobs[url])


def _cli_net(arch: str, zip_bytes: bytes, *, checksum: str | None = None) -> _FakeNet:
    v = DATABRICKS_CLI_VERSION
    base = f"https://github.com/databricks/cli/releases/download/v{v}"
    name = f"databricks_cli_{v}_linux_{arch}.zip"
    digest = checksum or hashlib.sha256(zip_bytes).hexdigest()
    sums = (
        f"{'0' * 64}  databricks_cli_{v}_darwin_arm64.zip\n"
        f"{digest}  {name}\n"
    )
    return _FakeNet(
        {f"{base}/{name}": zip_bytes, f"{base}/databricks_cli_{v}_SHA256SUMS": sums.encode()}
    )


@pytest.mark.parametrize(
    ("machine", "expected"),
    [("x86_64", "amd64"), ("AMD64", "amd64"), ("aarch64", "arm64"), ("arm64", "arm64")],
)
def test_linux_release_arch_maps_machine_names(machine: str, expected: str) -> None:
    assert linux_release_arch(machine) == expected


def test_linux_release_arch_rejects_unsupported_machine() -> None:
    with pytest.raises(ToolInstallError):
        linux_release_arch("riscv64")


def test_parse_sha256sums_and_semver() -> None:
    sums = parse_sha256sums(f"{'a' * 64}  foo.zip\n{'b' * 64} *bar.zip\n\ngarbage\n")
    assert sums == {"foo.zip": "a" * 64, "bar.zip": "b" * 64}
    assert parse_semver("Databricks CLI v1.31.0") == (1, 31, 0)
    assert parse_semver("nonsense") is None


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
async def test_install_databricks_cli_rootless_verified_zip(tmp_path: Path, machine: str) -> None:
    arch = linux_release_arch(machine)
    net = _cli_net(arch, _cli_zip())
    dest = await install_databricks_cli(
        home_dir=tmp_path,
        download=net.download,
        fetch_text=net.fetch_text,
        machine=machine,
    )
    assert dest == tmp_path / ".local" / "bin" / "databricks"
    assert dest.read_bytes().startswith(b"#!/bin/sh")
    mode = stat.S_IMODE(dest.stat().st_mode)
    assert mode & stat.S_IXUSR
    assert not mode & stat.S_IWOTH
    # Only official GitHub release assets for the mapped arch are fetched -- no sudo, no sh pipe
    release_prefix = "https://github.com/databricks/cli/releases/download/"
    assert all(u.startswith(release_prefix) for u in net.urls)
    assert any(u.endswith(f"_linux_{arch}.zip") for u in net.urls)
    # No temp/partial files left beside the binary
    assert sorted(p.name for p in dest.parent.iterdir()) == ["databricks"]


async def test_install_databricks_cli_rejects_checksum_mismatch(tmp_path: Path) -> None:
    net = _cli_net("amd64", _cli_zip(), checksum="f" * 64)
    with pytest.raises(ToolInstallError, match="checksum"):
        await install_databricks_cli(
            home_dir=tmp_path,
            download=net.download,
            fetch_text=net.fetch_text,
            machine="x86_64",
        )
    assert not (tmp_path / ".local" / "bin" / "databricks").exists()
    bin_dir = tmp_path / ".local" / "bin"
    assert not bin_dir.exists() or list(bin_dir.iterdir()) == []


async def test_install_databricks_cli_rejects_missing_checksum_entry(tmp_path: Path) -> None:
    v = DATABRICKS_CLI_VERSION
    base = f"https://github.com/databricks/cli/releases/download/v{v}"
    net = _FakeNet(
        {
            f"{base}/databricks_cli_{v}_linux_amd64.zip": _cli_zip(),
            f"{base}/databricks_cli_{v}_SHA256SUMS": b"",
        }
    )
    with pytest.raises(ToolInstallError, match="checksum"):
        await install_databricks_cli(
            home_dir=tmp_path, download=net.download, fetch_text=net.fetch_text, machine="x86_64"
        )
    assert not (tmp_path / ".local" / "bin" / "databricks").exists()


async def test_find_databricks_cli_skips_install_when_good_enough_cli_present(
    tmp_path: Path,
) -> None:
    old_dir = tmp_path / "old"
    new_dir = tmp_path / "new"
    for d in (old_dir, new_dir):
        d.mkdir()
        exe = d / "databricks"
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
    versions = {
        str(old_dir / "databricks"): "Databricks CLI v0.18.0",
        str(new_dir / "databricks"): "Databricks CLI v1.29.0",
    }

    async def _probe(path: str) -> str | None:
        return versions.get(path)

    search = os.pathsep.join([str(old_dir), str(new_dir)])
    found = await find_databricks_cli(search_path=search, probe=_probe, minimum=(1, 11, 0))
    assert found is not None
    assert found[0] == str(new_dir / "databricks")
    assert found[1] == (1, 29, 0)

    too_old = await find_databricks_cli(
        search_path=str(old_dir), probe=_probe, minimum=(1, 11, 0)
    )
    assert too_old is None


def _codex_package(triple: str, *, evil: bool = False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        members = {
            "bin/codex": b"#!/bin/sh\necho codex-cli 0.178.0\n",
            "codex-resources/bwrap": b"bwrap",
        }
        if evil:
            members["../../escape"] = b"pwned"
        for name, data in members.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


async def test_install_codex_release_fallback_pinned_and_sha256sums_verified(
    tmp_path: Path,
) -> None:
    from codaf.terminal.tool_install import CODEX_FALLBACK_VERSION

    triple = "x86_64-unknown-linux-musl"
    pkg = _codex_package(triple)
    base = f"https://github.com/openai/codex/releases/download/rust-v{CODEX_FALLBACK_VERSION}"
    sums_url = f"{base}/codex-package_SHA256SUMS"
    pkg_url = f"{base}/codex-package-{triple}.tar.gz"
    net = _FakeNet(
        {
            sums_url: (
                f"{hashlib.sha256(pkg).hexdigest()}  codex-package-{triple}.tar.gz\n"
            ).encode(),
            pkg_url: pkg,
        }
    )
    dest = await install_codex_release(
        home_dir=tmp_path, download=net.download, fetch_text=net.fetch_text, machine="x86_64"
    )
    assert dest == tmp_path / ".local" / "bin" / "codex"
    assert b"codex-cli" in dest.read_bytes()
    assert os.access(dest, os.X_OK)
    # Whole package kept intact (codex finds its bundled resources beside the binary)
    assert (dest.resolve().parent.parent / "codex-resources" / "bwrap").is_file()
    # No GitHub API (rate-limited on shared egress IPs): only release download URLs
    assert all(u.startswith("https://github.com/openai/codex/releases/download/") for u in net.urls)

    net.blobs[sums_url] = f"{'0' * 64}  codex-package-{triple}.tar.gz\n".encode()
    dest.unlink()
    with pytest.raises(ToolInstallError, match="checksum"):
        await install_codex_release(
            home_dir=tmp_path, download=net.download, fetch_text=net.fetch_text,
            machine="x86_64",
        )
    assert not dest.exists()


async def test_install_codex_release_rejects_path_traversal(tmp_path: Path) -> None:
    from codaf.terminal.tool_install import CODEX_FALLBACK_VERSION

    triple = "aarch64-unknown-linux-musl"
    pkg = _codex_package(triple, evil=True)
    base = f"https://github.com/openai/codex/releases/download/rust-v{CODEX_FALLBACK_VERSION}"
    net = _FakeNet(
        {
            f"{base}/codex-package_SHA256SUMS": (
                f"{hashlib.sha256(pkg).hexdigest()}  codex-package-{triple}.tar.gz\n"
            ).encode(),
            f"{base}/codex-package-{triple}.tar.gz": pkg,
        }
    )
    home = tmp_path / "home"
    with pytest.raises(ToolInstallError):
        await install_codex_release(
            home_dir=home, download=net.download, fetch_text=net.fetch_text, machine="aarch64"
        )
    assert not any(p.name == "escape" for p in tmp_path.rglob("escape"))
    assert not (home / ".local" / "bin" / "codex").exists()


async def test_install_claude_native_fallback_verifies_manifest_checksum(tmp_path: Path) -> None:
    base = "https://downloads.claude.ai/claude-code-releases"
    binary = b"\x7fELF fake claude 2.1.351"
    manifest = {
        "version": "2.1.351",
        "platforms": {
            "linux-arm64": {"binary": "claude", "checksum": hashlib.sha256(binary).hexdigest()},
        },
    }
    net = _FakeNet(
        {
            f"{base}/latest": b"2.1.351\n",
            f"{base}/2.1.351/manifest.json": json.dumps(manifest).encode(),
            f"{base}/2.1.351/linux-arm64/claude": binary,
        }
    )
    dest = await install_claude_native(
        home_dir=tmp_path, download=net.download, fetch_text=net.fetch_text, machine="aarch64",
        musl=False,
    )
    assert dest == tmp_path / ".local" / "bin" / "claude"
    assert dest.read_bytes() == binary
    assert os.access(dest, os.X_OK)

    manifest["platforms"]["linux-arm64"]["checksum"] = "1" * 64
    net.blobs[f"{base}/2.1.351/manifest.json"] = json.dumps(manifest).encode()
    dest.unlink()
    with pytest.raises(ToolInstallError, match="checksum"):
        await install_claude_native(
            home_dir=tmp_path, download=net.download, fetch_text=net.fetch_text,
            machine="aarch64", musl=False,
        )
    assert not dest.exists()


async def test_default_downloaders_use_system_trust_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same CA trust as curl/uv/npm (system bundle), so TLS-intercepting egress still works."""
    import ssl

    import httpx

    from codaf.terminal import tool_install

    seen: list[object] = []

    class _Client:
        def __init__(self, **kwargs: object) -> None:
            seen.append(kwargs.get("verify"))
            raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    with pytest.raises(ToolInstallError):
        await tool_install.httpx_fetch_text("https://example.invalid/x")
    with pytest.raises(ToolInstallError):
        await tool_install.httpx_download("https://example.invalid/x", tmp_path / "x")
    assert len(seen) == 2
    assert all(isinstance(v, ssl.SSLContext) for v in seen)
    assert all(v.verify_mode == ssl.CERT_REQUIRED for v in seen)  # type: ignore[union-attr]


async def test_codex_traversal_rejected_even_without_tarfile_data_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review #5: Python 3.11 < 3.11.4 has no tarfile data filter; stay safe there too."""
    from codaf.terminal import tool_install

    monkeypatch.setattr(tool_install, "_HAS_TAR_DATA_FILTER", False)
    await test_install_codex_release_rejects_path_traversal(tmp_path)


async def test_codex_package_installs_without_tarfile_data_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codaf.terminal import tool_install

    monkeypatch.setattr(tool_install, "_HAS_TAR_DATA_FILTER", False)
    await test_install_codex_release_fallback_pinned_and_sha256sums_verified(tmp_path)
