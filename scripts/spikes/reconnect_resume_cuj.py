#!/usr/bin/env python3
"""Live check for #332: an open chat's worker stays online while idle, and a reconnect keeps
the conversation.

On one workspace (``--profile 9cefok``), with ONE ``pf-spike-332-*`` Sandbox (persistence off,
deleted in ``finally``), through the #315 CUJ's production chain (``shared_sandbox_cuj.Cuj``):
``ug_upgrade`` and ``harden`` once, then two real ``SandboxTarget`` runs of the public
``partyfact-live-test`` repo in omni mode in that one Sandbox (A takes it, B joins), each through
the real launcher and this tree's wrapper, with its own host and the session the app opens
(``OmniSessions``, the owner's profile token standing in for the secure-code sign-in, as in
#311 and #315). Each first task asks its worker to remember its own code word.

Gates:
- R0: each run's host has its own ``OMNIGENT_CONFIG_HOME`` (``<work>/omni-config``, the runner's
  ``idle_timeout_s: 0``), and after the first reply its session's launch args end with
  ``--resume <its own claude session id>`` (the newest transcript in its own project dir); A's and
  B's differ.
- R2: a forced runner restart (every process carrying the run's host id except the host): the
  chat stays open with the runner offline (nothing relaunches it: an Omni Stop looks the same)
  and the bubble still takes a message. B is messaged at once, A only after the wrapper's grace:
  each lost claude (alive in its old tmux pane) is stopped, B's when its new runner came, A's at
  the grace, and each new claude runs ``--resume <its own id>``.
- R3: each worker recalls its own code word, never the other's, in the same transcript, with
  only that message typed in.
- R1: both runners stay online through ``--soak-minutes`` idle (sampled every 5 min; the last
  sample more than 65 min idle); then each still recalls its own word.
Then both chats close (the last one resets the Sandbox) and the Sandbox is deleted.

Never prints a token. Reports land in ``--out`` (git-ignored ``.factory/``)::

    uv run --no-sync python scripts/spikes/reconnect_resume_cuj.py --profile 9cefok \\
        --out .factory/reconnect-resume-332
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shared_sandbox_cuj import REPO, Cuj, _log  # noqa: E402

SANDBOX_PREFIX = "pf-spike-332-"
WORDS = {"A": "ORCHID-A7", "B": "LOTUS-B9"}
FILES = {"A": "a", "B": "b"}
RECALL = ("What is the code word I asked you to remember at the start of this chat? Reply with "
          "only the code word, or the single word unknown if you do not know it.")
SAMPLE_SECONDS = 300
IDLE_GATE_MINUTES = 65.0
PY = "/usr/bin/python3"

# Each live process of the uid: pid, exe, cwd, whether it is an `omnigent host`, and only these
# env keys (no token is in them)
PROCS_PY = r"""
import json, os
keys = (b"PF_RUN_ID", b"OMNIGENT_HOST_ID", b"OMNIGENT_CONFIG_HOME", b"OMNIGENT_DATA_DIR")
out = []
for e in os.listdir("/proc"):
    if not e.isdigit():
        continue
    try:
        if os.stat(f"/proc/{e}").st_uid != os.getuid():
            continue
        env = open(f"/proc/{e}/environ", "rb").read().split(b"\0")
        argv = open(f"/proc/{e}/cmdline", "rb").read().split(b"\0")
        cwd, exe = os.readlink(f"/proc/{e}/cwd"), os.readlink(f"/proc/{e}/exe")
    except OSError:
        continue
    row = {"pid": int(e), "exe": exe, "cwd": cwd, "host": b"host" in argv and b"--server" in argv}
    for kv in env:
        k, _, v = kv.partition(b"=")
        if k in keys:
            row[k.decode()] = v.decode(errors="replace")
    out.append(row)
print(json.dumps(out))
"""
# The run's omni-config: the modes, the top-level keys and the runner block (nothing else)
CONFIG_PY = r"""
import json, os, sys
d = sys.argv[1]
p = os.path.join(d, "config.yaml")
lines = open(p).read().splitlines()
runner, on = [], False
for line in lines:
    if line and line[0] not in " #":
        on = line.startswith("runner:")
    if on:
        runner.append(line)
