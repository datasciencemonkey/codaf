#!/usr/bin/python3 -I
"""pf-term-bridge (#351): the owner's terminal on one run's Claude pane, with no Omnigent call.

The app runs it over SDK PTY exec, on the owner's OBO token (``sandbox`` scope), after checking
that this file is root-owned and has the bytes PartyFact installed (``LAUNCH_SH`` in
``codaf.terminal.sandbox_bridge``)::

    /usr/bin/python3 -I /opt/partyfact/bin/pf-term-bridge <view|control> <run_id> <session_id>

It runs as ``sandbox-agent``, the agent's own uid, so it guards nothing inside the Sandbox: root
ownership only means the app runs PartyFact's code. Standard library only.

**Pane lookup, on every start.** Each live Omnigent runner terminal is one tmux server at
``/tmp/omnigent-terminal-*/tmux.sock`` (live, R1). A pane is the run's when its server's
``@omnigent-conversation-link`` names ``session_id``, its process works in the run's dir
(``~/.partyfact/<run_id>/``) and it, or a child, carries ``PF_RUN_ID=<run_id>``. Exactly one pane
may match, or the bridge refuses (``no_pane``, ``ambiguous``). Any process in the Sandbox can set
all three, so ``control`` asks more (owner decision 1, 2026-12-23): the Sandbox holds that run
and nothing else, meaning one live tmux server with one pane, and no process of another run (one
working in another run's dir, or carrying another run's ``PF_RUN_ID`` whose dir exists).
Otherwise it refuses with ``shared_sandbox`` (another run's process) or ``other_terminal`` (another
tmux server or pane). The app refuses control in a shared Sandbox before it ever starts the
bridge; this is the same rule read from inside, and a control bridge reads it again every
``recheck_seconds`` (5 s), because a reusable Sandbox can take a new run at any time: it then
ends with that refusal's kind as its reason.

**tmux.** One control-mode client (``tmux -C attach-session -f ignore-size,pause-after=5``) on
pipes, so it has no terminal and never sends a size: tmux leaves the pane at its own size (a
control client with no size is not counted, tmux 3.4 ``resize.c``). The bridge never starts a
server, never detaches other clients and never opens a window. The seed is ``capture-pane -e``
taken through the same client, so pane output before it is dropped and after it is forwarded.
``view`` never sends a key. ``control`` sends the owner's bytes as ``send-keys -H`` to that one
pane: literal bytes, with no key table, so no prefix key, command prompt or new window.

**Protocol.** ASCII lines both ways, so the PTY's line discipline cannot change them (the
terminal is raw anyway, with no echo):

* app -> bridge: ``ping``; ``in <hex>`` (control only; ignored in view); ``bye``.
* bridge -> app: ``out <base64>`` (pane bytes, at most 48 KiB each);
  ``evt {"event": "ready", "mode", "cols", "rows"}``, ``evt {"event": "refused", "kind"}`` and
  ``evt {"event": "ended", "reason"}``.

**Dead man.** The bridge exits when its stdin closes, on ``bye``, on SIGHUP/SIGTERM, when its
tmux client ends (``pane_exited`` when the pane is dead or its server gone, as when Claude exits
and Omnigent's ``pane-died`` hook detaches every client; ``detached`` while the pane lives), and
when no line arrived for ``ping_timeout`` (15 s; the app pings every 5 s). An SDK ``close()``
leaves the command running (live, R1), so this timer is what ends a bridge whose app went away.
Its tmux client reads its stdin from the bridge and gets SIGTERM when the bridge dies, so no
client is left behind.

Both directions are buffered and non-blocking: a stalled app or a slow tmux never stops the
loop, and past ``OUT_BUFFER_MAX`` the pane output is dropped (keeping the line already being
written) and repainted.

Exit codes: 0 ended, 2 bad arguments, 3 refused, 4 dead-man, 5 tmux or stream failure.
"""

import base64
import contextlib
import glob
import json
import os
import re
import select
import signal
import stat
import subprocess
import sys
import termios
import time
import tty

RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
SESSION_ID_RE = re.compile(r"[0-9]{1,32}")
PANE_ID_RE = re.compile(r"%[0-9]{1,9}")
SESSION_REF_RE = re.compile(r"\$[0-9]{1,9}")
LINK_RE = re.compile(r"/omnigent/c/([0-9]{1,32})(?:[?#/]|$)")
HEX_RE = re.compile(rb"(?:[0-9a-f]{2}){1,8192}")
TMUX_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}

