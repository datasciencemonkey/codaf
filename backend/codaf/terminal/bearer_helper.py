"""Stdlib-only helper invoked by `ug` via DATABRICKS_BEARER_COMMAND over CoDAF's 0600 UDS."""

from __future__ import annotations

import os
import socket
import sys


def fetch_bearer(socket_path: str, *, timeout: float = 5.0) -> str:
    """Connect to CoDAF's 0600 Unix-socket bearer sidecar and return the current bearer token."""
    cleaned = socket_path.strip()
    if not cleaned:
        raise RuntimeError("CODAF_BEARER_SOCKET is not set")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(cleaned)
        sock.sendall(b"GET\n")
        chunks: list[bytes] = []
        while True:
            buf = sock.recv(4096)
            if not buf:
                break
            chunks.append(buf)
            if b"\n" in buf:
                break
    line = b"".join(chunks).decode("utf-8", errors="replace").splitlines()
    if not line:
        raise RuntimeError("Empty response from CoDAF bearer sidecar")
    first = line[0]
    if first.startswith("OK "):
        token = first[3:].strip()
        if token:
            return token
    reason = first[4:].strip() if first.startswith("ERR ") else "unexpected response"
    raise RuntimeError(f"CoDAF bearer sidecar refused request: {reason}")


def main() -> int:
    sock_path = os.environ.get("CODAF_BEARER_SOCKET", "")
    try:
        token = fetch_bearer(sock_path)
    except Exception as exc:
        sys.stderr.write(f"codaf-ug-bearer: {exc}\n")
        return 1
    sys.stdout.write(f"{token}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
