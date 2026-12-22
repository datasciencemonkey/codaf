#!/usr/bin/env python3
"""Spike #337: a Databricks App as a Unity Catalog MCP service (app source) for Genie One.

Live, on one workspace, with throwaway resources only:

1. Deploys ``scripts/spikes/app_mcp_spike_app`` as the app ``pf-spike-mcp-<short>``: stateless
   streamable-HTTP MCP at ``/mcp`` with one read-only ``whoami`` tool, plus an in-memory,
   redacted request report at ``/debug/requests`` (header names, safe values, cookie names,
   JWKS-checked token claims; never a token or a cookie value).
2. Calls the app's ``/mcp`` directly as the owner (the baseline), then once more with
   browser-style headers to see which reach the app.
3. Registers the app as an MCP service three ways, each under its own ``pf-spike-mcp-<short>-*``
   name in ``--schema``: the AppKit CLI (``appkit mcp register``), the Databricks CLI
   (``ai-gateway create-mcp-service --json``) and the REST API through the SDK's API client
   (``POST /api/2.1/unity-catalog/mcp-services`` with ``config.source_app``).
4. For each service this run created, calls ``/ai-gateway/mcp-services/<svc>`` as the owner (the
   path Genie One uses): ``initialize``, ``tools/list``, ``tools/call whoami``, plus the caller's
   ``user-credentials`` state, then reads which headers reached the app. With
   ``--wait-for-signin N`` it prints the one-time sign-in link and polls for up to N seconds.
5. ``finally``: deletes only what this run created (each service, the app, its workspace source
   folder), checks each is gone, and exits 1 if anything is left.

Run (about 5 minutes, mostly app compute start):
    uv run --no-sync python scripts/spikes/app_mcp_spike.py --profile 9cefok \\
        --schema <catalog>.<owner's schema> --out .factory/app-mcp-spike

The AppKit path needs ``npm install --ignore-scripts @databricks/appkit@0.117.0`` in
``--appkit-dir`` (owned by you, nothing in it group- or world-writable; checked). AppKit shells
out to ``databricks``, so the CLI runs in its own process group with a temp ``HOME`` holding a
host-only profile and the owner's OAuth access token in that child's environment only. Nothing
is written with a token: child output and errors are redacted, and the results file is refused
if it holds any token this run used or anything shaped like a JWT.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound
from databricks.sdk.service.apps import App, AppDeployment
from databricks.sdk.service.workspace import ImportFormat

APP_DIR = Path(__file__).with_name("app_mcp_spike_app")
PREFIX = "pf-spike-mcp-"
SERVICES = "/api/2.1/unity-catalog/mcp-services"
DEFAULT_CLI = Path.home() / ".cache/dbexec/databricks/latest/databricks"
DEFAULT_APPKIT = Path.home() / ".cache/pf-spike-mcp/appkit-run"
MCP_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
PROTOCOL = "2025-06-18"
JWT_SHAPE = re.compile(r"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}")
CALLER_CLAIMS = ("iss", "aud", "sub", "client_id", "scope")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def private_tree(root: Path) -> list[str]:
    """Paths under root not owned by this user, or group/world-writable (should be none)."""
    bad = []
    for dirpath, dirnames, filenames in os.walk(root):
        for name in [dirpath, *(os.path.join(dirpath, n) for n in dirnames + filenames)]:
            st = os.lstat(name)
            if st.st_uid != os.getuid() or (
                not stat.S_ISLNK(st.st_mode) and st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            ):
                bad.append(name)
    return bad


class Spike:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.w = WorkspaceClient(profile=args.profile)
        self.host = self.w.config.host.rstrip("/")
        self.short = secrets.token_hex(3)
        self.app_name = f"{PREFIX}{self.short}"
        self.catalog, self.schema = args.schema.split(".")
        self.results: dict[str, Any] = {"app": self.app_name, "schema": args.schema}
        self.services: list[str] = []  # full names of services this run created
        self.created_app = False
        self.src_path = ""  # set only once this run has created the folder
        self.app_url = ""
        self.http = httpx.Client(timeout=60.0)
        self.node = shutil.which("node") or "node"
        self._issued: set[str] = set()  # every token handed out, to keep them out of results

    # -- helpers ---------------------------------------------------------------------------
    def _auth(self) -> dict[str, str]:
        headers = dict(self.w.config.authenticate())  # fresh each call; never printed
        self._issued.add(headers["Authorization"].removeprefix("Bearer ").strip())
        return headers

    def _token(self) -> str:
        return self._auth()["Authorization"].removeprefix("Bearer ").strip()

    def _redact(self, text: str) -> str:
        for tok in self._issued:
            text = text.replace(tok, "<redacted>")
        return JWT_SHAPE.sub("<redacted-jwt>", text)

    def _leaks(self, text: str) -> bool:
        parts = {t for t in self._issued} | {t.rsplit(".", 1)[-1] for t in self._issued}
        return bool(JWT_SHAPE.search(text)) or any(p and p in text for p in parts)

    def _rest(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        """A REST call through the SDK's client; returns {ok, body} or {ok: False, error}."""
        try:
            return {"ok": True, "body": self.w.api_client.do(method, path, **kw)}
        except Exception as exc:  # the spike records every API error verbatim
            return {"ok": False, "error": self._redact(f"{type(exc).__name__}: {exc}")}

    def _absent(self, path: str) -> bool:
        got = self._rest("GET", path)
        return not got["ok"] and got["error"].startswith("NotFound")

    def _run_child(self, argv: list[str], timeout: int) -> dict[str, Any]:
        """Run a CLI child in its own process group with a temp HOME; output redacted."""
        with tempfile.TemporaryDirectory(prefix="pf-spike-mcp-home-") as tmp:
            os.chmod(tmp, 0o700)
            proc = subprocess.Popen(  # noqa: S603
                argv, cwd=tmp, env=self._cli_env(Path(tmp)), stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, start_new_session=True,
            )
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)  # the databricks grandchild holds the token
                except ProcessLookupError:
                    pass
                out, err = proc.communicate()
                err += "\n<timed out; process group killed>"
        return {"exit": proc.returncode, "stdout": self._redact(out.strip())[:3000],
                "stderr": self._redact(err.strip())[:3000]}

    def _rpc(self, url: str, method: str, msg_id: int | None, params: dict[str, Any] | None,
             session: str | None = None, extra: dict[str, str] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if msg_id is not None:
            body["id"] = msg_id
        if params is not None:
            body["params"] = params
        headers = {**self._auth(), **MCP_HEADERS, "MCP-Protocol-Version": PROTOCOL}
        if session:
            headers["Mcp-Session-Id"] = session
        headers.update(extra or {})
        resp = self.http.post(url, headers=headers, json=body)
        out: dict[str, Any] = {
            "status": resp.status_code,
            "content_type": resp.headers.get("content-type"),
            "mcp_session_id": bool(resp.headers.get("mcp-session-id")),
            "www_authenticate": resp.headers.get("www-authenticate"),
        }
        try:
            out["body"] = resp.json()
        except ValueError:
            out["body_text"] = self._redact(resp.text[:2000])
        if resp.headers.get("mcp-session-id"):
            out["_session"] = resp.headers["mcp-session-id"]
        return out

    def _mcp_conversation(self, url: str) -> dict[str, Any]:
        init = self._rpc(url, "initialize", 1, {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "pf-spike-mcp-client", "version": "0.1"},
        })
        session = init.pop("_session", None)
        out: dict[str, Any] = {"initialize": init}
        if init["status"] != 200:
            return out
        out["initialized"] = self._rpc(url, "notifications/initialized", None, None, session)
        out["tools_list"] = self._rpc(url, "tools/list", 2, {}, session)
        out["whoami"] = self._rpc(url, "tools/call", 3, {"name": "whoami", "arguments": {}},
                                  session)
        for v in out.values():
            v.pop("_session", None)
        return out

    def _app_observations(self, after_seq: int = 0) -> list[dict[str, Any]]:
        resp = self.http.get(f"{self.app_url}/debug/requests", headers=self._auth())
        resp.raise_for_status()
        return [o for o in resp.json() if o.get("seq", 0) > after_seq]

    def _last_seq(self) -> int:
        obs = self._app_observations()
        return max((o["seq"] for o in obs), default=0)

    def _cli_env(self, home: Path) -> dict[str, str]:
        bin_dir = home / "bin"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "databricks").symlink_to(self.args.cli)
        (home / ".databrickscfg").write_text(f"[{self.args.profile}]\nhost = {self.host}\n")
        (home / "tmp").mkdir(exist_ok=True)
        node_dir = os.path.dirname(self.node)
        return {
            "HOME": str(home),
            "PATH": f"{bin_dir}:{node_dir}:/usr/bin:/bin",
            "TMPDIR": str(home / "tmp"),
            "DATABRICKS_TOKEN": self._token(),  # this child only; never printed or written
        }

    def _caller_claims(self) -> dict[str, Any]:
        """The claims of the owner's own token that the app's report is compared with."""
        payload = self._token().split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        out = {k: claims.get(k) for k in CALLER_CLAIMS}
        out["lifetime_s"] = int(claims["exp"]) - int(claims["iat"])
        return out

    # -- phases ----------------------------------------------------------------------------
    def deploy(self) -> None:
        me = self.w.current_user.me().user_name
        self.results["workspace_id"] = str(self.w.get_workspace_id())
        self.results["caller_token_claims"] = self._caller_claims()
        src = f"/Workspace/Users/{me}/{self.app_name}"
        try:
            self.w.workspace.get_status(src)
            raise RuntimeError(f"{src} already exists; not touching it")
        except NotFound:
            pass
        try:
            self.w.apps.get(self.app_name)
            raise RuntimeError(f"app {self.app_name} already exists; not touching it")
        except NotFound:
            pass
        self.w.workspace.mkdirs(src)
        self.src_path = src
        for f in ("app.py", "app.yaml", "requirements.txt"):
            self.w.workspace.upload(f"{src}/{f}", (APP_DIR / f).read_bytes(),
                                    format=ImportFormat.AUTO, overwrite=True)
        log(f"creating app {self.app_name}")
        self.created_app = True  # checked absent above, so any app of this name is this run's
        self.w.apps.create(App(
            name=self.app_name,
            description="PartyFact spike #337 (throwaway; deleted by the spike)",
            user_api_scopes=["sql"],
        )).result()
        log("deploying")
        dep = self.w.apps.deploy_and_wait(self.app_name, AppDeployment(source_code_path=src))
        app = self.w.apps.get(self.app_name)
        self.app_url = app.url.rstrip("/")
        self.results["app_info"] = {
            "url": self.app_url,
            "deployment_state": str(dep.status.state) if dep.status else None,
            "compute": str(app.compute_status.state) if app.compute_status else None,
            "service_principal_client_id": app.service_principal_client_id,
            "oauth2_app_client_id": app.oauth2_app_client_id,
            "effective_user_api_scopes": app.effective_user_api_scopes,
        }
        log(f"app up at {self.app_url}")

    def direct(self) -> None:
        seq = self._last_seq()
        self.results["direct"] = self._mcp_conversation(f"{self.app_url}/mcp")
        self.results["direct_observed"] = self._app_observations(seq)
        # Which browser-style headers does the Apps proxy pass through to the app?
        seq = self._last_seq()
        self.results["direct_browserlike"] = self._rpc(
            f"{self.app_url}/mcp", "tools/call", 9, {"name": "whoami", "arguments": {}},
            extra={"Cookie": "pf_probe=1", "Origin": "https://pf-probe.invalid",
                   "Referer": "https://pf-probe.invalid/", "Sec-Fetch-Site": "cross-site",
                   "X-CoDAF-CSRF": "probe"},
        )
        self.results["direct_browserlike_observed"] = self._app_observations(seq)

    def _register(self, how: str, attempt: Any) -> None:
        """Try one registration path under a fresh name; remember the service if it now exists."""
        name = f"{self.app_name}-{how}"
        fqn = f"{self.catalog}.{self.schema}.{name}"
        path = f"{SERVICES}/{quote(fqn)}"
        if not self._absent(path):  # AppKit upserts: never let it repoint someone's service
            self.results[f"register_{how}"] = {"fqn": fqn, "skipped": "name already exists"}
            return
        try:
            self.results[f"register_{how}"] = {"fqn": fqn, **attempt(name, fqn)}
        finally:  # track it even if the attempt raised after creating it
            if not self._absent(path):
                self.services.append(fqn)

    def register_all(self) -> None:
        source = {"source_app": {"name": self.app_name, "mcp_path": "/mcp"}}
        parent = f"schemas/{self.catalog}.{self.schema}"
        appkit = Path(self.args.appkit_dir)
        bad = private_tree(appkit)
        if bad:
            raise RuntimeError(f"--appkit-dir is not private to you: {bad[:3]}")
        appkit_js = appkit / "node_modules/@databricks/appkit/bin/appkit.js"
        self._register("appkit", lambda name, fqn: self._run_child(
            [self.node, str(appkit_js), "mcp", "register", fqn, "--app", self.app_name,
             "--profile", self.args.profile], timeout=180))
        self._register("cli", lambda name, fqn: self._run_child(
            [str(self.args.cli), "ai-gateway", "create-mcp-service", parent, name,
             "--json", json.dumps({"config": source}), "--profile", self.args.profile,
             "-o", "json"], timeout=120))
        self._register("rest", lambda name, fqn: self._rest(
            "POST", SERVICES, query={"mcp_service_id": name, "parent": parent},
            body={"config": source}))
        errors = " ".join(str(self.results.get(f"register_{k}")) for k in ("appkit", "cli", "rest"))
        self.results["app_source_flag_off"] = "backed by a Databricks App are not enabled" in errors

    def gateway(self) -> None:
        out: dict[str, Any] = {}
        for fqn in self.services:
            entry: dict[str, Any] = {"get": self._rest("GET", f"{SERVICES}/{quote(fqn)}")}
            url = f"{self.host}/ai-gateway/mcp-services/{fqn}"
            entry["login_link"] = (f"{self.host}/mcp-service-login?name={fqn}"
                                   f"&o={self.results['workspace_id']}")
            creds = f"{SERVICES}/{quote(fqn)}/user-credentials"
            entry["user_credential_before"] = self._rest("GET", creds)
            seq = self._last_seq()
            entry["calls"] = self._mcp_conversation(url)
            deadline = time.monotonic() + self.args.wait_for_signin
            while (entry["calls"]["initialize"]["status"] == 401
                   and time.monotonic() < deadline):
                log(f"sign in once, in a browser, as the owner: {entry['login_link']}")
                time.sleep(20)
                entry["calls"] = self._mcp_conversation(url)
            entry["user_credential_after"] = self._rest("GET", creds)
            entry["observed_at_app"] = self._app_observations(seq)
            out[fqn] = entry
        self.results["gateway"] = out

    def _step(self, done: dict[str, Any], key: str, fn: Any) -> None:
        try:
            fn()
        except Exception as exc:  # keep cleaning up; record what failed
            done[f"{key} error"] = self._redact(f"{type(exc).__name__}: {exc}")

    def cleanup(self) -> None:
        done: dict[str, Any] = {}
        for fqn in self.services:
            path = f"{SERVICES}/{quote(fqn)}"

            def delete_service(path: str = path) -> None:
                got = self._rest("GET", path)
                if got["ok"]:
                    src = (got["body"].get("config") or {}).get("source_app") or {}
                    if src.get("name") != self.app_name:  # repointed meanwhile: not ours now
                        raise RuntimeError("service no longer points at this run's app")
                    etag = got["body"].get("etag")
                    self._rest("DELETE", path, query={"etag": etag} if etag else None)

            done[f"{fqn} gone"] = False
            self._step(done, fqn, delete_service)
            self._step(done, fqn, lambda path=path, fqn=fqn: done.__setitem__(
                f"{fqn} gone", self._absent(path)))
        if self.created_app:
            key = f"app {self.app_name} gone"
            done[key] = False

            def delete_app() -> None:
                try:
                    self.w.apps.delete(self.app_name)
                except NotFound:
                    pass
                for _ in range(30):
                    try:
                        self.w.apps.get(self.app_name)
                        time.sleep(5)
                    except NotFound:
                        done[key] = True
                        return

            self._step(done, "app", delete_app)
        if self.src_path:
            done["source folder gone"] = False

            def delete_folder() -> None:
                try:
                    self.w.workspace.delete(self.src_path, recursive=True)
                except NotFound:
                    pass
                try:
                    self.w.workspace.get_status(self.src_path)
                except NotFound:
                    done["source folder gone"] = True

            self._step(done, "source folder", delete_folder)
        self.results["cleanup"] = done

    def everything_gone(self) -> bool:
        done = self.results.get("cleanup", {})
        return all(v is True for k, v in done.items() if k.endswith(" gone"))

    def write(self) -> Path:
        out_dir = Path(self.args.out) / self.short
        out_dir.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.results, indent=2, default=str)
        if self._leaks(text):
            raise RuntimeError("refusing to write results: they contain a token or a JWT")
        path = out_dir / "results.json"
        path.write_text(text)
        return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", required=True)
    parser.add_argument("--schema", required=True, help="<catalog>.<schema> the owner may use")
    parser.add_argument("--out", default=".factory/app-mcp-spike")
    parser.add_argument("--appkit-dir", type=Path, default=DEFAULT_APPKIT)
    parser.add_argument("--cli", type=Path, default=DEFAULT_CLI)
    parser.add_argument("--wait-for-signin", type=int, default=0, metavar="SECONDS")
    args = parser.parse_args(argv)

    # Isaac sessions export DATABRICKS_WORKSPACE_ID for another workspace, and the SDK prefers it
    # over the profile's workspace_id (wrong ?o= in the sign-in link, wrong typed-API header)
    os.environ.pop("DATABRICKS_WORKSPACE_ID", None)
    spike = Spike(args)
    try:
        spike.deploy()
        spike.direct()
        spike.register_all()
        spike.gateway()
    except Exception as exc:
        spike.results["fatal"] = spike._redact(f"{type(exc).__name__}: {exc}")
        log(f"fatal: {spike.results['fatal']}")
    finally:
        log("cleaning up")
        spike.cleanup()
        try:
            log(f"results: {spike.write()}")
        except Exception as exc:  # cleanup already ran; say why the record is missing
            log(f"results not written: {type(exc).__name__}")
        gone = spike.everything_gone()
        log("everything this run created is gone" if gone else "LEFT BEHIND: see cleanup")
    return 0 if "fatal" not in spike.results and spike.everything_gone() else 1


if __name__ == "__main__":
    sys.exit(main())