print(json.dumps({"dir_mode": oct(os.stat(d).st_mode & 0o777),
                  "mode": oct(os.stat(p).st_mode & 0o777),
                  "top_keys": [l.split(":")[0] for l in lines if l and l[0] not in " #-"],
                  "runner": runner}))
"""
# The wrapper's own reading of the run's conversation (claude_session_uuid), its transcripts and
# the latest reply
CONVERSATION_PY = r"""
import json, sys
from pathlib import Path
work = Path(sys.argv[1]); sys.path.insert(0, str(work))
import codaf_wrapper as w
repo = work / "repo"
proj = Path(w._real_home()) / ".claude" / "projects" / w.claude_project_dir(repo)
files = sorted(proj.glob("*.jsonl"), key=lambda p: p.stat().st_mtime) if proj.is_dir() else []
prompts = replies = 0  # typed into claude (the #314 watcher's kinds); its text replies
for line in (files[-1].read_text(errors="replace").splitlines() if files else []):
    try:
        rec = json.loads(line)
    except ValueError:
        continue
    att = rec.get("attachment") if isinstance(rec.get("attachment"), dict) else {}
    msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
    prompts += (rec.get("type") == "user" and not rec.get("isMeta")
                and isinstance(msg.get("content"), str)) or att.get("type") == "queued_command"
    replies += rec.get("type") == "assistant" and w._message_text(rec) is not None
print(json.dumps({"uuid": w.claude_session_uuid(repo, w._real_home()),
                  "transcripts": [p.name for p in files], "prompts": prompts, "replies": replies,
                  "latest_reply": w.extract_summary(files[-1]) if files else None}))
"""
# The forced restart, of both runs at once: every process carrying one of these host ids except
# the host itself, TERM then KILL. Prints what ended, per host id.
END_RUNNER_PY = r"""
import json, os, signal, sys, time
ids = {b"OMNIGENT_HOST_ID=" + h.encode(): h for h in sys.argv[1:]}
def mine():
    out = {}
    for e in os.listdir("/proc"):
        if not e.isdigit() or int(e) == os.getpid():
            continue
        try:
            env = set(open(f"/proc/{e}/environ", "rb").read().split(b"\0"))
            argv = open(f"/proc/{e}/cmdline", "rb").read().split(b"\0")
            stat = open(f"/proc/{e}/stat").read()
        except OSError:
            continue
        hit = [h for k, h in ids.items() if k in env]
        host = b"host" in argv and b"--server" in argv
        if hit and not host and stat[stat.rindex(")") + 2] != "Z":
            out[int(e)] = (hit[0], stat[stat.index("(") + 1:stat.rindex(")")])
    return out
before = mine()
for sig, pause in ((signal.SIGTERM, 1.0), (signal.SIGKILL, 0.5)):
    for pid in mine():
        try:
            os.kill(pid, sig)
        except OSError:
            pass
    time.sleep(pause)
ended = {h: sorted(n for hh, n in before.values() if hh == h) for h in ids.values()}
print(json.dumps({"ended": ended, "left": sorted(n for _, n in mine().values())}))
"""
# The session's live claude: its pid and the argument after --resume (a uuid, never a secret)
CLAUDE_ARGV_PY = r"""
import json, os, sys
repo, out = os.path.realpath(sys.argv[1]), []
for e in os.listdir("/proc"):
    try:
        if not e.isdigit() or os.readlink(f"/proc/{e}/exe") != "/usr/local/libexec/claude":
            continue
        if os.readlink(f"/proc/{e}/cwd") != repo:
            continue
        argv = [a.decode() for a in open(f"/proc/{e}/cmdline", "rb").read().split(b"\0")]
    except OSError:
        continue
    resume = argv[argv.index("--resume") + 1] if "--resume" in argv[:-1] else None
    out.append({"pid": int(e), "resume": resume})
