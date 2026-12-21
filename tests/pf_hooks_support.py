"""Test helpers (#140): load the stdlib-only hook scripts straight from their source files."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

HOOKS_SRC = (
    Path(__file__).resolve().parents[1] / "backend" / "codaf" / "execution" / "worker_bootstrap"
    / "hooks"
)


def load_hook(stem: str) -> ModuleType:
    """Import ``hooks/<stem>.py`` as a fresh module (the installed scripts have no package)."""
    if str(HOOKS_SRC) not in sys.path:
        sys.path.insert(0, str(HOOKS_SRC))
    spec = importlib.util.spec_from_file_location(f"_pf_test_{stem}", HOOKS_SRC / f"{stem}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def guard_config(tmp_path: Path, **overrides: object) -> dict[str, object]:
    """A guard.json body like the bootstrap writes, pointing at ``tmp_path`` for logs."""
    run_folder = tmp_path / "run"
    run_folder.mkdir(exist_ok=True)
    cfg: dict[str, object] = {
        "attempt_id": "a1",
        "workspace_host": "https://example.cloud.databricks.com",
        "warehouse_id": "abcdef0123456789",
        "judge_model": "system.ai.claude-haiku-5-5",
        "databricks_cli": "/usr/bin/false",
        # Test-only: the fake CLI is owned by the test user, not root.
        "databricks_cli_trust_any_owner": True,
        "run_folder": str(run_folder),
        "protected_paths": ["/Workspace/Users/owner@example.com/.bundle", "/Workspace/Apps/pf"],
        "lakebase_hosts": ["instance-1234.database.example.com"],
        "untrusted_roots": ["/workspace", "/tmp", "/Workspace", "/Volumes"],
        "repo_roots": ["/workspace/codaf/repo"],
        "injection_block_threshold": 0.9,
        "injection_flag_threshold": 0.8,
    }
    cfg.update(overrides)
    return cfg


def write_config(tmp_path: Path, cfg: dict[str, object]) -> Path:
    path = tmp_path / "guard.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


FAKE_TOKEN = "fake-token-never-printed-0123456789"


def fake_cli(tmp_path: Path, *, token: str = FAKE_TOKEN, exit_code: int = 0) -> Path:
    """A stand-in ``databricks`` that answers ``auth describe`` like the real CLI."""
    path = tmp_path / "fake-databricks"
    body = json.dumps({"details": {"configuration": {"token": {"value": token}}}})
    path.write_text(
        f"#!/bin/sh\nprintf '%s' '{body}'\nexit {exit_code}\n", encoding="utf-8"
    )
    path.chmod(0o755)
    return path


class FakeGateway:
    """Local HTTP stand-in for ``/ai-gateway/anthropic/v1/messages`` and the SQL statements API.

    ``judge_text`` is the model's reply text and ``judge_stop_reason`` its ``stop_reason``;
    ``statement`` is the full statements response body (or an int HTTP status). Every request
    is recorded (path, headers, JSON body).
    """

    def __init__(self) -> None:
        import http.server
        import threading

        self.requests: list[tuple[str, dict[str, str], dict[str, object]]] = []
        self.judge_text = '{"decision": "allow", "reason": "ok"}'
        self.judge_stop_reason = "end_turn"
        self.statement: dict[str, object] | int = statement_result(0.0)
        gateway = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                gateway.requests.append((self.path, dict(self.headers.items()), body))
                if self.path.endswith("/v1/messages"):
                    out: object = {
                        "content": [{"type": "text", "text": gateway.judge_text}],
                        "stop_reason": gateway.judge_stop_reason,
                    }
                    status = 200
                elif isinstance(gateway.statement, int):
                    out, status = {"error_code": "X"}, gateway.statement
                else:
                    out, status = gateway.statement, 200
                raw = json.dumps(out).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args: object) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def statement_result(probability: float) -> dict[str, object]:
    answer = {
        "error_message": None,
        "response": {"answers": {"injection": {"probability": probability, "type": "noul"}}},
    }
    return {
        "statement_id": "s1",
        "status": {"state": "SUCCEEDED"},
        "result": {"data_array": [[json.dumps(answer)]]},
    }


def run_hook(
    stem: str, payload: object, config: Path, approved: Path, *, timeout: float = 30
) -> tuple[int, str, str]:
    """Run ``hooks/<stem>.py`` the way the agent does: ``python3 -I`` with JSON on stdin."""
    import subprocess

    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(HOOKS_SRC / f"{stem}.py"), "--config", str(config),
         "--approved", str(approved)],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        env={"PATH": "/usr/bin:/bin"},
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr
