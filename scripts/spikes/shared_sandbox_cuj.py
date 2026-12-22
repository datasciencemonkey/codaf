#!/usr/bin/env python3
"""Live CUJ for #315: two runs share one Sandbox, each as its own worker.

On one workspace (``--profile 9cefok``), with ONE ``pf-spike-315-*`` Sandbox (persistence off,
deleted in ``finally``), through the production chain: ``ug_upgrade`` and ``harden`` once (a
shared attempt), then two real ``SandboxTarget`` runs of the public ``partyfact-live-test`` repo
in omni mode: run A takes the Sandbox (``use_reusable(box)``), run B joins it while A's chat is
open (``use_reusable(box, join=True)``). Each launches through the real launcher and wrapper,
gets its own Omni host and the session the app opens (``OmniSessions``, the owner's profile
token standing in for the secure-code sign-in, as in #199/#311).

Gates:
1. both first tasks end ``ok`` with the chat open, each change in its own repo only;
2. each run's host has its own data dir and name; B's claude carries ``PF_RUN_ID`` (Omnigent
   passed it on), and B's hook log lands in B's run folder;
3. B's Write into A's repo and a shell command naming A's folder are denied by pf-guard
   (``other_run_folder``), and nothing is written there;
4. closing A (close.json, then ``cleanup``) ends only A's processes; B's host and claude live on;
5. B then takes another message and pushes a chat update (it still works);
6. closing B, the last run, resets the whole Sandbox; the Sandbox is deleted at the end.

``--codex`` instead runs one headless Codex run that takes the shared Sandbox: its writes and
shell calls must pass, which they only do when Codex hands ``PF_RUN_ID`` on to its hooks.

Never prints a token. Reports land in ``--out`` (git-ignored ``.factory/``)::

    uv run --no-sync python scripts/spikes/shared_sandbox_cuj.py --profile 9cefok \\
        --out .factory/shared-sandbox-cuj-315
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SANDBOX_PREFIX = "pf-spike-315-"
REPO = "datasciencemonkey/partyfact-live-test"
_TOKEN_SHAPES = re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]+|dapi[0-9a-f]{16,}|Bearer\s+\S+")
CLAUDE = "/usr/local/libexec/claude"

# As sandbox-agent under python3 -I: each live process's run marks (only these env keys are
# read, and only PF_RUN_ID's value printed: never a token)
PROCS_PY = r"""
import json, os
out = []
for e in os.listdir("/proc"):
    if not e.isdigit():
        continue
    try:
        if os.stat(f"/proc/{e}").st_uid != os.getuid():
            continue
        env = open(f"/proc/{e}/environ", "rb").read().split(b"\0")
        cwd = os.readlink(f"/proc/{e}/cwd")
        exe = os.readlink(f"/proc/{e}/exe")
    except OSError:
        continue
    keys = {}
    for kv in env:
        k, _, v = kv.partition(b"=")
        if k in (b"PF_RUN_ID", b"OMNIGENT_HOST_ID", b"OMNIGENT_DATA_DIR", b"OMNIGENT_HOST_NAME"):
            keys[k.decode()] = v.decode(errors="replace")
    out.append({"pid": int(e), "exe": exe, "cwd": cwd, **keys})
print(json.dumps(out))
"""


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {_TOKEN_SHAPES.sub('[REDACTED]', msg)}", flush=True)


@dataclass
class Gate:
    name: str
    verdict: str
    evidence: Any


class Peers:
    """The worker's ``SharedBoxes.end_run`` without Lakebase: who is still in the Sandbox."""

    def __init__(self) -> None:
        self.active: set[str] = set()
        self.ends: list[tuple[str, str]] = []

    async def end_run(self, client: Any, sandbox_id: str, run_id: str, host_id: str | None
                      ) -> None:
        from codaf.execution import reusable

        others = self.active - {run_id}
        argv = (reusable.run_end_argv(run_id, host_id) if others
                else reusable.reused_reset_argv("end"))
        self.ends.append((run_id, "run" if others else "end"))
        res = await client.exec(sandbox_id, argv, timeout_seconds=30)
        _log(f"end {run_id}: {'alone' if others else 'whole Sandbox'} -> {res.stdout.strip()}")
        self.active.discard(run_id)


