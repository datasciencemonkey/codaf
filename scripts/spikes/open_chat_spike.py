#!/usr/bin/env python3
"""Spike #311: open worker chats and two workers in one Sandbox, before they are built.

Live on one workspace, with ONE ``pf-spike-311-*`` Sandbox (persistence off, deleted in
``finally``), the production chain for a shared Sandbox (#290: ``ug upgrade``, ``harden`` once,
``prepare_reused`` per run) and the production Omnigent pieces (``codaf_wrapper.start_omni_host``
run inside the Sandbox, ``omni.OmniSessions.open_session`` with the pinned agent and
``OMNI_LAUNCH_ARGS``, ``codaf_wrapper.stop_session_claude``), it checks:

1. Two ``omnigent host`` processes (own ``OMNIGENT_HOST_ID`` each, the production host name)
   run side by side under one home, each with its own session in its own clone; stopping one
   (its session, host and claude) leaves the other working.
2. A session idle after its first turn takes a second message, edits again, goes busy -> idle;
   the same session takes another message after a >= 65 min soak (Sandbox JWT rotation).
3. What the owner's sign-in expiry would stop: the Sandbox token's claims and rotation against
   the creator token's expiry, and what a token with only the app's OBO scopes can still reach.
5. A message posted to a BUSY session (``POST /v1/sessions/{id}/events``) is queued and
   delivered once, busy -> idle still holds, and where the worker's latest reply can be read.

Check 4 (a second bundle to a PR branch) is a known code fix, not live-checked here (#313).

Run (about 95 minutes with the soak):
    uv run --no-sync python scripts/spikes/open_chat_spike.py --profile 9cefok \\
        --out .factory/open-chat-spike-311

No token is printed, logged or written: tokens only go into request headers (and the owner's into
the token-exchange form body), and inside the Sandbox only a JWT's ``iat``/``exp``/``client_id``/
``scope`` claims are ever printed. Agent-written text (the transcript) is only summarized: prompt
labels and the latest reply, capped, go into the redacted report.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import re
import secrets
import signal
import sys
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SANDBOX_PREFIX = "pf-spike-311-"
TEST_REPO = "https://github.com/datasciencemonkey/partyfact-live-test"
BUSY = frozenset({"launching", "running", "waiting"})  # codaf_wrapper._BUSY
# The app's OBO scopes (databricks.yml `user_api_scopes`): what is left when the secure-code
# sign-in has expired and the owner has the page open.
OBO_SCOPES = "ai-gateway genie sandbox workspace.workspace files sql"
WRAPPER = Path(__file__).resolve().parents[2] / "backend/codaf/execution/codaf_wrapper.py"
SOAK_MINUTES = 66
SAMPLE_SECONDS = 300
POLL_SECONDS = 1.5

PROMPTS = {
    "A1": "Create a file named a.txt in the current directory containing exactly the text A1 "
          "(no trailing newline). Then reply with the single word done-a1.",
    "B1": "Create a file named b.txt in the current directory containing exactly the text B1 "
          "(no trailing newline). Then reply with the single word done-b1.",
    "A2": "Run this exact command with the Bash tool: python3 -c \"import time; time.sleep(40)\" "
          ". After it finishes, create a file named slow.txt containing exactly the text slow. "
          "Then reply with the single word done-slow.",
    "A3": "Create a file named queued.txt containing exactly the text queued. Then reply with "
          "the single word done-queued.",
    "B2": "Append a new line with the text B2 to b.txt. Then reply with the single word done-b2.",
    "B3": "Append a new line with the text B3 to b.txt. Then reply with the single word done-b3.",
    "B4": "Append a new line with the text B4-soak to b.txt. Then reply with the single word "
          "done-b4.",
    "OBO": "Reply with the single word obo.",
    "MEMO": "Remember the code word ORCHID-7 for later in this conversation. Do not write it to "
            "any file or run any command. Reply with the single word noted.",
    "RECALL": "What code word did I ask you to remember earlier in this conversation? Do not "
              "read any file or run any command. If you do not know, reply with exactly: unknown.",
}

# --- pure helpers (unit-tested offline) ---------------------------------------------------------


def busy_periods(timeline: Sequence[tuple[float, str]]) -> list[tuple[float, float | None]]:
    """The busy stretches of a session status timeline: (first busy, first non-busy after it);
    the end is None while it is still busy. Busy is the wrapper's set (#199)."""
    out: list[tuple[float, float | None]] = []
    start: float | None = None
    for at, status in timeline:
        if status in BUSY and start is None:
            start = at
        elif status not in BUSY and start is not None:
            out.append((start, at))
            start = None
    if start is not None:
        out.append((start, None))
    return out


def received_prompts(transcript: str) -> list[tuple[str, str, str]]:
    """The prompts Claude recorded from a person, in order, as (record kind, timestamp, text):
    ``user`` records with text (no tool results, no meta records) and ``queued_command`` for a
    prompt it queued mid-turn (an attachment)."""
    out: list[tuple[str, str, str]] = []
    for line in transcript.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        at = str(rec.get("timestamp") or "")
        if rec.get("type") == "attachment":
            att = rec.get("attachment") if isinstance(rec.get("attachment"), dict) else {}
            if att.get("type") == "queued_command" and att.get("commandMode") == "prompt":
                if isinstance(att.get("prompt"), str):
                    out.append(("queued_command", at, att["prompt"]))
            continue
        if rec.get("type") != "user" or rec.get("isMeta") is True:
            continue
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        content = msg.get("content")
        if isinstance(content, str):
            out.append(("user", at, content))
        elif isinstance(content, list):
            texts = [b.get("text") for b in content
                     if isinstance(b, dict) and b.get("type") == "text"]
            if texts and all(isinstance(t, str) for t in texts):
                out.append(("user", at, "\n".join(texts)))
    return out


def pending_summary(snapshot: dict[str, Any]) -> dict[str, Any]:
    """What Omnigent says about the messages sent: its pending, dropped and failed inputs."""
    pending = snapshot.get("pending_inputs") or []
    labels = []
    for entry in pending if isinstance(pending, list) else []:
        content = entry.get("content") if isinstance(entry, dict) else None
        text = " ".join(c.get("text", "") for c in content or [] if isinstance(c, dict))
        labels.append(prompt_label(text))
    return {"pending_inputs": labels, "dropped_pending_inputs":
            snapshot.get("dropped_pending_inputs"), "failed_inputs": snapshot.get("failed_inputs")}


def prompt_label(text: str) -> str:
    """The spike's name for a prompt Claude received (it may arrive wrapped), else its start."""
    return next((k for k, v in PROMPTS.items() if v in text), text[:60])


def jwt_claims(token: str) -> dict[str, Any]:
    """The non-secret claims of a JWT (never the token)."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {"shape": "not a JWT"}
    return {"keys": sorted(claims), **{k: claims.get(k) for k in
                                       ("client_id", "scope", "iat", "exp")}}


# --- in-Sandbox scripts (values are positional parameters, never interpolated) ------------------

CLONE_SH = (
    "set -eu; export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0; "
    'mkdir -p "$4" "$2"; git -c core.hooksPath=/dev/null clone --quiet -- "$1" "$2/repo"; '
    'git -C "$2/repo" -c core.hooksPath=/dev/null checkout --quiet -b "$3"; '
    'git -C "$2/repo" rev-parse HEAD'
)
# The production host start (codaf_wrapper.start_omni_host, which the wrapper calls in
# run_omni_session): its own session, the host env, the run's work dir as cwd and log.
# $4, optional: the host's own OMNIGENT_DATA_DIR (Omnigent's per-host state, the daemon registry
# included), which omni_host_env passes on from the environment.
HOST_START_PY = """
import json, os, sys
from pathlib import Path
work = Path(sys.argv[1]); sys.path.insert(0, str(work))
import codaf_wrapper as w
cfg = w.omni_settings(json.loads(sys.argv[2]))
if len(sys.argv) > 4 and sys.argv[4]:
    os.makedirs(sys.argv[4], mode=0o700, exist_ok=True)
    os.environ["OMNIGENT_DATA_DIR"] = sys.argv[4]
if len(sys.argv) > 5 and sys.argv[5]:
    os.environ["OMNIGENT_CONFIG_HOME"] = sys.argv[5]
proc = w.start_omni_host(cfg, work / "repo", Path(sys.argv[3]), work / w.OMNI_HOST_LOG)
print(proc.pid)
"""
# A host's own OMNIGENT_CONFIG_HOME: a copy of ~/.omnigent/config.yaml plus
# `runner: {idle_timeout_s: <$2>}` (Omnigent's runner watchdog: default 3600 s, 0 = off,
# `runner/_entry.py`). Only the copied file's top-level key names are printed.
CONFIG_HOME_PY = """
import json, os, sys
dst = sys.argv[1]
os.makedirs(dst, mode=0o700, exist_ok=True)
src = os.path.expanduser("~/.omnigent/config.yaml")
text = open(src).read() if os.path.exists(src) else ""
keys = [ln.split(":")[0] for ln in text.splitlines() if ln and ln[0] not in " #-"]
with open(os.path.join(dst, "config.yaml"), "w") as fh:
    fh.write(text + "\\nrunner:\\n  idle_timeout_s: " + sys.argv[2] + "\\n")