EXIT_OK, EXIT_USAGE, EXIT_REFUSED, EXIT_DEAD_MAN, EXIT_FAILED = 0, 2, 3, 4, 5
PAUSE_AFTER_SECONDS = 5
OUT_CHUNK = 48 * 1024  # 64 KiB of base64 per line
OUT_BUFFER_MAX = 1 << 20  # behind by this much: drop it and reseed
CMD_BUFFER_MAX = 1 << 20  # tmux this far behind on our commands: it is stuck
TMUX_LINE_MAX = 8 << 20
LINE_MAX = 64 * 1024
KEYS_PER_COMMAND = 256
SIZE_MARK = "PF-TERM-SIZE"


class Config:
    """Where things are. The defaults are the Sandbox's; tests point them at a temp box."""

    def __init__(self, tmux="/usr/bin/tmux", socket_globs=None,
                 work_root="/home/sandbox-agent/.partyfact", ping_timeout=15.0,
                 recheck_seconds=5.0):
        self.tmux = tmux
        self.socket_globs = tuple(socket_globs or (
            "/tmp/omnigent-terminal-*/tmux.sock",  # noqa: S108 - paths inside the Sandbox
            f"/tmp/tmux-{os.getuid()}/*",  # noqa: S108 - any other tmux server of this uid
        ))
        self.work_root = os.path.normpath(work_root)
        self.ping_timeout = float(ping_timeout)
        self.recheck_seconds = float(recheck_seconds)


class Refused(Exception):
    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


class Out:
    """Non-blocking line writer (stdout, or the tmux client's stdin). It never waits long."""

    def __init__(self, fd=1):
        self.fd = fd
        self.buf = bytearray()
        with contextlib.suppress(OSError):
            os.set_blocking(fd, False)

    def line(self, text):
        self.buf += text + b"\n"

    def event(self, name, **fields):
        self.line(b"evt " + json.dumps({"event": name, **fields}, sort_keys=True).encode())

    def pane(self, data):
        for i in range(0, len(data), OUT_CHUNK):
            self.line(b"out " + base64.b64encode(data[i:i + OUT_CHUNK]))

    def write_some(self):
        try:
            sent = os.write(self.fd, self.buf[:65536])
        except BlockingIOError:
            return
        del self.buf[:sent]

    def drop_backlog(self):
        """Drop every queued line but the first: it may be half written already."""
        end = self.buf.find(b"\n")
        del self.buf[end + 1:]

    def drain(self, seconds):
        deadline = time.monotonic() + seconds
        while self.buf and time.monotonic() < deadline:
            _, writable, _ = select.select([], [self.fd], [], max(0.0, deadline - time.monotonic()))
            if writable:
                try:
                    self.write_some()
                except OSError:
                    return