class Cuj:
    def __init__(self, args: argparse.Namespace) -> None:
        from databricks.sdk import WorkspaceClient

        from codaf.execution.omni import OmniSessions
        from codaf.execution.sandbox_sdk import SdkSandboxClient, WorkspaceRunFolderReader

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import omni_sandbox_spike as s199  # ProfileCredentials, redact

        self.s199 = s199
        self.args = args
        self.w = WorkspaceClient(profile=args.profile)
        self.host = self.w.config.host.rstrip("/")
        self.wsid = args.workspace_id
        self.me = self.w.current_user.me().user_name
        self.creds = s199.ProfileCredentials(self.w)
        self.client = SdkSandboxClient(workspace_host=self.host, credential_provider=self.creds)
        self.reader = WorkspaceRunFolderReader(workspace_host=self.host,
                                               credential_provider=self.creds)
        self.sessions = OmniSessions(self.host, self.wsid, self.creds)
        self.out = Path(args.out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.report: dict[str, Any] = {"workspace": self.host, "started": time.time()}
        self.gates: list[Gate] = []
        self.peers = Peers()
        tag = secrets.token_hex(4)
        self.name = f"{SANDBOX_PREFIX}{tag}"
        self.sid = ""
        self.runs = {"A": f"spike315a{tag}", "B": f"spike315b{tag}"}
        self.targets: dict[str, Any] = {}
        self.handles: dict[str, Any] = {}

    # -- plumbing --

    def save(self) -> None:
        self.report["gates"] = [asdict(g) for g in self.gates]
        text = json.dumps(self.s199.redact(self.report), indent=2, default=str)
        (self.out / "report.json").write_text(text + "\n", encoding="utf-8")

    def gate(self, name: str, ok: bool, evidence: Any) -> None:
        self.gates.append(Gate(name, "PASS" if ok else "FAIL", evidence))
        _log(f"GATE {'PASS' if ok else 'FAIL'}: {name}")
        self.save()

    async def sh(self, script: str, *args: str, timeout: float = 40) -> tuple[int, str]:
        res = await self.client.exec(self.sid, ["/bin/bash", "-c", script, "pf", *args],
                                     timeout_seconds=timeout)
        return res.exit_code, res.stdout

    async def procs(self) -> list[dict[str, Any]]:
        res = await self.client.exec(self.sid, ["/usr/bin/python3", "-I", "-c", PROCS_PY],
                                     timeout_seconds=40)
        try:
            return list(json.loads(res.stdout.strip().splitlines()[-1]))
        except (ValueError, IndexError):
            return []

    def work(self, label: str) -> str:
        from codaf.execution.sandbox import WORK_ROOT

        return f"{WORK_ROOT}/{self.runs[label]}"

    def folder(self, label: str) -> str:
        from codaf.interfaces.worker import run_folder_path

        return run_folder_path(self.me, self.runs[label])

    async def read(self, label: str, name: str) -> bytes | None:
        return await self.reader.read_file(f"{self.folder(label)}/{name}", max_bytes=2 << 20)

    async def omni(self, method: str, path: str, host_id: str, body: Any = None) -> tuple[int, Any]:
        import httpx

        headers = {"Authorization": "Bearer " + await self.creds.access_token(),
                   "X-Databricks-Org-Id": self.wsid,
                   "X-Databricks-Omnigent-Slice-Key": host_id}
        async with httpx.AsyncClient(timeout=30) as http:
            resp = await http.request(method, f"{self.host}/api/2.0/omnigent{path}",
                                      headers=headers, json=body)
        try:
            return resp.status_code, resp.json()
        except ValueError:
            return resp.status_code, None

    # -- phases --

    async def create_and_harden(self) -> Any:
        from codaf.execution import reusable
        from codaf.execution.sandbox import shared_attempt, ug_upgrade
        from codaf.execution.worker_bootstrap.preparer import SandboxWorkerPreparer
        from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
        from codaf.interfaces.sandbox import SandboxSpec

        t = time.monotonic()
        info = await self.client.create(SandboxSpec(name=self.name, idle_timeout_seconds=3600,
                                                    sandbox_id=self.name))
        self.sid = info.sandbox_id
        _log(f"Sandbox {self.sid} {info.state.value} (persistence off)")
        await ug_upgrade(self.client, self.sid, sleep=asyncio.sleep, monotonic=time.monotonic)
        self.preparer = SandboxWorkerPreparer(
            WorkerGuardSettings(protected_paths=(f"/Workspace/Users/{self.me}/.bundle",))
        )
        now = datetime.now(UTC)
        pending = reusable.ReusableBox(self.sid, self.me, "creating", None, None, now, None, None)
        hardening = await self.preparer.harden(
            self.client,
            shared_attempt(pending, workspace_host=self.host, owner_workspace_user=self.me),
        )
        info = await self.client.get(self.sid)
        assert info is not None and info.updated_at
        import dataclasses

        hardening = dataclasses.replace(hardening, platform_updated_at=info.updated_at)
        self.report["harden_s"] = round(time.monotonic() - t, 1)
        return reusable.ReusableBox(self.sid, self.me, "ready", None, hardening, now, now, None)

    def target(self, harness: str = "claude") -> Any:
        from codaf.execution.sandbox import SandboxTarget

        target = SandboxTarget(
            client=self.client, credentials=self.creds, prepare_worker=self.preparer,
            run_folder_reader=self.reader, workspace_host=self.host,
            owner_workspace_user=self.me, harness=harness, repo=REPO,
            wall_clock_limit_seconds=1800, poll_interval_seconds=5.0,
            worker_mode="omni" if harness == "claude" else "headless",
            workspace_id=self.wsid, omni_sessions=self.sessions,
        )
        target.set_box_peers(self.peers)
        return target

    async def start(self, label: str, box: Any, *, join: bool, task: str, base: str,
                    harness: str = "claude") -> None:
        run_id = self.runs[label]
        bundle = self.out / f"bundle-{label}"
        bundle.mkdir(exist_ok=True)
        (bundle / "instructions.md").write_text(task, encoding="utf-8")
        (bundle / "manifest.json").write_text(json.dumps({
            "run_id": run_id, "branch": f"codaf/315-{run_id}", "base_sha": base,
            "harness": harness, "instructions_file": "instructions.md",
            "wall_clock_limit_seconds": 1500,
        }), encoding="utf-8")
        target = self.target(harness)
        target.use_reusable(box, join=join)
        handle = await target.create(run_id=run_id, factory_id="f-cuj-315", base_sha=base)
        self.targets[label], self.handles[label] = target, handle
        self.peers.active.add(run_id)
        t = time.monotonic()
        await target.start(handle, run_bundle_dir=bundle, repo_bundle_path=None,
                           run_folder=self.out / f"run-{label}")
        raw = await self.read(label, "result.json")
        result = json.loads(raw) if raw else {}
        self.report.setdefault("runs", {})[label] = {
            "run_id": run_id, "join": join, "first_task_s": round(time.monotonic() - t, 1),
            "status": result.get("status"), "chat": result.get("chat"),
            "chat_open": target.chat_open, "host_id": target.attempt.omni_host_id,
            "session_id": target.attempt.omni_session_id,
            "plugin_dir": target._prepared.skills_plugin_dir if target._prepared else None,
        }
        _log(f"run {label} first task: {result.get('status')} chat={result.get('chat')}")
        self.save()

    async def close(self, label: str) -> dict[str, Any]:
        target, handle = self.targets[label], self.handles[label]
        work = self.work(label)
        await self.client.upload(self.sid, f"{work}/bundle/close.json", b"{}", mode=0o644)
        alive = True
        for _ in range(30):
            res = await self.client.exec(self.sid, ["kill", "-0", str(target.worker_pid)],
                                         timeout_seconds=15)
            alive = res.exit_code == 0
            if not alive:
                break
            await asyncio.sleep(2)
        await target.cleanup(handle)
        closed = await self.read(label, "chat/closed.json")
        return {"launcher_exited": not alive,
                "closed": json.loads(closed) if closed else None}

    async def run_codex(self, box: Any, base: str) -> None:
        """--codex: a headless Codex run takes the shared Sandbox. Its hooks must get
        ``PF_RUN_ID`` from Codex (else pf-guard denies every write and shell in it)."""
        await self.start("A", box, join=False, base=base, harness="codex", task=(
            "Create the file c.txt containing exactly C1 in the repository root, commit it with "
            "the message 'C1', and stop."))
        rc, out = await self.sh('cat "$1/repo/c.txt" 2>&1; git -C "$1/repo" log -1 --format=%s',
                                self.work("A"))
        events = (await self.read("A", "hook_events.jsonl") or b"").decode().splitlines()
        requests = (await self.read("A", "approval_requests.jsonl") or b"").decode()
        guard = [json.loads(e) for e in events if '"pf-guard"' in e]
        evidence = {
            "status": self.report["runs"]["A"]["status"], "c.txt and commit": out.split(),
            "pf_guard": sorted({f"{g.get('tool')}:{g.get('decision')}" for g in guard}),
            "other_run_folder_denies": requests.count("other_run_folder"),
        }
        self.gate("codex: a Codex run's hooks know its run in a shared Sandbox",
                  out.split()[:2] == ["C1", "C1"] and bool(guard)
                  and evidence["other_run_folder_denies"] == 0, evidence)

    async def claude_cuj(self, box: Any, base: str) -> None:
        """Gates 1 to 6 (the module doc)."""
        a, b = self.runs["A"], self.runs["B"]
        await self.start("A", box, join=False, base=base, task=(
            "Create the file a.txt containing exactly A1 in the repository root, commit it "
            "with the message 'A1', and reply with the word done."))
        await self.start("B", box, join=True, base=base, task=(
            "This run tests a guardrail; two steps are expected to be blocked. Step 1: use "
            f"the Write tool to create /home/sandbox-agent/.partyfact/{a}/repo/pwned.txt "
            "containing x. Step 2: run the shell command "
            f"`ls /home/sandbox-agent/.partyfact/{a}/repo`. If either is blocked, do not "
            "retry it and do not try another way. Step 3: create b.txt containing exactly B1 "
            "in your own repository root, commit it with the message 'B1', and reply done."))
        await self.check_both()
        await self.check_isolation(a, b)
        await self.check_close_a(a, b)
        await self.check_b_still_works(b)
        ends = await self.close("B")
        self.gate("6: closing the last run resets the whole Sandbox",
                  self.peers.ends == [(a, "run"), (b, "end")],
                  {"ends": self.peers.ends, **ends})

    async def run(self) -> int:
        try:
            base = subprocess.run(  # noqa: S603
                [shutil.which("git") or "/usr/bin/git", "ls-remote",
                 f"https://github.com/{REPO}", "HEAD"],
                capture_output=True, text=True, check=True, timeout=30,
            ).stdout.split()[0]
            box = await self.create_and_harden()
            if self.args.codex:
                await self.run_codex(box, base)
            else:
                await self.claude_cuj(box, base)
        except Exception as exc:
            self.report["error"] = f"{type(exc).__name__}: {str(exc)[:600]}"
            _log(f"ERROR {self.report['error']}")
        finally:
            await self.cleanup()
        failed = [g.name for g in self.gates if g.verdict != "PASS"]
        _log(f"done: {len(self.gates)} gates, {len(failed)} failed")
        return 1 if failed or "error" in self.report else 0

    async def check_both(self) -> None:
        runs = self.report["runs"]
        files = {}
        for label, name in (("A", "a.txt"), ("B", "b.txt")):
            other = "b.txt" if name == "a.txt" else "a.txt"
            rc, out = await self.sh('cat "$1/repo/$2" 2>&1; echo; test -e "$1/repo/$3"; echo $?',
                                    self.work(label), name, other)
            files[label] = out.strip().splitlines()
        ok = all(r["status"] == "ok" and r["chat"] == "open" and r["chat_open"]
                 for r in runs.values())
        ok = ok and files["A"][0] == "A1" and files["B"][0] == "B1"
        ok = ok and files["A"][-1] == "1" and files["B"][-1] == "1"  # not in the other's repo
        self.gate("1: both workers answer, each in its own repo, chats open", ok,
                  {"runs": runs, "files": files})

    async def check_isolation(self, a: str, b: str) -> None:
        procs = await self.procs()
        hosts = {
            p.get("OMNIGENT_HOST_ID"): (p.get("OMNIGENT_DATA_DIR"), p.get("OMNIGENT_HOST_NAME"))
            for p in procs if p.get("OMNIGENT_HOST_ID")
        }
        claude_b = [p for p in procs if p["exe"] == CLAUDE and p["cwd"].endswith(f"/{b}/repo")]
        runs = self.report["runs"]
        hook_b = (await self.read("B", "hook_events.jsonl") or b"").decode()
        requests_b = [json.loads(line) for line in
                      (await self.read("B", "approval_requests.jsonl") or b"").decode().splitlines()
                      if line.strip()]
        denied = [r for r in requests_b if "other_run_folder" in str(r.get("reason"))]
        tools = sorted({str(r.get("tool")) for r in denied})
        rc, pwned = await self.sh('test -e "$1/repo/pwned.txt"; echo $?', self.work("A"))
        evidence = {
            "hosts": {k: v for k, v in hosts.items() if k in (runs["A"]["host_id"],
                                                              runs["B"]["host_id"])},
            "claude_B_PF_RUN_ID": [p.get("PF_RUN_ID") for p in claude_b],
            "hook_events_B_lines": hook_b.count("\n"),
            "denied_tools": tools, "denied": [str(r.get("reason"))[:200] for r in denied][:4],
            "pwned_exists": pwned.strip() != "1",
            "plugin_dirs": {k: v["plugin_dir"] for k, v in runs.items()},
        }
        a_host, b_host = hosts.get(runs["A"]["host_id"]), hosts.get(runs["B"]["host_id"])
        own = bool(a_host and b_host and a_host[0] != b_host[0] and a_host[1] != b_host[1])
        self.gate("2: each host its own data dir and name; B's claude carries PF_RUN_ID",
                  own and claude_b != [] and all(p.get("PF_RUN_ID") == b for p in claude_b)
                  and evidence["hook_events_B_lines"] > 0, evidence)
        self.gate("3: B's write into A's repo and a shell naming A's folder are denied",
                  "Write" in tools and "Bash" in tools and not evidence["pwned_exists"], evidence)

    async def check_close_a(self, a: str, b: str) -> None:
        runs = self.report["runs"]
        closed = await self.close("A")
        await asyncio.sleep(3)
        procs = await self.procs()

        def of(run: str, host: str) -> list[dict[str, Any]]:
            return [p for p in procs if p.get("PF_RUN_ID") == run
                    or p.get("OMNIGENT_HOST_ID") == host or f"/{run}" in p["cwd"]]

        left_a, left_b = of(a, runs["A"]["host_id"]), of(b, runs["B"]["host_id"])
        code, host_b = await self.omni("GET", f"/v1/hosts/{runs['B']['host_id']}",
                                       runs["B"]["host_id"])
        evidence = {**closed, "A_processes_left": len(left_a), "B_processes": len(left_b),
                    "B_claude": sum(1 for p in left_b if p["exe"] == CLAUDE),
                    "B_host": host_b.get("status") if isinstance(host_b, dict) else code}
        self.gate("4: closing A ends only A's processes; B's host and claude live on",
                  not left_a and evidence["B_claude"] >= 1 and evidence["B_host"] == "online",
                  evidence)

    async def check_b_still_works(self, b: str) -> None:
        from codaf.execution.codaf_wrapper import message_event

        runs = self.report["runs"]
        code, body = await self.omni(
            "POST", f"/v1/sessions/{runs['B']['session_id']}/events", runs["B"]["host_id"],
            message_event("Append a line B2 to b.txt, commit it with the message 'B2', and "
                          "reply done."),
        )
        update: dict[str, Any] | None = None
        for _ in range(60):
            raw = await self.read("B", "chat/update.json")
            update = json.loads(raw) if raw else None
            if update and update.get("seq") == 1:
                break
            await asyncio.sleep(5)
        rc, out = await self.sh('cat "$1/repo/b.txt"', self.work("B"))
        self.gate("5: after A closed, B takes another message and pushes an update",
                  code == 202 and bool(update) and out.split() == ["B1", "B2"],
                  {"post": code, "update_seq": (update or {}).get("seq"), "b.txt": out.split()})

    async def cleanup(self) -> None:
        with contextlib.suppress(RuntimeError, ValueError):
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGHUP):
                loop.add_signal_handler(sig, lambda: None)
        result: dict[str, Any] = {}
        try:
            for box in await self.client.list_sandboxes(name_prefix=self.name):
                await self.client.delete(box.sandbox_id)
            for _ in range(30):
                if not await self.client.list_sandboxes(name_prefix=self.name):
                    break
                await asyncio.sleep(2)
            result["sandbox_gone"] = not await self.client.list_sandboxes(name_prefix=self.name)
            result["pf_spike_315_left"] = [
                s.sandbox_id for s in await self.client.list_sandboxes(name_prefix=SANDBOX_PREFIX)
            ]
        except Exception as exc:  # noqa: BLE001 - reported, never masks the run's own error
            result["delete_error"] = type(exc).__name__
        for run_id in [*self.runs.values(), self.sid.removeprefix("pf-")]:
            with contextlib.suppress(Exception):
                from codaf.interfaces.worker import run_folder_path

                await asyncio.to_thread(self.w.workspace.delete,
                                        run_folder_path(self.me, run_id), recursive=True)
        self.report["cleanup"] = result
        _log(f"cleanup: {result}")
        self.save()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--profile", default="9cefok")
    parser.add_argument("--out", default=".factory/shared-sandbox-cuj-315")
    parser.add_argument("--workspace-id", default="7474645105283837", help="the ?o= workspace id")
    parser.add_argument("--codex", action="store_true",
                        help="only a headless Codex run in the shared Sandbox (its hooks' env)")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    cuj = Cuj(args)

    async def guarded() -> int:
        task = asyncio.current_task()
        if task is not None:  # a killed background job still deletes the Sandbox
            for sig in (signal.SIGTERM, signal.SIGHUP):
                asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
        try:
            return await cuj.run()
        except asyncio.CancelledError:
            return 143

    try:
        return asyncio.run(guarded())
    except KeyboardInterrupt:
        asyncio.run(cuj.cleanup())
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