print(json.dumps(out))
"""


class Reconnect(Cuj):
    def __init__(self, args: argparse.Namespace) -> None:
        super().__init__(args)
        tag = secrets.token_hex(4)
        self.name = f"{SANDBOX_PREFIX}{tag}"
        self.runs = {"A": f"spike332a{tag}", "B": f"spike332b{tag}"}
        self.last_activity = time.monotonic()

    async def procs(self) -> list[dict[str, Any]]:  # this module's PROCS_PY, not #315's
        out = await self.py(PROCS_PY)
        return out if isinstance(out, list) else []

    async def py(self, code: str, *args: str, timeout: float = 40) -> Any:
        res = await self.client.exec(self.sid, [PY, "-I", "-c", code, *args],
                                     timeout_seconds=timeout)
        try:
            return json.loads(res.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"exit": res.exit_code, "stderr": res.stderr[-300:]}

    def ids(self, label: str) -> tuple[str, str]:
        run = self.report["runs"][label]
        return run["host_id"], run["session_id"]

    async def snapshot(self, label: str) -> dict[str, Any]:
        host_id, session_id = self.ids(label)
        code, body = await self.omni("GET", f"/v1/sessions/{session_id}", host_id)
        return body if code == 200 and isinstance(body, dict) else {"http": code}

    def bubble(self, label: str, snap: dict[str, Any]) -> str | None:
        """What the app's MessageWatcher would say about messaging this worker now."""
        from codaf.worker import messaging

        host_id, session_id = self.ids(label)
        target = messaging.MessageTarget(
            run_id=self.runs[label], run_state="running", team_id="t", launched_by=self.me,
            factory_id="f", chat_state="open", attempt_state="launched", attempt_ended=False,
            sandbox_id=self.sid, attempt_id="a", host_id=host_id, session_id=session_id)
        return messaging.status_reason(snap, target)

    async def conversation(self, label: str) -> dict[str, Any]:
        return await self.py(CONVERSATION_PY, self.work(label))

    async def ask(self, label: str, text: str, *, wait: float = 300) -> dict[str, Any]:
        """Post ``text`` as the owner; wait for the reply in the run's transcript."""
        from codaf.execution.codaf_wrapper import message_event

        host_id, session_id = self.ids(label)
        before = await self.conversation(label)
        code, _ = await self.omni("POST", f"/v1/sessions/{session_id}/events", host_id,
                                  message_event(text))
        t, now = time.monotonic(), before
        while time.monotonic() - t < wait:
            await asyncio.sleep(5)
            now = await self.conversation(label)
            snap = await self.snapshot(label)
            # a new text reply (the same words as the last one still count), and idle again
            if (now.get("replies") or 0) > (before.get("replies") or 0) and snap.get(
                    "status") == "idle":
                break
        self.last_activity = time.monotonic()
        return {"post": code, "reply": now.get("latest_reply"), "s": round(time.monotonic() - t),
                "uuid_before": before.get("uuid"), "uuid_after": now.get("uuid"),
                "prompts_before": before.get("prompts"), "prompts_after": now.get("prompts"),
                "new_reply": (now.get("replies") or 0) > (before.get("replies") or 0),
                "transcripts": now.get("transcripts")}

    # -- gates --

    async def first_tasks(self, box: Any, base: str) -> None:
        for label, join in (("A", False), ("B", True)):
            x = FILES[label]
            await self.start(label, box, join=join, base=base, task=(
                f"Remember this code word for later in this chat: {WORDS[label]}. Then create "
                f"the file {x}.txt containing exactly {x.upper()}1 in the repository root, "
                f"commit it with the message '{x.upper()}1', and reply with the word done."))
            run = self.report["runs"][label]
            if run["status"] != "ok" or not run["chat_open"]:
                raise RuntimeError(f"run {label}'s first task: {run['status']}, no open chat")
        self.last_activity = time.monotonic()

    async def r0_setup(self) -> None:
        procs = await self.procs()
        out: dict[str, Any] = {}
        for label in ("A", "B"):
            host_id, _ = self.ids(label)
            hosts = [p for p in procs if p.get("host") and p.get("OMNIGENT_HOST_ID") == host_id]
            want = f"{self.work(label)}/omni-config"
            stored: list[str] = []
            for _ in range(12):  # the wrapper stores it right after result.json
                stored = (await self.snapshot(label)).get("terminal_launch_args") or []
                if "--resume" in stored:
                    break
                await asyncio.sleep(5)
            conv = await self.conversation(label)
            out[label] = {
                "host_config_home": [p.get("OMNIGENT_CONFIG_HOME") for p in hosts],
                "config": await self.py(CONFIG_PY, want),
                "stored_tail": stored[-2:], "own_uuid": conv.get("uuid"),
                "transcripts": conv.get("transcripts"),
            }
            out[label]["ok"] = (
                out[label]["host_config_home"] == [want]
                and out[label]["config"].get("runner") == ["runner:", "  idle_timeout_s: 0"]
                and out[label]["config"].get("mode") == "0o600"
                and stored[-2:] == ["--resume", conv.get("uuid")] and bool(conv.get("uuid")))
        self.report["r0"] = out
        self.gate("R0: each host its own omni-config (watchdog off); each session stores "
                  "--resume <its own conversation>",
                  out["A"]["ok"] and out["B"]["ok"]
                  and out["A"]["own_uuid"] != out["B"]["own_uuid"], out)

    async def claude_settled(self, label: str, wait: float = 30) -> list[dict[str, Any]]:
        """The run's claude processes once at most one is left (or ``wait`` runs out)."""
        t = time.monotonic()
        while True:
            claude = await self.py(CLAUDE_ARGV_PY, f"{self.work(label)}/repo")
            if not isinstance(claude, list) or len(claude) <= 1 or time.monotonic() - t > wait:
                return claude if isinstance(claude, list) else []
            await asyncio.sleep(3)

    async def r2_forced_restart(self) -> None:
        """Both runners ended at once. Nothing relaunches them (an Omni Stop looks the same) and
        the bubble still takes a message. B is messaged at once: its new runner's claude starts
        with --resume and the old one (alive in its old tmux pane) is stopped. A is left offline
        past the wrapper's grace: its old claude is stopped then; then A is messaged too."""
        from codaf.execution.codaf_wrapper import OMNI_LOST_CLAUDE_GRACE_SECONDS as grace

        out: dict[str, Any] = {}
        for label in ("A", "B"):
            out[label] = {
                "claude_before": await self.py(CLAUDE_ARGV_PY, f"{self.work(label)}/repo"),
                "samples": []}
        ended = await self.py(END_RUNNER_PY, self.ids("A")[0], self.ids("B")[0])
        for label in ("A", "B"):
            out[label]["ended"] = (ended.get("ended") or {}).get(self.ids(label)[0])
        out["left"] = ended.get("left")
        t = time.monotonic()

        async def sample(label: str) -> None:
            snap = await self.snapshot(label)
            out[label]["samples"].append({
                "s": round(time.monotonic() - t), "runner_online": snap.get("runner_online"),
                "host_online": snap.get("host_online"), "status": snap.get("status"),
                "bubble": self.bubble(label, snap)})

        while time.monotonic() - t < 10:
            await sample("A")
            await sample("B")
            await asyncio.sleep(3)
        out["B"]["recall"] = await self.ask("B", RECALL)  # within the grace
        out["B"]["claude_after"] = await self.claude_settled("B")
        while time.monotonic() - t < grace + 15:
            await sample("A")
            await asyncio.sleep(5)
        out["A"]["claude_offline"] = await self.py(CLAUDE_ARGV_PY, f"{self.work('A')}/repo")
        out["A"]["recall"] = await self.ask("A", RECALL)  # past the grace
        out["A"]["claude_after"] = await self.claude_settled("A")
        self.report["r2"] = out
        for label in ("A", "B"):
            uuid = self.report["r0"][label]["own_uuid"]
            samples = out[label]["samples"]
            out[label]["ok_offline"] = (
                bool(out[label]["ended"]) and out[label]["claude_before"] != [] and samples != []
                and all(x["runner_online"] is False and x["host_online"] is True
                        and x["bubble"] is None for x in samples)
                and (label == "B" or out["A"]["claude_offline"] == []))
            out[label]["ok_relaunched"] = [c.get("resume") for c in out[label]["claude_after"]] == [
                uuid] and out[label]["claude_after"][0]["pid"] not in {
                c["pid"] for c in out[label]["claude_before"]}
        self.gate("R2: a forced runner restart leaves the chat open (nothing relaunches it, the "
                  "bubble takes a message); the lost claude is stopped (A past the grace, B when "
                  "its new runner came) and the new one runs --resume <its own id>",
                  all(out[x]["ok_offline"] and out[x]["ok_relaunched"] for x in ("A", "B")), out)
        r3: dict[str, Any] = {}
        for label, other in (("A", "B"), ("B", "A")):
            res = out[label]["recall"]
            reply = res.get("reply") or ""
            res["ok"] = (WORDS[label] in reply and WORDS[other] not in reply
                         and res["uuid_before"] == res["uuid_after"]
                         == self.report["r0"][label]["own_uuid"]
                         and res["prompts_after"] == res["prompts_before"] + 1
                         and res["new_reply"])
            r3[label] = res
        self.report["r3"] = r3
        self.gate("R3: after the restart the owner's message brings each worker back, and each "
                  "recalls its own code word in the same conversation (only that message typed)",
                  r3["A"]["ok"] and r3["B"]["ok"], r3)

    async def recall_gate(self, name: str, key: str) -> None:
        out: dict[str, Any] = {}
        for label, other in (("A", "B"), ("B", "A")):
            res = await self.ask(label, RECALL)
            reply = res.get("reply") or ""
            uuid = self.report["r0"][label]["own_uuid"]
            res["runner_online"] = (await self.snapshot(label)).get("runner_online")
            res["ok"] = (WORDS[label] in reply and WORDS[other] not in reply
                         and res["uuid_before"] == res["uuid_after"] == uuid
                         # this message alone was typed in: nothing older came again
                         and res["prompts_after"] == res["prompts_before"] + 1
                         and res["new_reply"] and res["runner_online"] is True)
            out[label] = res
        self.report[key] = out
        self.gate(name, out["A"]["ok"] and out["B"]["ok"], out)

    async def r1_soak(self) -> None:
        minutes = float(self.args.soak_minutes)
        samples: list[dict[str, Any]] = []
        t = time.monotonic()
        while True:
            await asyncio.sleep(SAMPLE_SECONDS if minutes > 0 else 0)
            idle = (time.monotonic() - self.last_activity) / 60
            row: dict[str, Any] = {"idle_min": round(idle, 1)}
            for label in ("A", "B"):
                snap = await self.snapshot(label)
                row[label] = {"runner_online": snap.get("runner_online"),
                              "host_online": snap.get("host_online"), "status": snap.get("status")}
            row["sandbox_exec"] = (await self.conversation("A")).get("uuid") is not None
            samples.append(row)
            _log(f"soak {row}")
            self.report["r1_samples"] = samples
            self.save()
            if time.monotonic() - t >= minutes * 60:
                break
        idle = samples[-1]["idle_min"]
        ok = all(r[label]["runner_online"] is True for r in samples for label in ("A", "B"))
        self.gate(f"R1: both runners online in all {len(samples)} samples, the last at {idle} "
                  "min idle", ok and idle > IDLE_GATE_MINUTES, {"samples": samples})

    async def run(self) -> int:
        try:
            base = subprocess.run(  # noqa: S603
                [shutil.which("git") or "/usr/bin/git", "ls-remote",
                 f"https://github.com/{REPO}", "HEAD"],
                capture_output=True, text=True, check=True, timeout=30,
            ).stdout.split()[0]
            box = await self.create_and_harden()
            await self.first_tasks(box, base)
            await self.r0_setup()
            await self.r2_forced_restart()  # and R3
            if self.args.soak_minutes > 0:  # 0: R0, R2 and R3 only
                await self.r1_soak()
                await self.recall_gate("R1b: after the idle soak each worker still recalls its "
                                       "own code word", "r1b")
            self.report["close"] = {label: await self.close(label) for label in ("A", "B")}
        except Exception as exc:
            self.report["error"] = f"{type(exc).__name__}: {str(exc)[:600]}"
            _log(f"ERROR {self.report['error']}")
        finally:
            await self.cleanup()
        failed = [g.name for g in self.gates if g.verdict != "PASS"]
        _log(f"done: {len(self.gates)} gates, {len(failed)} failed")
        return 1 if failed or "error" in self.report else 0

    async def cleanup(self) -> None:
        await super().cleanup()
        with contextlib.suppress(Exception):
            self.report["cleanup"]["pf_spike_332_left"] = [
                s.sandbox_id for s in await self.client.list_sandboxes(name_prefix=SANDBOX_PREFIX)
            ]
            self.save()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--profile", default="9cefok")
    parser.add_argument("--out", default=".factory/reconnect-resume-332")
    parser.add_argument("--workspace-id", default="7474645105283837", help="the ?o= workspace id")
    parser.add_argument("--soak-minutes", type=float, default=70.0)
    parser.add_argument("--codex", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    cuj = Reconnect(args)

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