os.chmod(os.path.join(dst, "config.yaml"), 0o600)
print(json.dumps({"source_exists": bool(text), "source_top_keys": keys}))
"""
# The runner launch done inside the Sandbox, on the Sandbox's own DEFAULT token (the token is
# read as TOKEN_HELPER does and only goes into a request header). $1 api root, $2 workspace id,
# $3 host id, $4 session id, $5 workspace. Prints the HTTP status only.
SANDBOX_RUNNER_PY = """
import json, subprocess, sys, urllib.error, urllib.request
out = subprocess.run(["/usr/local/bin/databricks", "auth", "describe", "--profile", "DEFAULT",
                      "--sensitive", "--output", "json"], capture_output=True, timeout=30).stdout
tok = json.loads(out)["details"]["configuration"]["token"]["value"]
body = json.dumps({"session_id": sys.argv[4], "workspace": sys.argv[5]}).encode()
url = sys.argv[1] + "/v1/hosts/" + sys.argv[3] + "/runners"
req = urllib.request.Request(url, method="POST", data=body)
req.add_header("Authorization", "Bearer " + tok)
req.add_header("X-Databricks-Org-Id", sys.argv[2])
req.add_header("X-Databricks-Omnigent-Slice-Key", sys.argv[3])
req.add_header("Content-Type", "application/json")
try:
    with urllib.request.urlopen(req, timeout=30) as resp:
        print(json.dumps({"http": resp.status}))
except urllib.error.HTTPError as exc:
    print(json.dumps({"http": exc.code}))
"""
# Every process of this uid: pid, pgid, sid, name, its cwd under the work root, and its
# OMNIGENT_HOST_ID (the only environ key read). Nothing else of argv or environ is printed.
PROC_MAP_PY = """
import json, os
me, root, out = os.getuid(), "/home/sandbox-agent/.partyfact/", []
for e in os.listdir("/proc"):
    if not e.isdigit():
        continue
    try:
        if os.stat(f"/proc/{e}").st_uid != me:
            continue
        stat = open(f"/proc/{e}/stat").read()
        name = stat[stat.index("(") + 1:stat.rindex(")")]
        f = stat[stat.rindex(")") + 2:].split()
        try:
            cwd = os.readlink(f"/proc/{e}/cwd")
        except OSError:
            cwd = ""
        hid = ""
        for kv in open(f"/proc/{e}/environ", "rb").read().split(b"\\0"):
            if kv.startswith(b"OMNIGENT_HOST_ID="):
                hid = kv.split(b"=", 1)[1].decode()
        try:
            exe = os.readlink(f"/proc/{e}/exe")
        except OSError:
            exe = ""
        out.append({"pid": int(e), "state": f[0], "ppid": int(f[1]), "pgid": int(f[2]),
                    "sid": int(f[3]), "name": name, "exe": exe,
                    "cwd": cwd[len(root):] if cwd.startswith(root) else "-", "host_id": hid})
    except (OSError, ValueError):
        continue
print(json.dumps(out))
"""
# Close one run: its host's process group (TERM, then KILL), then its claude by binary + cwd
# (codaf_wrapper.stop_session_claude). The host is not our child, so liveness is read in /proc.
STOP_RUN_PY = """
import json, os, signal, sys, time
from pathlib import Path
work, pid = Path(sys.argv[1]), int(sys.argv[2]); sys.path.insert(0, str(work))
import codaf_wrapper as w
def alive(p):
    try:
        st = open(f"/proc/{p}/stat").read()
    except OSError:
        return False
    return st[st.rindex(")") + 2] != "Z"
for sig, wait in ((signal.SIGTERM, 8), (signal.SIGKILL, 3)):
    try:
        os.killpg(pid, sig)
    except OSError:
        pass
    end = time.monotonic() + wait
    while time.monotonic() < end and alive(pid):
        time.sleep(0.2)
    if not alive(pid):
        break
before = w.session_claude_pids(work / "repo")
w.stop_session_claude(work / "repo")
print(json.dumps({"host_alive": alive(pid), "claude_before": before,
                  "claude_after": w.session_claude_pids(work / "repo")}))
"""
# The Sandbox's own DEFAULT token: its non-secret claims, whether its subject is the owner's,
# and the workspace's answer to it. The token reaches curl on stdin only.
SANDBOX_JWT_PY = """
import base64, json, subprocess, sys
out = subprocess.run(["/usr/local/bin/databricks", "auth", "describe", "--profile", "DEFAULT",
                      "--sensitive", "--output", "json"], capture_output=True, timeout=30).stdout
tok = json.loads(out)["details"]["configuration"]["token"]["value"]
part = tok.split(".")[1]
c = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
me = subprocess.run(["/usr/bin/curl", "-s", "-o", "/dev/null", "-m", "20", "-w", "%{http_code}",
                     "-H", "@-", sys.argv[1] + "/api/2.0/preview/scim/v2/Me"],
                    input=f"Authorization: Bearer {tok}\\n".encode(), capture_output=True,
                    timeout=30).stdout.decode()
print(json.dumps({"keys": sorted(c), "client_id": c.get("client_id"), "scope": c.get("scope"),
                  "iat": c.get("iat"), "exp": c.get("exp"),
                  "sub_is_owner": c.get("sub") == sys.argv[2], "scim_me": me}))
"""
TRANSCRIPTS_PY = """
import json, sys
from pathlib import Path
work = Path(sys.argv[1]); sys.path.insert(0, str(work))
import codaf_wrapper as w
proj = Path(w._real_home()) / ".claude" / "projects" / w.claude_project_dir(work / "repo")
files = sorted(proj.glob("*.jsonl"), key=lambda p: p.stat().st_mtime) if proj.is_dir() else []
latest = w.extract_summary(files[-1]) if files else None
print(json.dumps({"files": [str(p) for p in files], "latest_reply": latest}))
"""
# The runner's exit, forced: every process carrying this run's OMNIGENT_HOST_ID except the host
# itself, TERM then KILL. Live these were the runner's python processes only: tmux and claude do
# not carry the id, and the old claude was gone once the runner was (the next claude had a new
# pid). Seen live without forcing it: about an hour in, the idle session's runner went offline
# while its host stayed online.
END_RUNNER_PY = """
import json, os, signal, sys, time
hid, host = sys.argv[1].encode(), int(sys.argv[2])
def mine():
    out = {}
    for e in os.listdir("/proc"):
        if not e.isdigit() or int(e) in (host, os.getpid()):
            continue
        try:
            env = open(f"/proc/{e}/environ", "rb").read().split(b"\\0")
            if b"OMNIGENT_HOST_ID=" + hid in env:
                stat = open(f"/proc/{e}/stat").read()
                if stat[stat.rindex(")") + 2] != "Z":
                    out[int(e)] = stat[stat.index("(") + 1:stat.rindex(")")]
        except OSError:
            continue
    return out
before = mine()
for sig in (signal.SIGTERM, signal.SIGKILL):
    for pid in mine():
        try:
            os.kill(pid, sig)
        except OSError:
            pass
    time.sleep(3)
print(json.dumps({"ended": sorted(before.values()), "left": sorted(mine().values())}))
"""
# Whether the session's live claude was started with --resume (a yes/no; argv is not printed).
CLAUDE_RESUME_PY = """
import json, os, sys
repo, out = os.path.realpath(sys.argv[1]), []
for e in os.listdir("/proc"):
    try:
        if not e.isdigit() or os.readlink(f"/proc/{e}/exe") != "/usr/local/libexec/claude":
            continue
        if os.readlink(f"/proc/{e}/cwd") != repo:
            continue
        argv = open(f"/proc/{e}/cmdline", "rb").read().split(b"\\0")
        out.append({"pid": int(e), "resume": b"--resume" in argv or b"-r" in argv})
    except OSError:
        continue