def tmux(cfg, sock, *args):
    """One tmux command on ``sock``; its stdout, or None when it failed."""
    try:
        res = subprocess.run(  # noqa: S603 - fixed argv, absolute binary
            [cfg.tmux, "-u", "-S", sock, *args], capture_output=True, text=True,
            env=TMUX_ENV, timeout=5, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout if res.returncode == 0 else None


def live_servers(cfg):
    """Every socket in the globs that is this uid's and has a server answering on it."""
    found = []
    for pattern in cfg.socket_globs:
        for sock in sorted(glob.glob(pattern)):
            try:
                st = os.lstat(sock)
            except OSError:
                continue
            if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid() or sock in found:
                continue
            if tmux(cfg, sock, "list-sessions", "-F", "#{session_id}") is not None:
                found.append(sock)
    return found


def panes(cfg, sock):
    out = tmux(cfg, sock, "list-panes", "-a", "-F",
               "#{pane_id} #{session_id} #{pane_pid} #{pane_dead} #{pane_width} #{pane_height}")
    rows = []
    for line in (out or "").splitlines():
        parts = line.split(" ")
        if (len(parts) == 6 and PANE_ID_RE.fullmatch(parts[0])
                and SESSION_REF_RE.fullmatch(parts[1]) and all(p.isdigit() for p in parts[2:])):
            rows.append({"pane": parts[0], "session": parts[1], "pid": int(parts[2]),
                         "dead": parts[3] == "1", "cols": int(parts[4]), "rows": int(parts[5])})
    return rows


def conversation(cfg, sock):
    link = tmux(cfg, sock, "show-options", "-gqv", "@omnigent-conversation-link") or ""
    match = LINK_RE.search(link.strip())
    return match.group(1) if match else None


def proc_cwd(pid):
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""


def proc_run_id(pid):
    try:
        with open(f"/proc/{pid}/environ", "rb") as fh:
            env = fh.read(1 << 20).split(b"\0")
    except OSError:
        return None
    for item in env:
        if item.startswith(b"PF_RUN_ID="):
            return item[len(b"PF_RUN_ID="):].decode("ascii", "replace")
    return None


def children(pid):
    try:
        with open(f"/proc/{pid}/task/{pid}/children") as fh:
            return [int(p) for p in fh.read().split()]
    except (OSError, ValueError):
        return []


def in_dir(path, directory):
    return path == directory or path.startswith(directory + "/")


def is_runs(cfg, pid, run_id):
    run_dir = os.path.join(cfg.work_root, run_id)
    if not in_dir(proc_cwd(pid), run_dir):
        return False
    return any(proc_run_id(p) == run_id for p in (pid, *children(pid)))


def other_runs(cfg, run_id):
    """Runs other than ``run_id`` with a process of this uid: working in their dir, or carrying
    their PF_RUN_ID when that run has a dir (as every run in the Sandbox does)."""
    me, uid, found = os.getpid(), os.getuid(), set()
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == me:
            continue
        try:
            if os.stat(f"/proc/{name}").st_uid != uid:
                continue
        except OSError:
            continue
        cwd = proc_cwd(name)
        if in_dir(cwd, cfg.work_root) and cwd != cfg.work_root:
            found.add(os.path.relpath(cwd, cfg.work_root).split("/", 1)[0])
        other = proc_run_id(name)
        if other and RUN_ID_RE.fullmatch(other) and os.path.isdir(
                os.path.join(cfg.work_root, other)):
            found.add(other)
    found.discard(run_id)
    return sorted(found)


def lookup(cfg, mode, run_id, session_id):
    """The one pane that is ``run_id``'s Claude, or ``Refused``."""
    servers = live_servers(cfg)
    matches = []
    for sock in servers:
        if conversation(cfg, sock) != session_id:
            continue
        for row in panes(cfg, sock):
            if not row["dead"] and is_runs(cfg, row["pid"], run_id):
                matches.append((sock, row))
    if not matches:
        raise Refused("no_pane")
    if len(matches) > 1:
        raise Refused("ambiguous")
    sock, row = matches[0]
    if mode == "control":
        alone(cfg, run_id, sock, servers)
    return sock, row


def alone(cfg, run_id, sock, servers=None):
    """Control's rule: ``Refused`` unless the Sandbox holds only this run's one pane."""
    if other_runs(cfg, run_id):
        raise Refused("shared_sandbox")
    if (live_servers(cfg) if servers is None else servers) != [sock] or len(
            panes(cfg, sock)) != 1:
        raise Refused("other_terminal")


def unescape(text):
    """tmux control-mode output: bytes below 0x20 and backslash come as ``\\ooo``."""
    raw = text.encode("utf-8", "surrogateescape")
    out = bytearray()
    i = 0
    while i < len(raw):
        if raw[i] == 0x5C and i + 4 <= len(raw) and raw[i + 1:i + 4].isdigit():
            out.append(int(raw[i + 1:i + 4], 8) & 0xFF)
            i += 4
        else:
            out.append(raw[i])
            i += 1
    return bytes(out)


SIGNALLED = []


def _signalled(signum, frame):
    SIGNALLED.append(signum)  # the loop ends within one select timeout


def _die_with_parent():
    with contextlib.suppress(Exception):
        import ctypes

        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


class Bridge:
    def __init__(self, cfg, mode, run_id, sock, row, out):
        self.cfg, self.mode, self.run_id = cfg, mode, run_id
        self.sock, self.row, self.out = sock, row, out
        self.cmds = None  # an Out on the tmux client's stdin
        self.pane = row["pane"]
        self.want = []  # the seed's command blocks still to come: "size", "capture"
        self.block = None
        self.seeded = False
        self.size = None
        self.inbuf = b""
        self.tbuf = b""
        self.stop = None
        self.last = time.monotonic()
        self.checked = time.monotonic()
        self.client = None

    def end(self, reason, code=EXIT_OK):
        if self.stop is None:
            self.stop = (reason, code)

    def command(self, text):
        self.cmds.line(text.encode("ascii"))
        if len(self.cmds.buf) > CMD_BUFFER_MAX:
            self.end("tmux_stuck", EXIT_FAILED)

    def pane_lives(self):
        dead = tmux(self.cfg, self.sock, "display-message", "-p", "-t", self.pane,
                    "#{pane_dead}")
        return dead is not None and dead.strip() == "0"

    def client_ended(self):
        """The tmux client went: Claude's pane ended, or something detached a live pane."""
        self.end("detached" if self.pane_lives() else "pane_exited")

    def seed_failed(self):
        """tmux refused a seed command: Claude's pane ended first, or tmux itself failed."""
        if self.pane_lives():
            self.end("tmux_error", EXIT_FAILED)
        else:
            self.end("pane_exited")

    def recheck(self):
        """Control only: the Sandbox still holds just this run (a reusable one can take more)."""
        self.checked = time.monotonic()
        try:
            alone(self.cfg, self.run_id, self.sock)
        except Refused as refusal:
            self.end(refusal.kind, EXIT_REFUSED)

    def seed(self):
        self.seeded = False
        self.want += ["size", "capture"]
        self.command(f"display-message -p -t {self.pane} '{SIZE_MARK} #{{pane_width}} "
                     "#{pane_height} #{cursor_x} #{cursor_y} #{cursor_flag}'")
        self.command(f"capture-pane -p -e -N -t {self.pane}")

    def on_block(self, lines, ok):
        if not lines and ok:
            return  # attach, refresh-client and send-keys answer with an empty block
        if not self.want:
            return
        kind = self.want.pop(0)
        if not ok:
            self.seed_failed()
        elif kind == "size":
            parts = lines[0].split(" ")
            if parts[0] == SIZE_MARK and len(parts) == 6 and all(p.isdigit() for p in parts[1:]):
                self.size = [int(p) for p in parts[1:]]
        elif kind == "capture":
            self.paint(lines)

    def paint(self, lines):
        cols, rows, x, y, cursor = self.size or (self.row["cols"], self.row["rows"], 0, 0, 1)
        data = bytearray(b"\x1b[?25l\x1b[0m\x1b[H\x1b[2J")
        for i, line in enumerate(lines[:rows]):
            data += f"\x1b[{i + 1};1H".encode() + line.encode("utf-8", "surrogateescape")
            data += b"\x1b[0m"
        data += f"\x1b[{y + 1};{x + 1}H".encode() + (b"\x1b[?25h" if cursor else b"")
        self.out.pane(bytes(data))
        self.seeded = True

    def on_tmux_line(self, line):
        if self.block is not None:
            head = line.split(" ")
            if head[0] in ("%end", "%error") and head[1:3] == self.block[0]:
                lines, self.block = self.block[1], None
                self.on_block(lines, head[0] == "%end")
            else:
                self.block[1].append(line)
            return
        if line.startswith("%begin "):
            self.block = (line.split(" ")[1:3], [])
        elif line.startswith("%output "):
            _, pane, value = (line.split(" ", 2) + [""])[:3]
            if pane == self.pane and self.seeded:
                self.out.pane(unescape(value))
        elif line.startswith("%extended-output "):
            head, _, value = line.partition(" : ")
            if head.split(" ")[1:2] == [self.pane] and self.seeded:
                self.out.pane(unescape(value))
        elif line.startswith("%pause ") and line.split(" ")[1:2] == [self.pane]:
            self.command(f"refresh-client -A '{self.pane}:continue'")
            self.seed()
        elif line.startswith("%exit"):
            self.client_ended()

    def on_app_line(self, line):
        if line == b"ping":
            self.last = time.monotonic()
        elif line == b"bye":
            self.end("bye")
        elif line.startswith(b"in "):
            self.last = time.monotonic()
            keys = line[3:]
            if self.mode != "control" or not HEX_RE.fullmatch(keys):
                return  # view never types; a malformed frame is dropped
            pairs = [keys[i:i + 2].decode("ascii") for i in range(0, len(keys), 2)]
            for i in range(0, len(pairs), KEYS_PER_COMMAND):
                self.command(f"send-keys -t {self.pane} -H "
                             + " ".join(pairs[i:i + KEYS_PER_COMMAND]))

    def read_app(self):
        try:
            data = os.read(0, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.end("stdin_closed")
            return
        self.inbuf += data
        while b"\n" in self.inbuf:
            line, self.inbuf = self.inbuf.split(b"\n", 1)
            self.on_app_line(line.rstrip(b"\r"))
        if len(self.inbuf) > LINE_MAX:
            self.end("protocol", EXIT_FAILED)

    def read_tmux(self):
        try:
            data = os.read(self.client.stdout.fileno(), 1 << 16)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.client_ended()
            return
        self.tbuf += data
        while b"\n" in self.tbuf:
            line, self.tbuf = self.tbuf.split(b"\n", 1)
            self.on_tmux_line(line.decode("utf-8", "surrogateescape"))
        if len(self.tbuf) > TMUX_LINE_MAX:
            self.end("tmux_error", EXIT_FAILED)

    def run(self):
        self.client = subprocess.Popen(  # noqa: S603 - fixed argv, absolute binary
            [self.cfg.tmux, "-u", "-S", self.sock, "-C", "attach-session", "-t",
             self.row["session"], "-f", f"ignore-size,pause-after={PAUSE_AFTER_SECONDS}"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=TMUX_ENV, close_fds=True, preexec_fn=_die_with_parent,
        )
        self.cmds = Out(self.client.stdin.fileno())
        os.set_blocking(self.client.stdout.fileno(), False)
        self.out.event("ready", mode=self.mode, cols=self.row["cols"], rows=self.row["rows"])
        self.seed()
        try:
            while self.stop is None:
                if SIGNALLED:
                    self.end("signal")
                    break
                now = time.monotonic()
                if now - self.last > self.cfg.ping_timeout:
                    self.end("no_ping", EXIT_DEAD_MAN)
                    break
                if self.mode == "control" and now - self.checked > self.cfg.recheck_seconds:
                    self.recheck()
                    continue
                wlist = [w.fd for w in (self.out, self.cmds) if w.buf]
                try:
                    readable, writable, _ = select.select(
                        [0, self.client.stdout.fileno()], wlist, [], 0.25)
                except InterruptedError:
                    continue
                if 0 in readable:
                    self.read_app()
                if self.client.stdout.fileno() in readable:
                    self.read_tmux()
                for writer, failed in ((self.out, "stdout_closed"), (self.cmds, None)):
                    if writer.fd not in writable:
                        continue
                    try:
                        writer.write_some()
                    except OSError:
                        if failed:
                            self.end(failed, EXIT_FAILED)
                        else:
                            self.client_ended()
                if len(self.out.buf) > OUT_BUFFER_MAX:  # the app fell behind: repaint instead
                    self.out.drop_backlog()
                    self.seed()
        finally:
            self.close_client()
        reason, code = self.stop
        self.out.event("ended", reason=reason)
        self.out.drain(2.0)
        return code

    def close_client(self):
        with contextlib.suppress(OSError):
            self.cmds.drain(0.5)  # the owner's last keys, when tmux takes them
            self.client.stdin.close()  # a control client exits at stdin's end
        try:
            self.client.wait(2)
        except subprocess.TimeoutExpired:
            self.client.kill()
            self.client.wait()


def main(argv, cfg=None):
    cfg = cfg or Config()
    out = Out()
    if (len(argv) != 3 or argv[0] not in ("view", "control")
            or not RUN_ID_RE.fullmatch(argv[1]) or not SESSION_ID_RE.fullmatch(argv[2])):
        out.event("refused", kind="usage")
        out.drain(2.0)
        return EXIT_USAGE
    mode, run_id, session_id = argv
    saved = None
    if os.isatty(0):
        saved = termios.tcgetattr(0)
        tty.setraw(0)  # no echo, no line editing, no output translation

    signal.signal(signal.SIGHUP, _signalled)
    signal.signal(signal.SIGTERM, _signalled)
    try:
        try:
            sock, row = lookup(cfg, mode, run_id, session_id)
        except Refused as refusal:
            out.event("refused", kind=refusal.kind)
            out.drain(2.0)
            return EXIT_REFUSED
        return Bridge(cfg, mode, run_id, sock, row, out).run()
    finally:
        if saved is not None:
            with contextlib.suppress(termios.error):
                termios.tcsetattr(0, termios.TCSADRAIN, saved)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
