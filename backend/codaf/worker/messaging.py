"""Message the worker (#314): the owner's messages to a run's own Omni session.

The bubble on the Floor posts to ``POST /api/runs/{run_id}/messages`` (``api/run_chat.py``). The
app posts the text to that run's own session as the owner, the way the wrapper posts the task
(``OmniSessions.post_message``: the wrapper's ``message_event``, the session id checked against
its strict pattern, and only ever the id this install recorded for the run's attempt). While the
worker is busy the message waits in its turn; while it is idle it starts one (live, #311).

**Delivered and the latest reply come from the run's Claude transcript in the Sandbox**, because
Omnigent cannot say either here (#311: ``/items`` holds no messages and ``pending_inputs`` never
clears under ``allowManagedHooksOnly``). ``TRANSCRIPT_PY`` runs with the root-owned
``/usr/bin/python3 -I -S`` (nothing from the home is imported) and reads the newest transcripts of
the run's repo: a message taken while idle is a ``user`` record, one taken mid-turn a
``queued_command`` attachment. Each message is matched in the order it was sent, to a prompt
recorded after it was sent, and each prompt answers one message only. The latest reply is the last
assistant text. All of it is agent-writable: the reply is untrusted text, shown as such and never
read as an instruction to the app, and a forged "delivered" only misleads about the worker's own
input.

Every message is a ``codaf.worker_messages`` row (who, run, text, when, state), never with a
token, and each state it reaches is a ``worker_message`` event; each new reply is a
``worker_reply`` event. Both are frames on the run stream.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from codaf.interfaces.worker import WORKER_USER

MESSAGE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
REPLY_MAX_CHARS = 240  # WorkerReplyView.text: the start of the reply
CLAUDE_PROJECTS = f"/home/{WORKER_USER}/.claude/projects"
SANDBOX_PYTHON = "/usr/bin/python3"  # root-owned in the image
TRANSCRIPT_TAG = "pf-messages"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# Run in the Sandbox as the worker's user: stdlib only, every input an argv item.
# argv: tag, the projects root, the run's repo, then (message id, sent epoch, posted text) each.
TRANSCRIPT_PY = r"""
import datetime, json, os, re, stat, sys
TAIL, FILES, SKEW = 4 << 20, 4, 30.0

def norm(text):
    return " ".join(text.split())

def when(value):
    try:
        return datetime.datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None

def records(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return
    with os.fdopen(fd, "rb") as fh:
        start = max(0, os.fstat(fh.fileno()).st_size - TAIL)
        fh.seek(start)
        data = fh.read(TAIL)
    if start:
        cut = data.find(b"\n")
        data = data[cut + 1:] if cut >= 0 else b""
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(rec, dict):
            yield rec

def texts(content):
    if not isinstance(content, list):
        return None
    out = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return "\n".join(out) if out and all(isinstance(t, str) for t in out) else None

def prompt(rec):
    if rec.get("type") == "attachment":
        att = rec.get("attachment")
        if (isinstance(att, dict) and att.get("type") == "queued_command"
                and att.get("commandMode") == "prompt" and isinstance(att.get("prompt"), str)):
            return att["prompt"]
        return None
    if rec.get("type") != "user" or rec.get("isMeta") is True:
        return None
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return content if isinstance(content, str) else texts(content)

def reply(rec):
    msg = rec.get("message")
    if rec.get("type") != "assistant" or not isinstance(msg, dict):
        return None
    text = (texts(msg.get("content")) or "").strip()
    return text or None

projects, repo, wanted = sys.argv[2], sys.argv[3], sys.argv[4:]
project = os.path.join(projects, re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(repo)))
found = []
try:
    names = os.listdir(project)
except OSError:
    names = []
for name in names:
    path = os.path.join(project, name)
    try:
        st = os.lstat(path)
    except OSError:
        continue
    if name.endswith(".jsonl") and stat.S_ISREG(st.st_mode):
        found.append((st.st_mtime, path))
prompts, last = [], None
for _, path in sorted(found)[-FILES:]:
    for rec in records(path):
        text = prompt(rec)
        if text is not None:
            prompts.append((when(rec.get("timestamp")), norm(text)))
        elif reply(rec) is not None:
            last = [reply(rec)[:2000], str(rec.get("timestamp") or "")[:64]]
delivered, cursor = [], 0
for i in range(0, len(wanted) - len(wanted) % 3, 3):
    mid, sent, text = wanted[i], float(wanted[i + 1]), norm(wanted[i + 2])
    for j in range(cursor, len(prompts)):
        at, got = prompts[j]
        if at is not None and at < sent - SKEW:
            continue
        if got == text or (len(text) >= 16 and text in got):
            delivered.append(mid)
            cursor = j + 1
            break
print(json.dumps({"delivered": delivered, "reply": last}))
"""


@dataclass(frozen=True, slots=True)
class WorkerReply:
    """The worker's latest reply: untrusted text, whitespace folded, clipped."""

    text: str
    at: datetime | None


@dataclass(frozen=True, slots=True)
class TranscriptRead:
    delivered: frozenset[str]
    reply: WorkerReply | None


def transcript_argv(
    repo_dir: str, messages: list[tuple[str, float, str]], *, projects_root: str = CLAUDE_PROJECTS
) -> list[str]:
    """The exec that reads the run's transcript: ``messages`` are (id, sent epoch, posted text),
    oldest first."""
    argv = [SANDBOX_PYTHON, "-I", "-S", "-c", TRANSCRIPT_PY, TRANSCRIPT_TAG, projects_root,
            repo_dir]
    for message_id, sent, text in messages:
        argv += [message_id, repr(float(sent)), text]
    return argv


def clip_reply(text: str) -> str | None:
    """Untrusted reply text for the bubble: control characters dropped, whitespace folded to
    single spaces, at most ``REPLY_MAX_CHARS``."""
    folded = " ".join(_CONTROL.sub(" ", text).split())
    if len(folded) > REPLY_MAX_CHARS:
        folded = folded[: REPLY_MAX_CHARS - 1].rstrip() + "…"
    return folded or None


def _reply_time(value: object) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value)[:64]) if value else None
    except ValueError:
        return None
    if at is None or at.tzinfo is None:
        return None
    return min(at, datetime.now(UTC))  # agent-written: never in the future


def read_transcript_output(stdout: str) -> TranscriptRead | None:
    """What ``TRANSCRIPT_PY`` printed, or None when it is not its answer."""
    try:
        data = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("delivered"), list):
        return None
    delivered = frozenset(
        m for m in data["delivered"] if isinstance(m, str) and MESSAGE_ID_RE.fullmatch(m)
    )
    raw = data.get("reply")
    reply = None
    if isinstance(raw, list) and len(raw) == 2 and isinstance(raw[0], str):
        text = clip_reply(raw[0])
        reply = WorkerReply(text, _reply_time(raw[1])) if text else None
    return TranscriptRead(delivered, reply)