print(json.dumps(out))
"""
HOST_LOG_SH = (
    'grep -ciE "tunnel (dis)?connected" "$1" 2>/dev/null; '
    'grep -iE "tunnel (dis)?connected|reconnect|401|unauthori|expired" "$1" 2>/dev/null '
    "| tail -n 6 | cut -c1-200"
)

# --- live run ----------------------------------------------------------------------------------


_TOKEN_SHAPES = re.compile(  # as omni_sandbox_spike's report redaction
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+|dapi[0-9a-f]{16,}|Bearer\s+\S+"
    r"|runner_token_[0-9a-f]{16,}"
)


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {_TOKEN_SHAPES.sub('[REDACTED]', msg)}", flush=True)


@dataclass
class Gate:
    name: str
    verdict: str  # PASS | FAIL | UNVERIFIED | FINDING
    evidence: Any


@dataclass
class Run:
    label: str
    run_id: str
    work: str
    run_folder: str
    branch: str
    host_id: str = ""
    host_name: str = ""
    host_pid: int = 0
    session_id: str = ""

    @property
    def repo(self) -> str:
        return f"{self.work}/repo"


class StaticToken:
    """A ``CredentialProvider`` over one in-memory token (the OBO-scoped probe)."""

    def __init__(self, token: str) -> None:
        self._token = token

    @property
    def kind(self) -> Any:
        from codaf.interfaces.credentials import CredentialKind

        return CredentialKind.OBO

    @property
    def policy(self) -> Any:
        from codaf.interfaces.credentials import policy_for

        return policy_for(self.kind)

    async def is_available(self) -> bool:
        return True

    async def access_token(self) -> str:
        return self._token

    async def remaining_ttl_seconds(self) -> int:
        return 3600


class OwnerOmni:
    """The app's side of Omnigent: the owner's token, the org id and the host's slice key."""

    def __init__(self, host: str, wsid: str, credentials: Any) -> None:
        self.root = f"{host}/api/2.0/omnigent"
        self.wsid = wsid
        self.credentials = credentials

    async def call(
        self, method: str, path: str, slice_key: str = "", body: Any = None, *,
        token: str | None = None, params: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        import httpx

        headers = {
            "Authorization": "Bearer " + (
                token if token is not None else await self.credentials.access_token()),
            "X-Databricks-Org-Id": self.wsid,
        }
        if slice_key:
            headers["X-Databricks-Omnigent-Slice-Key"] = slice_key
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
                resp = await client.request(
                    method, self.root + path, headers=headers, json=body, params=params
                )
        except httpx.HTTPError as exc:
            return 0, type(exc).__name__
        try:
            return resp.status_code, resp.json()
        except ValueError:
            return resp.status_code, resp.text[:300]


class Spike:
    def __init__(self, args: argparse.Namespace) -> None:
        from databricks.sdk import WorkspaceClient

        from codaf.execution.omni import OmniSessions
        from codaf.execution.sandbox_sdk import SdkSandboxClient

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import omni_sandbox_spike as s199  # ProfileCredentials, redact

        self.s199 = s199
        self.args = args
        self.w = WorkspaceClient(profile=args.profile)
        self.host = self.w.config.host.rstrip("/")
        self.wsid = args.workspace_id  # the `?o=` id; not w.get_workspace_id() on 9cefok (#199)
        self.me = self.w.current_user.me().user_name
        self.creds = s199.ProfileCredentials(self.w)
        self.client = SdkSandboxClient(workspace_host=self.host, credential_provider=self.creds)
        self.sessions = OmniSessions(self.host, self.wsid, self.creds)
        self.omni = OwnerOmni(self.host, self.wsid, self.creds)
        self.out_dir = Path(args.out)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.report: dict[str, Any] = {"workspace": self.host, "workspace_id": self.wsid}
        self.gates: list[Gate] = []
        self.sid = ""
        self.pending_name = ""
        self.t0 = time.time()
        tag = secrets.token_hex(4)
        self.box_run_id = f"pf-spike-311-{tag}-box"
        labels = ("A", "B", "C") if args.probe_reconnect else ("A", "B")
        self.runs = {label: self._run(label, tag) for label in labels}

    def _run(self, label: str, tag: str) -> Run:
        from codaf.execution.sandbox import WORK_ROOT
        from codaf.interfaces.worker import run_folder_path

        run_id = f"pf-spike-311-{tag}-{label.lower()}"
        return Run(label, run_id, f"{WORK_ROOT}/{run_id}", run_folder_path(self.me, run_id),
                   f"partyfact/spike-311-{label.lower()}")

    # -- plumbing --

    def at(self) -> float:
        return round(time.time() - self.t0, 1)

    def save(self) -> None:
        self.report["gates"] = [asdict(g) for g in self.gates]
        self.report["runs"] = {k: asdict(v) for k, v in self.runs.items()}
        text = json.dumps(self.s199.redact(self.report), indent=2, default=str)
        (self.out_dir / "report.json").write_text(text + "\n", encoding="utf-8")

    def gate(self, name: str, ok: bool | None, evidence: Any, *, finding: bool = False) -> None:
        verdict = "UNVERIFIED" if ok is None else ("PASS" if ok else "FAIL")
        if verdict == "FAIL" and finding:
            verdict = "FINDING"
        self.gates.append(Gate(name, verdict, evidence))
        _log(f"GATE {verdict}: {name}")
        self.save()

    async def sh(self, script: str, *args: str, timeout: float = 40) -> tuple[int, str, str]:
        res = await self.client.exec(
            self.sid, ["/bin/bash", "-c", script, "pf", *args], timeout_seconds=timeout
        )
        return res.exit_code, res.stdout, res.stderr

    async def py(self, code: str, *args: str, timeout: float = 40) -> Any:
        res = await self.client.exec(
            self.sid, ["/usr/bin/python3", "-I", "-c", code, *args], timeout_seconds=timeout
        )
        try:
            return json.loads(res.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"exit": res.exit_code, "stderr": res.stderr[-400:]}

    async def cat(self, run: Run, name: str) -> str:
        return (await self.sh('cat "$1" 2>&1', f"{run.repo}/{name}"))[1]

    async def snapshot(self, run: Run) -> dict[str, Any]:
        code, body = await self.omni.call("GET", f"/v1/sessions/{run.session_id}", run.host_id)
        return body if isinstance(body, dict) else {"http": code, "body": body}

    async def post(self, run: Run, key: str) -> dict[str, Any]:
        from codaf.execution.codaf_wrapper import message_event

        at = self.at()
        code, body = await self.omni.call(
            "POST", f"/v1/sessions/{run.session_id}/events", run.host_id,
            message_event(PROMPTS[key]),
        )
        _log(f"{run.label} <- {key}: HTTP {code} {body}")
        return {"message": key, "at": at, "http": code, "body": body}

    async def host_status(self, host_id: str) -> dict[str, Any]:
        code, body = await self.omni.call("GET", f"/v1/hosts/{host_id}", host_id)
        if isinstance(body, dict):
            return {"http": code, "status": body.get("status"), "name": body.get("name")}
        return {"http": code}

    async def stop_run(self, run: Run) -> Any:
        """STOP_RUN_PY for ``run``; never with a pid the host start did not print (0 would
        signal the exec's own process group)."""
        if run.host_pid <= 0:
            return {"skipped": "no host pid"}
        return await self.py(STOP_RUN_PY, run.work, str(run.host_pid), timeout=44)

    async def proc_map(self) -> list[dict[str, Any]]:
        out = await self.py(PROC_MAP_PY)
        return out if isinstance(out, list) else [out]

    def by_run(self, procs: list[dict[str, Any]]) -> dict[str, Any]:
        """Each run's live processes: by its host id in environ, or by its work-dir cwd."""
        out: dict[str, Any] = {}
        for label, run in self.runs.items():
            mine = [p for p in procs if p.get("state") != "Z" and (
                (run.host_id and p.get("host_id") == run.host_id)
                or p.get("cwd") == run.run_id
                or str(p.get("cwd", "")).startswith(run.run_id + "/"))]
            out[label] = {
                "count": len(mine),
                "names": dict(Counter(p["name"] for p in mine)),
                "claude": [p["pid"] for p in mine if p.get("exe") == "/usr/local/libexec/claude"],
            }
        return out

    async def wait_turn(
        self, run: Run, *, settle: float = 0.0, start_timeout: float = 180,
        timeout: float = 900, timeline: list[tuple[float, str]] | None = None,
    ) -> dict[str, Any]:
        """Poll the session like the wrapper does: busy, then the first non-busy status ends
        the turn. ``settle``: keep polling that long after it and wait again if busy comes
        back (to see a queued message's turn)."""
        timeline = timeline if timeline is not None else []
        start = time.monotonic()
        busy_seen = any(s in BUSY for _, s in timeline)
        first_idle: float | None = None
        idle_since: float | None = None
        snap: dict[str, Any] = {}
        blocked: list[Any] = []
        while time.monotonic() - start < timeout:
            snap = await self.snapshot(run)
            status = str(snap.get("status"))
            if not timeline or timeline[-1][1] != status:
                timeline.append((self.at(), status))
                _log(f"{run.label} status: {status}")
            if snap.get("blocked_on"):
                blocked.append(snap.get("blocked_on"))
            if status in BUSY:
                busy_seen = True
                idle_since = None
            elif busy_seen:
                first_idle = first_idle or self.at()
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since >= settle:
                    break
            elif time.monotonic() - start > start_timeout:
                timeline.append((self.at(), "never-busy"))
                break
            await asyncio.sleep(POLL_SECONDS)
        return {
            "timeline": timeline,
            "busy_periods": busy_periods(timeline),
            "first_idle_at": first_idle,
            "final_status": timeline[-1][1] if timeline else None,
            "runner_online": snap.get("runner_online"),
            "blocked_on": blocked[:3],
        }

    async def transcript(self, run: Run) -> dict[str, Any]:
        """The session's Claude transcript in the Sandbox: what Claude received (kind, time) and
        its latest reply (the production ``extract_summary``, run in the Sandbox). Agent-written:
        only prompt labels and the reply capped at 300 characters reach the (redacted) report."""
        found = await self.py(TRANSCRIPTS_PY, run.work)
        paths = found.get("files") if isinstance(found, dict) else None
        if not isinstance(paths, list) or not paths:
            return {"files": found}
        texts = []
        for path in paths:
            data = await self.client.download(self.sid, path, max_bytes=8 << 20)
            texts.append(data.decode("utf-8", errors="replace"))
        prompts = received_prompts("\n".join(texts))
        return {
            "files": [p.rsplit("/", 1)[-1] for p in paths],
            "prompts_received": [prompt_label(text) for _, _, text in prompts],
            "prompt_records": [(prompt_label(text), kind, at) for kind, at, text in prompts],
            "latest_reply": str(found.get("latest_reply") or "")[:300] or None,
        }

    async def items(self, run: Run) -> dict[str, Any]:
        """What the session API holds: item types, assistant text, errors."""
        code, body = await self.omni.call(
            "GET", f"/v1/sessions/{run.session_id}/items", run.host_id, params={"limit": 1000}
        )
        data = body.get("data", []) if isinstance(body, dict) else []
        kinds: Counter[str] = Counter()
        assistant: list[str] = []
        errors: list[str] = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            d = item.get("data") if isinstance(item.get("data"), dict) else item
            kinds[f"{item.get('type')}:{d.get('role', '')}"] += 1
            if item.get("type") == "message" and d.get("role") == "assistant":
                assistant.append(json.dumps(d.get("content"))[:160])
            if item.get("type") == "error":
                errors.append(f"{d.get('code')}: {str(d.get('message'))[:120]}")
        return {"http": code, "keys": sorted(body) if isinstance(body, dict) else None,
                "count": sum(kinds.values()), "types": dict(kinds),
                "assistant_text": assistant[-2:], "errors": errors[-4:]}

    # -- phases --

    async def create(self, idle_timeout: int = 3600) -> None:
        from codaf.interfaces.sandbox import SandboxSpec

        name = f"{SANDBOX_PREFIX}{secrets.token_hex(5)}"
        self.pending_name = name
        creator = jwt_claims(await self.creds.access_token())
        info = await self.client.create(SandboxSpec(name=name, idle_timeout_seconds=idle_timeout))
        self.sid = info.sandbox_id
        self.report["sandbox"] = {
            "sandbox_id": self.sid, "display_name": name, "state": info.state.value,
            "idle_timeout_s": info.idle_timeout_seconds,
            "created_at": time.time(), "persistence_enabled": False,
            # the owner token the create call carried (the creator token): claims only
            "creator_token": creator,
        }
        _log(f"sandbox {self.sid} RUNNING")
        self.save()

    async def versions(self) -> None:
        from databricks.sdk.version import __version__ as sdk_version

        rc, out, _ = await self.sh(
            "omnigent --version 2>&1 | head -n1; /usr/local/libexec/claude --version 2>&1; "
            "ug --version 2>&1 | head -n1; . /etc/os-release; echo \"$PRETTY_NAME\""
        )
        code, info = await self.omni.call("GET", "/v1/info")
        self.report["versions"] = {
            "sandbox": out.strip().splitlines(),
            "server_version": info.get("server_version") if isinstance(info, dict) else code,
            "databricks_sdk": sdk_version,
        }
        self.save()

    async def prepare(self) -> None:
        """The #290 shared-Sandbox chain: ug upgrade, ``harden`` once, ``prepare_reused`` per
        run. Both runs are prepared before any host starts: ``prepare_reused`` starts with
        ``kill -KILL -1`` (REUSED_RESET_SH), which would end a running run's host."""
        from codaf.execution.sandbox import UG_LEFT_SH, SandboxRunError, ug_upgrade
        from codaf.execution.worker_bootstrap.preparer import SandboxWorkerPreparer
        from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
        from codaf.interfaces.worker import AgentHarness, WorkerAttempt, run_folder_path

        t = time.monotonic()
        try:
            await ug_upgrade(self.client, self.sid, sleep=asyncio.sleep, monotonic=time.monotonic)
        except SandboxRunError as exc:
            # Seen once live: ug exited but a ug/ucode child was still running. Production
            # fails that attempt; the spike waits for it to end (before any hardening).
            if exc.failure_reason != "ug_upgrade_lingering":
                raise
            self.report["ug_upgrade_lingering"] = []
            for _ in range(20):
                left = (await self.sh(UG_LEFT_SH))[1].strip()
                self.report["ug_upgrade_lingering"].append(left[:200])
                if not left:
                    break
                await asyncio.sleep(3)
            else:
                raise
        self.report["ug_upgrade_s"] = round(time.monotonic() - t, 1)
        settings = WorkerGuardSettings(protected_paths=(f"/Workspace/Users/{self.me}/.bundle",))
        preparer = SandboxWorkerPreparer(settings)
        box = WorkerAttempt(
            run_id=self.box_run_id, attempt_id=f"att-{secrets.token_hex(6)}", sandbox_id=self.sid,
            harness=AgentHarness.CLAUDE, workspace_host=self.host,
            run_folder=run_folder_path(self.me, self.box_run_id), shared_sandbox=True,
        )
        t = time.monotonic()
        hardening = await preparer.harden(self.client, box)
        self.report["harden_s"] = round(time.monotonic() - t, 1)
        for run in self.runs.values():
            attempt = WorkerAttempt(
                run_id=run.run_id, attempt_id=f"att-{secrets.token_hex(6)}", sandbox_id=self.sid,
                harness=AgentHarness.CLAUDE, workspace_host=self.host, run_folder=run.run_folder,
            )
            prepared = await preparer.prepare_reused(self.client, attempt, hardening)
            rc, out, err = await self.sh(CLONE_SH, TEST_REPO, run.work, run.branch, run.run_folder,
                                         timeout=44)
            if rc != 0:
                raise RuntimeError(f"clone failed for {run.label}: {err[-300:]}")
            await self.client.upload(self.sid, f"{run.work}/codaf_wrapper.py",
                                     WRAPPER.read_bytes(), mode=0o644)
            self.report.setdefault("prepare", {})[run.label] = {
                "preflight": [(c.name.value, c.passed) for c in prepared.preflight],
                "base": out.strip()[:12],
            }
        _log("hardened once; both runs prepared and cloned")
        self.save()

    async def start_host(
        self, run: Run, host_name: str, *, data_dir: str = "", timeout: float | None = None,
        config_home: str = "",
    ) -> dict[str, Any]:
        from codaf.execution.omni import new_host_id

        run.host_id, run.host_name = new_host_id(), host_name
        cfg = {"workspace_host": self.host, "workspace_id": self.wsid,
               "host_id": run.host_id, "host_name": host_name}
        t = time.monotonic()
        extra = (data_dir, config_home) if (data_dir or config_home) else ()
        out = await self.py(HOST_START_PY, run.work, json.dumps(cfg), run.run_folder, *extra)
        run.host_pid = int(out) if isinstance(out, int) else 0
        online = False
        while time.monotonic() - t < (timeout or self.args.host_timeout):
            if await self.sessions.host_online(run.host_id):  # production check
                online = True
                break
            await asyncio.sleep(3)
        alive = await self.sh('kill -0 "$1" 2>/dev/null && echo alive || echo gone',
                              str(run.host_pid))
        result = {"host_id": run.host_id, "name": host_name, "data_dir": data_dir or "~/.omnigent",
                  "pid": run.host_pid, "online": online, "process": alive[1].strip(),
                  "after_s": round(time.monotonic() - t, 1)}
        if not online:
            result["log"] = (await self.sh('tail -c 1200 "$1"', f"{run.work}/omni-host.log"))[1]
        _log(f"host {run.label} {({k: v for k, v in result.items() if k != 'log'})}")
        return result

    async def hosts(self) -> None:
        """Host A as production starts it today. Host B first the same way (one home, one
        ``~/.omnigent``), then with its own ``OMNIGENT_DATA_DIR`` and its own host name.
        ``--probe-same-name`` instead gives B its own data dir but A's name, and stops there:
        Omnigent keys hosts by (owner, name), and live the second registration took the name
        (A's host then answered 404)."""
        a, b = self.runs["A"], self.runs["B"]
        res: dict[str, Any] = {"A": await self.start_host(a, self.sid)}
        self.report["hosts"] = res
        if not res["A"]["online"]:
            raise RuntimeError("host A never came online")
        res["B_as_today"] = await self.start_host(b, self.sid, timeout=30)
        if not res["B_as_today"]["online"]:
            res["B_as_today_stop"] = await self.stop_run(b)
        res["A_after_B_as_today"] = await self.host_status(a.host_id)
        self.save()
        self.gate(
            "1-pre: a second host starts next to the first as production starts it today "
            "(one home, one ~/.omnigent)",
            res["B_as_today"]["online"] and res["A_after_B_as_today"].get("status") == "online",
            {k: res["B_as_today"].get(k) for k in ("online", "process", "log")}, finding=True,
        )
        data = f"{b.work}/omni-data"
        name = self.sid if self.args.probe_same_name else f"{self.sid[:52]}-run-b"
        res["B"] = await self.start_host(b, name, data_dir=data)
        res["A_after_B"] = await self.host_status(a.host_id)
        res["B_final"] = await self.host_status(b.host_id)
        self.report["procs_two_hosts"] = self.by_run(await self.proc_map())
        self.save()
        if self.args.probe_same_name:
            self.gate("1-pre: a second host (own data dir) may reuse the first host's name",
                      res["A_after_B"].get("status") == "online", res["A_after_B"], finding=True)
            raise RuntimeError("--probe-same-name ends here")
        if not res["B"]["online"] or res["A_after_B"].get("status") != "online":
            raise RuntimeError(f"hosts not both online: A {res['A_after_B']}, B {res['B_final']}")

    async def sessions_open(self) -> None:
        from codaf.execution.codaf_wrapper import _has_claude_terminal
        from codaf.execution.omni import session_web_url

        for run in self.runs.values():
            run.session_id = await self.sessions.open_session(  # production: pinned agent
                host_id=run.host_id, workspace=run.repo, title=f"PartyFact spike #311 {run.label}"
            )
            t = time.monotonic()
            while time.monotonic() - t < 180:
                snap = await self.snapshot(run)
                if (snap.get("host_id") == run.host_id and snap.get("runner_online") is True
                        and _has_claude_terminal(snap)):
                    break
                await asyncio.sleep(2)
            else:
                raise RuntimeError(f"session {run.label}'s runner never became ready")
            await asyncio.sleep(3)  # claude's input is ready shortly after its terminal
            self.report.setdefault("sessions", {})[run.label] = {
                "id": run.session_id, "ready_s": round(time.monotonic() - t, 1),
                "url": session_web_url(self.host, self.wsid, run.session_id),
                "snapshot_keys": sorted(snap),
            }
            _log(f"session {run.label} {run.session_id} ready")
        self.save()

    async def check1_side_by_side(self) -> None:
        a, b = self.runs["A"], self.runs["B"]
        posts = [await self.post(a, "A1"), await self.post(b, "B1")]
        ta, tb = await asyncio.gather(self.wait_turn(a), self.wait_turn(b))
        files = {"a.txt in A": await self.cat(a, "a.txt"), "b.txt in B": await self.cat(b, "b.txt"),
                 "a.txt in B": await self.cat(b, "a.txt"), "b.txt in A": await self.cat(a, "b.txt")}
        procs = self.by_run(await self.proc_map())
        overlap = (ta["busy_periods"] and tb["busy_periods"]
                   and ta["busy_periods"][0][0] < (tb["busy_periods"][0][1] or 1e9)
                   and tb["busy_periods"][0][0] < (ta["busy_periods"][0][1] or 1e9))
        ok = (files["a.txt in A"].strip() == "A1" and files["b.txt in B"].strip() == "B1"
              and "No such file" in files["a.txt in B"] and "No such file" in files["b.txt in A"]
              and ta["final_status"] == "idle" and tb["final_status"] == "idle"
              and bool(procs["A"]["claude"]) and bool(procs["B"]["claude"]))
        self.report["check1_first_turns"] = {"posts": posts, "A": ta, "B": tb, "files": files,
                                             "turns_overlapped": bool(overlap), "procs": procs}
        self.gate("1a: two hosts, two sessions, two clones work side by side", ok,
                  {"files": files, "procs": procs, "overlapped": bool(overlap)})

    async def check5_busy_message(self) -> None:
        a = self.runs["A"]
        timeline: list[tuple[float, str]] = []
        first = await self.post(a, "A2")
        start = time.monotonic()
        while time.monotonic() - start < 180:
            status = str((await self.snapshot(a)).get("status"))
            if not timeline or timeline[-1][1] != status:
                timeline.append((self.at(), status))
            if status in BUSY:
                break
            await asyncio.sleep(1)
        await asyncio.sleep(10)  # mid tool call (the 40 s sleep)
        status_at_post = str((await self.snapshot(a)).get("status"))
        timeline.append((self.at(), status_at_post))
        queued = await self.post(a, "A3")
        queued["status_at_post"] = status_at_post
        turn = await self.wait_turn(a, settle=45, timeline=timeline, timeout=600)
        files = {"slow.txt": await self.cat(a, "slow.txt"),
                 "queued.txt": await self.cat(a, "queued.txt")}
        tr = await self.transcript(a)
        items = await self.items(a)
        snap = await self.snapshot(a)
        delivered_once = tr.get("prompts_received", []).count("A3") == 1
        first_idle_after_both = None
        if turn["busy_periods"]:
            first_idle_after_both = len(turn["busy_periods"]) == 1
        self.report["check5_busy_message"] = {
            "posts": [first, queued], "turn": turn, "files": files, "transcript": tr,
            "items": items, "snapshot": {k: snap.get(k) for k in (
                "status", "runner_online", "blocked_on", "host_id", "workspace")},
            "inputs": pending_summary(snap),
            "snapshot_keys": sorted(snap),
        }
        self.gate(
            "5a: a message posted to a BUSY session is accepted (202 queued) and delivered once",
            queued["http"] in (200, 202) and status_at_post in BUSY and delivered_once
            and files["queued.txt"].strip() == "queued" and files["slow.txt"].strip() == "slow",
            {"post": queued, "files": files, "prompts": tr.get("prompts_received")},
        )
        self.gate(
            "5b: busy -> idle still detected (ends idle, not stuck busy or blocked)",
            turn["final_status"] == "idle" and not turn["blocked_on"],
            {"busy_periods": turn["busy_periods"], "one_busy_period": first_idle_after_both,
             "timeline": turn["timeline"]},
        )
        self.gate(
            "5c: the worker's latest reply text can be read from the Omnigent session API",
            bool(items["assistant_text"]),
            {"items": items, "latest_reply_from_sandbox_transcript": tr.get("latest_reply")},
            finding=True,
        )
        self.gate(
            "5d: the latest reply can be read from the session's transcript in the Sandbox",
            "done-queued" in str(tr.get("latest_reply") or ""),
            {"latest_reply": tr.get("latest_reply"), "files": tr.get("files")},
        )

    async def check2_idle_second_message(self) -> None:
        b = self.runs["B"]
        idle_for = self.at() - (self.report["check1_first_turns"]["B"]["first_idle_at"] or 0)
        post = await self.post(b, "B2")
        turn = await self.wait_turn(b)
        content = await self.cat(b, "b.txt")
        self.report["check2_idle_second_message"] = {"idle_for_s": round(idle_for, 1),
                                                     "post": post, "turn": turn, "b_txt": content}
        self.gate("2a: an idle session takes a second message, edits, goes busy -> idle again",
                  "B2" in content and turn["final_status"] == "idle"
                  and len(turn["busy_periods"]) == 1,
                  {"idle_for_s": round(idle_for, 1), "timeline": turn["timeline"],
                   "b_txt": content})

    async def probe_relaunch(self) -> None:
        """2c: does the chat keep its conversation when the session's runner is relaunched?
        Omnigent resumes claude only from the claude session id its bridge hooks capture
        (``external_session_id``), and ``allowManagedHooksOnly`` keeps those hooks off."""
        b = self.runs["B"]
        memo = await self.post(b, "MEMO")
        memo_turn = await self.wait_turn(b)
        before = await self.transcript(b)
        patched: Any = None
        if self.args.probe_resume_fix:
            # Tell Omnigent the claude session id itself (the transcript's uuid file name),
            # which its bridge hooks would have captured: `PATCH /v1/sessions/{id}` takes it.
            names = before.get("files") if isinstance(before.get("files"), list) else []
            claude_sid = names[-1].removesuffix(".jsonl") if names else ""
            if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                            claude_sid):
                patched = (await self.omni.call(
                    "PATCH", f"/v1/sessions/{b.session_id}", b.host_id,
                    {"external_session_id": claude_sid}))[0]
        ended = await self.py(END_RUNNER_PY, b.host_id, str(b.host_pid))
        offline: list[Any] = []
        for _ in range(30):
            snap = await self.snapshot(b)
            offline.append((self.at(), snap.get("status"), snap.get("runner_online")))
            if snap.get("runner_online") is False:
                break
            await asyncio.sleep(2)
        recall = await self.post(b, "RECALL")
        turn = await self.wait_turn(b, timeout=300)
        after = await self.transcript(b)
        snap = await self.snapshot(b)
        claude = await self.py(CLAUDE_RESUME_PY, b.repo)
        res = {
            "memo": memo, "memo_turn": memo_turn["timeline"], "ended": ended,
            "runner_after_end": offline[-3:], "recall": recall, "turn": turn,
            "files_before": before.get("files"), "files_after": after.get("files"),
            "reply_before": before.get("latest_reply"), "reply_after": after.get("latest_reply"),
            "external_session_id_set": bool(snap.get("external_session_id")),
            "external_session_id_patch": patched,
            "claude_after": claude, "host_B": await self.host_status(b.host_id),
        }
        self.report["probe_relaunch"] = res
        fix = self.args.probe_resume_fix
        self.gate(
            ("2d: with PartyFact setting external_session_id, a relaunched runner resumes the "
             "conversation" if fix else
             "2c: after its runner is relaunched, the chat keeps its conversation") +
            " (recalls the code word)", "ORCHID-7" in str(after.get("latest_reply") or ""),
            {k: res[k] for k in ("ended", "files_before", "files_after", "reply_after",
                                 "external_session_id_set", "external_session_id_patch",
                                 "claude_after")},
            finding=not fix,
        )

    async def wait_runner(self, run: Run) -> float:
        from codaf.execution.codaf_wrapper import _has_claude_terminal

        t = time.monotonic()
        while time.monotonic() - t < 180:
            snap = await self.snapshot(run)
            if (snap.get("host_id") == run.host_id and snap.get("runner_online") is True
                    and _has_claude_terminal(snap)):
                await asyncio.sleep(3)
                return round(time.monotonic() - t, 1)
            await asyncio.sleep(2)
        raise RuntimeError(f"session {run.label}'s runner never became ready")

    async def claude_sid(self, run: Run) -> str:
        found = await self.py(TRANSCRIPTS_PY, run.work)
        names = found.get("files") if isinstance(found, dict) else None
        sid = str(names[-1]).rsplit("/", 1)[-1].removesuffix(".jsonl") if names else ""
        uuid_re = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
        return sid if re.fullmatch(uuid_re, sid) else ""

    async def resume_on_relaunch(self, run: Run) -> dict[str, Any]:
        """Store ``--resume <claude session id>`` in the session's ``terminal_launch_args``
        (``PATCH /v1/sessions/{id}``), so whatever relaunches the runner resumes it."""
        from codaf.execution.omni import OMNI_LAUNCH_ARGS

        sid = await self.claude_sid(run)
        if not sid:
            return {"patched": None, "claude_sid": ""}
        code, _ = await self.omni.call(
            "PATCH", f"/v1/sessions/{run.session_id}", run.host_id,
            {"terminal_launch_args": [*OMNI_LAUNCH_ARGS, "--resume", sid]})
        snap = await self.snapshot(run)
        return {"patched": code, "claude_sid": sid,
                "stored_resume": "--resume" in (snap.get("terminal_launch_args") or [])}

    async def resume_in_new_session(self, run: Run, claude_sid: str) -> dict[str, Any]:
        """The fallback: a fresh Omni session on the run's host and repo whose claude starts
        with ``--resume <claude session id>``. The run then points at the new session."""
        import dataclasses

        from codaf.execution.omni import CLAUDE_NATIVE_AGENT_ID, OMNI_LAUNCH_ARGS

        code, body = await self.omni.call("POST", "/v1/sessions", run.host_id, {
            "agent_id": CLAUDE_NATIVE_AGENT_ID,
            "title": f"PartyFact spike #311 {run.label} resumed",
            "initial_items": [],
            "terminal_launch_args": [*OMNI_LAUNCH_ARGS, "--resume", claude_sid]})
        new = dataclasses.replace(run, session_id=str(body.get("id"))
                                  if isinstance(body, dict) else "")
        launch, _ = await self.omni.call("POST", f"/v1/hosts/{run.host_id}/runners", run.host_id,
                                         {"session_id": new.session_id, "workspace": run.repo})
        out: dict[str, Any] = {"create_http": code, "runner_http": launch,
                               "session_id": new.session_id}
        try:
            out["ready_s"] = await self.wait_runner(new)
            out["recall"] = await self.recall(new)
        except RuntimeError as exc:
            out["error"] = str(exc)
        self.gate("R2a': a new Omni session whose claude starts with --resume keeps the chat",
                  bool(out.get("recall", {}).get("recalled")), out)
        return out

    async def recall(self, run: Run) -> dict[str, Any]:
        post = await self.post(run, "RECALL")
        turn = await self.wait_turn(run, timeout=300)
        tr = await self.transcript(run)
        claude = await self.py(CLAUDE_RESUME_PY, run.repo)
        return {"post": post, "timeline": turn["timeline"], "files": tr.get("files"),
                "reply": tr.get("latest_reply"), "claude": claude,
                "recalled": "ORCHID-7" in str(tr.get("latest_reply") or "")}

    async def reconnect_probe(self) -> None:
        """Why the runner drops after about an hour, and whether a reconnect keeps the chat.

        A: runner launched by the owner (as the app does), its host given
           ``runner.idle_timeout_s: 0``. B: launched by the owner, Omnigent's default watchdog,
           and ``--resume <claude session id>`` stored in its launch args. C: its runner launched
           on the Sandbox's own token from inside the Sandbox, default watchdog. Each run has its
           own data dir and host name. All three are told a code word, B's runner is ended once
           at once (a forced reconnect), then all sit idle and are asked for the word."""
        from codaf.execution.omni import (
            CLAUDE_NATIVE_AGENT_ID,
            OMNI_LAUNCH_ARGS,
            session_web_url,
        )

        await self.create()
        await self.prepare()
        await self.versions()
        res: dict[str, Any] = {}
        self.report["reconnect"] = res
        for label, run in self.runs.items():
            config_home = ""
            if label == "A":
                config_home = f"{run.work}/omni-config"
                res["A_config"] = await self.py(CONFIG_HOME_PY, config_home, "0")
            res[f"host_{label}"] = await self.start_host(
                run, f"{self.sid[:52]}-run-{label.lower()}", data_dir=f"{run.work}/omni-data",
                config_home=config_home)
            if not res[f"host_{label}"]["online"]:
                raise RuntimeError(f"host {label} never came online")
        for label, run in self.runs.items():
            launch_token = jwt_claims(await self.creds.access_token())
            if label == "C":
                code, body = await self.omni.call("POST", "/v1/sessions", run.host_id, {
                    "agent_id": CLAUDE_NATIVE_AGENT_ID,
                    "title": "PartyFact spike #311 C", "initial_items": [],
                    "terminal_launch_args": list(OMNI_LAUNCH_ARGS)})
                run.session_id = str(body.get("id")) if isinstance(body, dict) else ""
                launched = await self.py(SANDBOX_RUNNER_PY, f"{self.host}/api/2.0/omnigent",
                                         self.wsid, run.host_id, run.session_id, run.repo)
                res["C_launch"] = {"create_http": code, "runner_launch": launched,
                                   "token": "sandbox"}
            else:
                run.session_id = await self.sessions.open_session(
                    host_id=run.host_id, workspace=run.repo,
                    title=f"PartyFact spike #311 {label}")
                res[f"{label}_launch"] = {"token": "owner", "owner_token": launch_token}
            res[f"{label}_ready_s"] = await self.wait_runner(run)
            res[f"{label}_url"] = session_web_url(self.host, self.wsid, run.session_id)
        self.save()
        for run in self.runs.values():
            await self.post(run, "MEMO")
        for run in self.runs.values():
            await self.wait_turn(run)
        b = self.runs["B"]
        res["B_resume_patch"] = await self.resume_on_relaunch(b)
        res["B_forced_end"] = await self.py(END_RUNNER_PY, b.host_id, str(b.host_pid))
        for _ in range(30):
            if (await self.snapshot(b)).get("runner_online") is False:
                break
            await asyncio.sleep(2)
        res["B_forced_recall"] = await self.recall(b)
        self.gate("R2a: a forced reconnect with --resume in the launch args keeps the chat",
                  res["B_forced_recall"]["recalled"], res["B_forced_recall"])
        if not res["B_forced_recall"]["recalled"] and res["B_resume_patch"].get("claude_sid"):
            res["B_new_session"] = await self.resume_in_new_session(
                b, res["B_resume_patch"]["claude_sid"])
        idle_from = {label: time.time() for label in self.runs}
        samples: list[dict[str, Any]] = []
        res["samples"] = samples
        minutes = self.args.soak_minutes
        while time.time() - idle_from["A"] < minutes * 60:
            await asyncio.sleep(SAMPLE_SECONDS)
            sample: dict[str, Any] = {"at_min": round(
                (time.time() - self.report["sandbox"]["created_at"]) / 60, 1)}
            for label, run in self.runs.items():
                snap = await self.snapshot(run)
                sample[label] = (snap.get("status"), snap.get("runner_online"))
            sample["sandbox_token"] = await self.py(SANDBOX_JWT_PY, self.host, "")
            samples.append(sample)
            _log(f"reconnect sample {sample['at_min']} min: "
                 f"{ {k: sample[k] for k in self.runs} }")
            self.save()
        for label, run in self.runs.items():
            res[f"{label}_final_recall"] = await self.recall(run)
            res[f"{label}_final_recall"]["idle_min"] = round(
                (time.time() - idle_from[label]) / 60, 1)
        self.save()

        def went_offline(label: str) -> bool:
            return any(smp[label][1] is False for smp in samples)

        a_exp = (res["A_launch"]["owner_token"] or {}).get("exp") or 0
        self.gate(
            "R1a: with runner.idle_timeout_s 0, the owner-launched runner stays online past "
            "70 min idle and past its launching owner token's exp",
            not went_offline("A") and res["A_final_recall"]["recalled"]
            and time.time() > a_exp and res["A_final_recall"]["idle_min"] >= 70,
            {"offline_seen": went_offline("A"), "launch_token_exp": a_exp,
             "recall": res["A_final_recall"]},
        )
        self.gate(
            "R1b: with Omnigent's default watchdog, the runner goes offline after about an "
            "hour idle, whether the owner (B) or the Sandbox token (C) launched it",
            went_offline("B") and went_offline("C"),
            {"B": [(smp["at_min"], smp["B"]) for smp in samples],
             "C": [(smp["at_min"], smp["C"]) for smp in samples]},
        )
        self.gate(
            "R2b: after its natural drop, B's relaunch resumes the chat (--resume in its "
            "launch args)", went_offline("B") and res["B_final_recall"]["recalled"],
            res["B_final_recall"],
        )
        self.gate("R2c: C (no --resume stored) after its natural drop remembers the chat",
                  res["C_final_recall"]["recalled"], res["C_final_recall"], finding=True)

    async def check1_stop_one(self) -> None:
        a, b = self.runs["A"], self.runs["B"]
        before = self.by_run(await self.proc_map())
        code, body = await self.omni.call(
            "POST", f"/v1/sessions/{a.session_id}/events", a.host_id,
            {"type": "stop_session", "data": {}},
        )
        stop = await self.stop_run(a)
        await asyncio.sleep(5)
        after = self.by_run(await self.proc_map())
        hosts = {"A": await self.host_status(a.host_id), "B": await self.host_status(b.host_id)}
        snap_a = await self.snapshot(a)
        post = await self.post(b, "B3")
        turn = await self.wait_turn(b)
        content = await self.cat(b, "b.txt")
        # the host server may report A online a while after its process ended (#199)
        await asyncio.sleep(20)
        hosts_later = {"A": await self.host_status(a.host_id)}
        self.report["check1_stop_one"] = {
            "stop_session_http": code, "stop_session_body": body, "stop_run": stop,
            "procs_before": before, "procs_after": after, "hosts": hosts,
            "hosts_later": hosts_later, "session_A_status": snap_a.get("status"),
            "post": post, "turn": turn, "b_txt": content,
        }
        ok = (isinstance(stop, dict) and stop.get("host_alive") is False
              and not stop.get("claude_after")
              and after["B"]["claude"] == before["B"]["claude"] and hosts["B"]["status"] == "online"
              and "B3" in content and turn["final_status"] == "idle")
        self.gate("1b: stopping A (session, host, claude) leaves B's host, claude and chat working",
                  ok, {"stop": stop, "before": before, "after": after, "hosts": hosts,
                       "b_turn": turn["timeline"]})
        self.gate("1c: nothing of A is left running after its stop (runner, tmux, children)",
                  after["A"]["count"] == 0, {"A_after": after["A"]}, finding=True)

    async def check3_sign_in(self) -> None:
        """What only the owner's sign-in can do, and what is left without it."""
        import requests

        from codaf.execution.sandbox_sdk import SdkSandboxClient

        b = self.runs["B"]
        owner = await self.creds.access_token()
        resp = await asyncio.to_thread(requests.post, f"{self.host}/oidc/v1/token", data={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": owner,
            "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
            "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "scope": OBO_SCOPES,
        }, timeout=30)
        res: dict[str, Any] = {"exchange_http": resp.status_code}
        if resp.status_code == 200:
            obo = resp.json()["access_token"]
            res["obo_claims"] = jwt_claims(obo)
            res["obo_get_session"] = (await self.omni.call(
                "GET", f"/v1/sessions/{b.session_id}", b.host_id, token=obo))[0]
            from codaf.execution.codaf_wrapper import message_event

            res["obo_post_event"] = (await self.omni.call(
                "POST", f"/v1/sessions/{b.session_id}/events", b.host_id,
                message_event(PROMPTS["OBO"]), token=obo))[0]
            obo_client = SdkSandboxClient(workspace_host=self.host,
                                          credential_provider=StaticToken(obo))
            try:
                ex = await obo_client.exec(self.sid, ["/bin/echo", "obo-exec-ok"])
                res["obo_sandbox_exec"] = {"exit": ex.exit_code, "out": ex.stdout.strip()}
            except Exception as exc:  # noqa: BLE001 - the answer is the evidence
                res["obo_sandbox_exec"] = type(exc).__name__ + ": " + str(exc)[:160]
            try:
                from databricks.sdk import WorkspaceClient

                wo = WorkspaceClient(host=self.host, token=obo, auth_type="pat")
                st = await asyncio.to_thread(
                    wo.workspace.get_status, b.run_folder.removeprefix("/Workspace"))
                res["obo_run_folder_status"] = str(st.object_type)
            except Exception as exc:  # noqa: BLE001
                res["obo_run_folder_status"] = type(exc).__name__
        res["sandbox_token"] = await self.py(SANDBOX_JWT_PY, self.host, self._owner_sub(owner))
        self.report["check3_sign_in"] = res
        self.gate(
            "3a: with only the app's OBO scopes (signed out of secure code), the app can still "
            "read or message the worker's Omnigent session",
            None if resp.status_code != 200
            else res.get("obo_get_session") == 200 and res.get("obo_post_event") in (200, 202),
            {k: res.get(k) for k in ("obo_claims", "obo_get_session", "obo_post_event")},
            finding=True,
        )
        self.gate(
            "3b: with only the app's OBO scopes, the app can still exec in the Sandbox",
            None if resp.status_code != 200
            else isinstance(res.get("obo_sandbox_exec"), dict)
            and res["obo_sandbox_exec"].get("exit") == 0,
            {k: res.get(k) for k in ("obo_sandbox_exec", "obo_run_folder_status")},
            finding=True,
        )
        if res.get("obo_post_event") in (200, 202):
            await self.wait_turn(b)  # an OBO post was accepted after all: let its turn end
        self.save()

    @staticmethod
    def _owner_sub(token: str) -> str:
        try:
            part = token.split(".")[1]
            return str(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["sub"])
        except (IndexError, ValueError, KeyError):
            return ""

    async def sample(self) -> dict[str, Any]:
        b = self.runs["B"]
        snap = await self.snapshot(b)
        rc, out, _ = await self.sh(HOST_LOG_SH, f"{b.work}/omni-host.log")
        lines = out.strip().splitlines()
        return {
            "at_min": round((time.time() - self.report["sandbox"]["created_at"]) / 60, 1),
            "host_B": await self.host_status(b.host_id),
            "session_B": {"status": snap.get("status"), "runner_online": snap.get("runner_online")},
            "sandbox_token": await self.py(SANDBOX_JWT_PY, self.host,
                                           self._owner_sub(await self.creds.access_token())),
            "tunnel_lines": lines[0] if lines else "",
            "log": lines[1:],
        }

    async def soak(self) -> None:
        b = self.runs["B"]
        await self.wait_turn(b, start_timeout=5, timeout=60)  # idle now
        idle_from = time.time()
        samples: list[dict[str, Any]] = []
        self.report["soak"] = {"idle_from": idle_from, "samples": samples}
        while time.time() - idle_from < self.args.soak_minutes * 60:
            samples.append(await self.sample())
            _log(f"soak sample {samples[-1]['at_min']} min: host {samples[-1]['host_B']}")
            self.save()
            left = self.args.soak_minutes * 60 - (time.time() - idle_from)
            await asyncio.sleep(max(1.0, min(SAMPLE_SECONDS, left)))
        idle_min = round((time.time() - idle_from) / 60, 1)
        post = await self.post(b, "B4")
        turn = await self.wait_turn(b)
        content = await self.cat(b, "b.txt")
        samples.append(await self.sample())
        self.report["soak"]["inputs_B"] = pending_summary(await self.snapshot(b))
        iats = sorted({s["sandbox_token"].get("iat") for s in samples
                       if isinstance(s.get("sandbox_token"), dict)} - {None})
        creator_exp = self.report["sandbox"]["creator_token"].get("exp") or 0
        first_exp = (samples[0]["sandbox_token"] or {}).get("exp") or 0
        now = time.time()
        self.report["soak"].update({"idle_min": idle_min, "post": post, "turn": turn,
                                    "b_txt": content, "token_iats": iats,
                                    "past_creator_exp": now > creator_exp,
                                    "past_first_sandbox_exp": now > first_exp})
        self.gate(
            f"2b: after {idle_min} min idle (token rotation) the session takes a message and edits",
            "B4-soak" in content and turn["final_status"] == "idle" and len(iats) >= 2,
            {"idle_min": idle_min, "timeline": turn["timeline"], "token_iats": iats,
             "b_txt": content, "past_creator_exp": now > creator_exp,
             "past_first_sandbox_exp": now > first_exp},
        )
        last = samples[-1]
        token = last.get("sandbox_token") if isinstance(last.get("sandbox_token"), dict) else {}
        self.gate(
            "3c: the worker keeps its own credential after the creator token expired (the "
            "Sandbox token rotates and still works; the host stays online)",
            now > creator_exp and token.get("scim_me") == "200" and len(iats) >= 2
            and last["host_B"].get("status") == "online" and "B4-soak" in content,
            {"creator_token": self.report["sandbox"]["creator_token"], "last_sample": last,
             "token_iats": iats},
        )

    async def hook_logs(self) -> None:
        """Each run's pf-guard / pf-judge log, counted, before cleanup deletes the run folders.
        The run folder is agent-writable (convenience, not audit), so only counts and the
        hooks' own denial reasons are kept."""
        from databricks.sdk.service.workspace import ExportFormat

        out: dict[str, Any] = {}
        for run in self.runs.values():
            entry: dict[str, Any] = {}
            for name in ("hook_events.jsonl", "approval_requests.jsonl"):
                path = f"{run.run_folder.removeprefix('/Workspace')}/{name}"
                try:
                    blob = await asyncio.to_thread(
                        self.w.workspace.export, path, format=ExportFormat.AUTO)
                    text = base64.b64decode(blob.content or "").decode("utf-8", "replace")
                except Exception as exc:  # noqa: BLE001 - absent is an answer too
                    entry[name] = type(exc).__name__
                    continue
                rows = [json.loads(x) for x in text.splitlines() if x.strip().startswith("{")]
                if name == "hook_events.jsonl":
                    entry[name] = dict(Counter(
                        f"{r.get('hook')}:{r.get('tool')}:"
                        f"{r.get('decision') or ('blocked' if r.get('blocked') else 'pass')}"
                        for r in rows))
                else:
                    entry[name] = [str(r.get("reason"))[:160] for r in rows]
            out[run.label] = entry
        self.report["hook_logs"] = out
        self.save()

    async def cleanup(self) -> None:
        """Delete the Sandbox first (a second signal no longer cancels this), then end the
        sessions (they live on the server) and delete this run's folders."""
        with contextlib.suppress(RuntimeError, ValueError):
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGHUP):
                loop.add_signal_handler(sig, lambda: None)
        result: dict[str, Any] = {}
        if not self.sid and self.pending_name:
            try:
                left = await self.client.list_sandboxes(name_prefix=self.pending_name)
                for box in left:
                    await self.client.delete(box.sandbox_id)
                result["deleted_by_name"] = [b.sandbox_id for b in left]
            except Exception as exc:  # noqa: BLE001
                result["delete_by_name_error"] = type(exc).__name__
        if self.sid:
            try:
                await self.client.delete(self.sid)
                for _ in range(30):
                    if await self.client.get(self.sid) is None:
                        break
                    await asyncio.sleep(2)
                result["sandbox_gone"] = await self.client.get(self.sid) is None
            except Exception as exc:  # noqa: BLE001 - report it, never mask the run's own error
                result["delete_error"] = type(exc).__name__
            try:
                left = await self.client.list_sandboxes(name_prefix=SANDBOX_PREFIX)
                result["remaining_pf_spike_311"] = [s.sandbox_id for s in left]
            except Exception as exc:  # noqa: BLE001
                result["list_error"] = type(exc).__name__
        for run in self.runs.values():
            if run.session_id:
                with contextlib.suppress(Exception):
                    result[f"stop_session_{run.label}"] = (await self.omni.call(
                        "POST", f"/v1/sessions/{run.session_id}/events", run.host_id,
                        {"type": "stop_session", "data": {}}))[0]
        from codaf.interfaces.worker import run_folder_path

        for run_id in (self.box_run_id, *(r.run_id for r in self.runs.values())):
            path = run_folder_path(self.me, run_id).removeprefix("/Workspace")
            try:
                await asyncio.to_thread(self.w.workspace.delete, path, recursive=True)
                result[f"run_folder_deleted_{run_id[-3:]}"] = True
            except Exception as exc:  # noqa: BLE001 - absent is fine
                result[f"run_folder_deleted_{run_id[-3:]}"] = type(exc).__name__
        self.report["cleanup"] = result
        _log(f"cleanup {result}")
        if self.sid or self.pending_name:
            self.gate("the spike Sandbox is deleted",
                      result.get("sandbox_gone", True) is True
                      and not any(k.endswith("error") for k in result)
                      and self.sid not in result.get("remaining_pf_spike_311", []), result)
        self.save()

    async def idle_probe(self) -> None:
        """Do exec polls count as activity for the inactivity timeout? One Sandbox with a short
        timeout and an idle Omnigent host (no turn): exec every 15 s for twice the timeout,
        then no exec at all (state read with a control-plane ``get`` once a minute), then the
        same without the host. Then: does the platform take 0 (no idle stop) with persistence
        off? (``SandboxSpec`` allows 0 only with persistence on; #290 verified it there.)"""
        from codaf.interfaces.sandbox import SandboxState

        timeout = int(self.args.idle_probe)
        a = self.runs["A"]
        await self.create(idle_timeout=timeout)
        await self.prepare()  # as a real run: hardened, cloned, the wrapper uploaded
        res: dict[str, Any] = {"timeout_s": timeout, "host": await self.start_host(a, self.sid)}
        self.report["idle_probe"] = res

        async def state() -> str:
            info = await self.client.get(self.sid)
            return "gone" if info is None else info.state.value

        exec_phase: list[tuple[float, str]] = []
        start = time.monotonic()
        while time.monotonic() - start < 2 * timeout:
            await self.client.exec(self.sid, ["/bin/true"], timeout_seconds=20)
            exec_phase.append((round(time.monotonic() - start), await state()))
            await asyncio.sleep(15)
        res["exec_every_15s"] = {"samples": len(exec_phase), "states": sorted(
            {s for _, s in exec_phase}), "last": exec_phase[-1]}
        self.save()

        async def quiet(label: str) -> bool:
            seen: list[tuple[float, str, Any]] = []
            t = time.monotonic()
            while time.monotonic() - t < timeout + 300:
                await asyncio.sleep(60)
                st = await state()
                seen.append((round(time.monotonic() - t), st,
                             (await self.host_status(a.host_id)).get("status")))
                if st != SandboxState.RUNNING.value:
                    break
            res[label] = seen
            self.save()
            return seen[-1][1] != SandboxState.RUNNING.value

        stopped = await quiet("no_exec_host_connected")
        if not stopped:
            res["host_stop"] = await self.stop_run(a)  # the last exec of the probe
            await quiet("no_exec_no_host")
        self.gate(
            f"idle: exec every 15 s keeps a Sandbox with a {timeout} s inactivity timeout running",
            res["exec_every_15s"]["states"] == [SandboxState.RUNNING.value],
            res["exec_every_15s"],
        )
        self.gate(
            "idle: with no exec, an idle Omnigent host alone does not keep it running",
            stopped, res["no_exec_host_connected"][-3:], finding=True,
        )
        await self.cleanup()
        self.sid = self.pending_name = ""
        res["zero_timeout_ephemeral"] = await self.zero_timeout_probe()
        self.save()

    async def zero_timeout_probe(self) -> dict[str, Any]:
        """Create (raw SDK) with persistence off and inactivity 0, read it back, delete it."""
        from databricks.sdk.service import sandbox as sdk

        from codaf.execution.sandbox_sdk import _duration, new_sandbox_id

        name = f"{SANDBOX_PREFIX}{secrets.token_hex(5)}"
        sid = new_sandbox_id(name)
        self.sid, self.pending_name = sid, name  # so an interrupted run's cleanup deletes it
        body = sdk.Sandbox(display_name=name, spec=sdk.SandboxSpec(
            compute=sdk.ComputeSpec(inactivity_timeout=_duration(0)),
            storage=sdk.StorageSpec(persistence_enabled=False)))
        out: dict[str, Any] = {"sandbox_id": sid}
        try:
            await self.client._call("create", lambda api: api.create_sandbox(body, sid))
            info = await self.client.get(sid)
            out["accepted"] = info is not None
            out["read_back_idle_timeout_s"] = info.idle_timeout_seconds if info else None
            out["state"] = info.state.value if info else None
        except Exception as exc:  # noqa: BLE001 - the refusal is the answer
            out["accepted"] = False
            out["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        finally:
            with contextlib.suppress(Exception):
                await self.client.delete(sid)
            for _ in range(30):
                if await self.client.get(sid) is None:
                    break
                await asyncio.sleep(2)
            out["gone"] = (await self.client.get(sid)) is None
        if out["gone"]:
            self.sid = self.pending_name = ""
        self.gate("idle: the zero-timeout Sandbox is deleted", out["gone"], out)
        return out

    async def run(self) -> int:
        if self.args.probe_reconnect:
            try:
                await self.reconnect_probe()
            except Exception as exc:
                self.report["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
                _log(f"ERROR {self.report['error']}")
            finally:
                await self.cleanup()
            failed = [g.name for g in self.gates if g.verdict == "FAIL"]
            return 1 if failed or "error" in self.report else 0
        if self.args.idle_probe:
            try:
                await self.idle_probe()
            except Exception as exc:
                self.report["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
                _log(f"ERROR {self.report['error']}")
            finally:
                if self.sid or self.pending_name:
                    await self.cleanup()
            failed = [g.name for g in self.gates if g.verdict == "FAIL"]
            return 1 if failed or "error" in self.report else 0
        try:
            await self.create()
            await self.prepare()
            await self.versions()
            await self.hosts()
            await self.sessions_open()
            await self.check1_side_by_side()
            await self.soft("check5", self.check5_busy_message())
            await self.soft("check2", self.check2_idle_second_message())
            if self.args.probe_relaunch:
                await self.soft("probe_relaunch", self.probe_relaunch())
            await self.soft("check1_stop", self.check1_stop_one())
            await self.soft("check3", self.check3_sign_in())
            if self.args.skip_soak:
                self.gate("2b: soak >= 65 min", None, "skipped (--skip-soak)")
            else:
                await self.soak()
            await self.soft("hook_logs", self.hook_logs())
        except Exception as exc:
            self.report["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
            _log(f"ERROR {self.report['error']}")
        finally:
            await self.cleanup()
        failed = [g.name for g in self.gates if g.verdict == "FAIL"]
        _log(f"done: {len(self.gates)} gates, {len(failed)} failed")
        return 1 if failed or "error" in self.report or "phase_errors" in self.report else 0

    async def soft(self, name: str, phase: Any) -> None:
        try:
            await phase
        except Exception as exc:  # noqa: BLE001 - recorded as this phase's error
            self.report.setdefault("phase_errors", {})[name] = f"{type(exc).__name__}: {exc}"[:500]
            _log(f"PHASE ERROR {name}: {type(exc).__name__}: {str(exc)[:200]}")
            self.save()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--profile", default="9cefok")
    parser.add_argument("--out", default=".factory/open-chat-spike-311")
    parser.add_argument("--workspace-id", default="7474645105283837", help="the ?o= workspace id")
    parser.add_argument("--skip-soak", action="store_true")
    parser.add_argument("--soak-minutes", type=float, default=SOAK_MINUTES)
    parser.add_argument("--host-timeout", type=float, default=90.0)
    parser.add_argument("--probe-relaunch", action="store_true",
                        help="end B's runner and ask whether the chat kept its conversation")
    parser.add_argument("--probe-resume-fix", action="store_true",
                        help="with --probe-relaunch: PATCH external_session_id first")
    parser.add_argument("--idle-probe", type=int, default=0, metavar="SECONDS",
                        help="only the inactivity-timeout probe, with this timeout")
    parser.add_argument("--probe-reconnect", action="store_true",
                        help="only the runner-drop and reconnect probe (three runs, soak)")
    parser.add_argument("--probe-same-name", action="store_true",
                        help="host B with its own data dir but host A's name, then stop")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    spike = Spike(args)

    async def guarded() -> int:
        task = asyncio.current_task()
        if task is not None:  # a killed background job still deletes the Sandbox
            for sig in (signal.SIGTERM, signal.SIGHUP):
                asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
        try:
            return await spike.run()
        except asyncio.CancelledError:
            return 143

    try:
        return asyncio.run(guarded())
    except KeyboardInterrupt:  # a second Ctrl-C skips run()'s finally
        asyncio.run(spike.cleanup())
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
