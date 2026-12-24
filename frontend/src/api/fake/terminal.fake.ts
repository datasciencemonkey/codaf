import type { Socket } from "../http";
import { CLOSE, type ControlReason } from "../runTerminal";
import type { RunView } from "../types";
import type { FakeRun, World } from "./scenarios.fake";
import { runView } from "./views.fake";

/**
 * Open terminal's relay in memory (#349), speaking #348's `WS /ws/runs/{run_id}/terminal`: on
 * open the run's pane is attached (`terminal_open`, then a seed of the worker's screen), or the
 * relay says why not (`terminal_closed`, then the close with its code). `advance` pings every
 * 25 s, ticks the worker's spinner and follows the run: a run closed or its Sandbox gone closes
 * 4410. The route is mounted only while the world's `runTerminal` flag is on.
 *
 * Take control (#350) as #362's `codaf.terminal.control` does it: `terminal_control` right after
 * `terminal_open` and on every change; `POST /api/runs/{id}/terminal/control` mints a 30 s ticket
 * for one open socket, redeemed once by its `take_control` frame; one writer per run (a second is
 * refused, never demoted); typed input echoes into the pane, is held while the worker is
 * mid-turn (`busyUntil`, read from the first step after the grant, as Omnigent's turn is) and
 * sent when the turn ends (64 KiB at most), a Ctrl-C waits 10 s for a confirm and drops what
 * follows it in its frame, a `!` line is flagged, a frame past 64 KiB closes the socket (1009),
 * and five minutes without input hand control back.
 */

/** How a run's relay behaves; unset: it attaches the run's Omni pane. */
export interface FakeTerminal {
  /** The relay refuses the socket with this close code once it opens. */
  refuse?: number;
  /** Its pane is reached directly inside the Sandbox (PR4's path), as `RunView.terminal.path` says. */
  direct?: boolean;
  /** The worker is mid-turn until this time (ms since the scenario started); unset: idle. */
  busyUntil?: number;
  /** The socket holding the run's one writer lease (#350); set by the relay. */
  writer?: string;
}

/** #362's words (`codaf.terminal.control`). */
const ELSEWHERE = "Another tab has control of this worker's terminal. Hand back there first, or it drops to view after 5 minutes without typing.";
const DIRECT_SHARED = "Other runs are active in this Sandbox, so without Omni the terminal is view-only here. Sign in with secure code to take control.";
const CONTROLLED = "A tab has control of this worker's terminal. Hand back there first, or it drops to view after 5 minutes without typing.";
const NOTICE = "Other runs' workers in this Sandbox could see this screen. Don't type secrets.";
const BANG = "Commands you type here aren't checked by guardrails.";
const CONFIRM = "Ctrl-C interrupts the worker, and a second one exits Claude. Send it?";
const CONFIRM_TIMED_OUT = "Ctrl-C wasn't confirmed in time, so it wasn't sent.";
const BAD_TICKET = "That Take control ticket was used, expired or is for another tab. Try again.";
const IDLE = "Nothing was typed for a while, so control went back to view. Take control to type again.";
const HELD = "The worker is mid-turn: what you type is held and sent when the turn ends. Esc interrupts now.";
const HELD_SENT = "Sent what you typed while the worker was mid-turn.";
const HELD_FULL = "Held input is full (64 KiB). Wait for the turn to end, or discard it.";
const HELD_MAX = 64 * 1024;
const FRAME_MAX = 64 * 1024;
const NO_SOCKET = "That terminal isn't open any more. Open it again.";
const IDLE_SECONDS = 300;
const CONFIRM_MS = 10_000;
const TICKET_MS = 30_000;

/** The relay's own words for each refusal (`run_relay.CLOSES`). */
const SAID: Record<number, [string, string]> = {
  [CLOSE.expired]: ["expired", "Your browser sign-in expired. Reconnect to keep watching."],
  [CLOSE.signedOut]: ["signed_out", "Sign in with secure code to watch the worker's terminal."],
  [CLOSE.notFound]: ["not_found", "Run not found."],
  [CLOSE.noTerminal]: ["no_terminal", "This run's worker isn't an Omni session, so it has no terminal."],
  [CLOSE.gone]: ["gone", "The run is closed and its Sandbox is gone. See its results."],
  [CLOSE.exited]: ["exited", "Claude exited in the worker's pane. Message the worker to start it."],
  [CLOSE.starting]: ["starting", "The worker is starting. The terminal opens once it's ready."],
  [CLOSE.busy]: ["busy", "This run already has 3 terminals open. Close one first."],
  [CLOSE.unreachable]: ["unreachable", "Omni can't be reached right now. Try again in a moment."],
};

/** A stand-in for the browser's WebSocket, with the relay's side to drive it. */
export class FakeTerminalSocket implements Socket {
  readyState = 0;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  /** Every text frame the viewer sent, oldest first. */
  readonly sent: string[] = [];
  /** The code the viewer closed with, if it did. */
  closedWith: number | null = null;
  /** The owner's input, one entry per binary frame, decoded. */
  readonly input: string[] = [];
  /** Attached to the pane (a `hello` went out). */
  attached = false;
  /** Its `terminal_control.socket_id`, once attached. */
  controlId = "";
  /** What the relay does with a frame the viewer sent. */
  received: ((data: string | Uint8Array) => void) | null = null;
  /** What the relay does when the viewer closes it (a writer hands back). */
  left: (() => void) | null = null;

  constructor(
    readonly path: string,
    private readonly opened: (socket: FakeTerminalSocket) => void = () => {}
  ) {
    queueMicrotask(() => {
      if (this.readyState !== 0) return;
      this.readyState = 1;
      this.onopen?.(new Event("open"));
      this.opened(this);
    });
  }

  send(data: string | Uint8Array) {
    if (this.readyState !== 1) throw new Error("The socket is not open");
    if (typeof data === "string") this.sent.push(data);
    else this.input.push(new TextDecoder().decode(data));
    this.received?.(data);
  }

  close(code = 1000, reason = "") {
    if (this.readyState >= 2) return;
    this.readyState = 3;
    this.closedWith = code;
    this.left?.();
    queueMicrotask(() => this.onclose?.(new CloseEvent("close", { code, reason, wasClean: true })));
  }

  /** The relay sends one control frame. */
  emit(frame: Record<string, unknown>) {
    this.deliver(JSON.stringify(frame));
  }

  /** The relay sends pane bytes. */
  bytes(text: string) {
    this.deliver(new TextEncoder().encode(text).buffer);
  }

  /** The relay closes the socket. */
  end(code: number, reason = "") {
    if (this.readyState >= 2) return;
    this.readyState = 3;
    this.left?.();
    this.onclose?.(new CloseEvent("close", { code, reason, wasClean: code !== 1006 }));
  }

  private deliver(data: string | ArrayBuffer) {
    if (this.readyState === 1) this.onmessage?.(new MessageEvent("message", { data }));
  }
}

const runOfPath = (path: string) => path.match(/^\/ws\/runs\/([^/]+)\/terminal$/)?.[1];

type Pane = "waiting" | "ready" | "gone";
type PaneView = Pick<RunView, "sandbox" | "omni_session">;

function paneOf(view: PaneView): Pane {
  const box = view.sandbox;
  if (box?.state === "deleted" || (box?.state === "ended" && !box.reusable)) return "gone";
  if (!view.omni_session || view.omni_session.state === "ended") return "gone";
  return view.omni_session.state === "starting" || !box || box.state === "starting" ? "waiting" : "ready";
}

/**
 * `RunView.terminal` as #348's `terminal_view` composes it: null only while the app's flag is
 * off; can't open, with the relay's own refusal, for a headless run, a starting worker and a
 * run whose pane is gone; the path is Omni's with the secure-code sign-in, else the direct one.
 */
export function fakeTerminalView(world: World, run: FakeRun, view: PaneView): RunView["terminal"] {
  if (!world.runTerminal) return null;
  const shared_sandbox = Boolean(run.box);
  const pane = paneOf(view);
  const sandbox_id = sandboxIdOf(run, view);
  const refused = !view.omni_session ? CLOSE.noTerminal : pane === "gone" ? CLOSE.gone : pane === "waiting" ? CLOSE.starting : null;
  const common = { shared_sandbox, sandbox_id };
  if (refused !== null) {
    const why = SAID[refused][1];
    return { ...common, can_open: false, blocked_reason: why, path: null, can_take_control: false, control_blocked_reason: why };
  }
  const direct = isDirect(world, run);
  const blocked = run.terminal?.writer ? CONTROLLED : direct && shared_sandbox ? DIRECT_SHARED : null;
  return { ...common, can_open: true, blocked_reason: null, path: direct ? "direct" : "omni", can_take_control: blocked === null, control_blocked_reason: blocked };
}

const isDirect = (world: World, run: FakeRun) => Boolean(run.terminal?.direct) || world.secureCode.state !== "signed_in";

/**
 * The run's live Sandbox id (#359): the owner's reusable box's, else its own (the platform's id,
 * not the `pf-run-*` display name); null once the Sandbox is gone.
 */
function sandboxIdOf(run: FakeRun, view: PaneView): string | null {
  const box = view.sandbox;
  if (!box || box.state === "deleted" || box.state === "ended") return null;
  return run.box ?? `pf-run-${run.issue_number}-0a1b2c3d4e`;
}

const CSI = "\x1b[";
const dim = (s: string) => `${CSI}2m${s}${CSI}22m`;
const tone = (n: number, s: string) => `${CSI}${n}m${s}${CSI}39m`;

/** A Claude Code screen for the run, as the pane's seed: plain bytes, CR LF line ends. */
function seed(run: FakeRun, cols: number): string {
  const rule = "─".repeat(Math.max(10, Math.min(cols, 72) - 2));
  const lines = [
    tone(33, `╭${rule}╮`),
    `${tone(33, "│")} ${tone(91, "✻")} Welcome to Claude Code`,
    `${tone(33, "│")}   ${dim(`cwd: /home/sandbox-agent/work/${run.factory_id}`)}`,
    tone(33, `╰${rule}╯`),
    "",
    `${dim(">")} ${run.title ?? "check the repo"}`,
    "",
    `${tone(32, "●")} I'll start with how the connector builds its HTTP requests.`,
    "",
    `${tone(32, "●")} ${"Read"}(src/client.py)`,
    `  ${dim("└  Read 182 lines")}`,
    "",
    `${tone(32, "●")} Every request goes through one session, so the header belongs there.`,
    "",
    `${tone(32, "●")} Update(src/client.py)`,
    `  ${dim("└  Updated src/client.py with 3 additions")}`,
    `       ${tone(32, '41 +    self._session.headers["User-Agent"] = PARTNER_USER_AGENT')}`,
    "",
  ];
  return `${CSI}H${CSI}2J` + lines.join("\r\n") + "\r\n";
}

/** The worker's spinner line, rewritten in place every tick. */
const spinner = (seconds: number) => `\r${CSI}2K${tone(91, "✻")} Running the tests… ${dim(`(${seconds}s · esc to interrupt)`)}`;

/** The composer Claude Code waits at once its turn is over: where the owner's typing shows. */
const prompt = (cols: number) => `\r\n${dim("─".repeat(Math.min(cols, 72)))}\r\n${tone(91, ">")} `;

/** What the pane shows for what the owner typed: text, Enter and Backspace (keys are not drawn). */
function echo(text: string): string {
  return text
    .replace(/\x1b(?:\[[0-9;?]*[ -/]*[@-~]|O.|.)?/g, "")
    .replace(/[\x00-\x07\x09-\x0c\x0e-\x1f]/g, "")
    .replace(/\r/g, `\r\n${tone(91, ">")} `)
    .replace(/\x7f|\x08/g, "\b \b");
}

/** Text as edited: a Backspace takes back the character before it. */
function edited(text: string): string {
  let out = "";
  for (const ch of text) out = ch === "\x7f" || ch === "\b" ? out.slice(0, -1) : out + ch;
  return out;
}

/** One socket's Take control state (#350). */
interface Control {
  mode: "view" | "control";
  /** What the owner typed while the worker was mid-turn, edits applied. */
  held: string;
  /** When a Ctrl-C started waiting for its confirm; null: none waits. */
  pending: number | null;
  lastInput: number;
  /** The line being typed, for the `!` warning. */
  line: string;
  /** The turn the last frame said. */
  turn: "busy" | "idle" | "unknown";
}

type ControlAnswer = { status: number; body: unknown };
type ControlRoute = [method: string, pattern: RegExp, handle: (m: RegExpMatchArray, body: Record<string, unknown>) => ControlAnswer];

/** The relay for one fake backend: sockets it opened, its ticket route, and its step on `advance`. */
export function fakeRelay(world: World, findRun: (runId: string) => FakeRun | undefined) {
  const sockets = new Set<FakeTerminalSocket>();
  const lastPing = new WeakMap<FakeTerminalSocket, number>();
  const controls = new WeakMap<FakeTerminalSocket, Control>();
  const tickets = new Map<string, { runId: string; socketId: string; expires: number }>();
  let made = 0;

  const elapsed = () => world.now - world.start;
  const runOf = (socket: FakeTerminalSocket) => findRun(decodeURIComponent(runOfPath(socket.path) ?? ""));
  const turnOf = (run: FakeRun): Control["turn"] =>
    isDirect(world, run) ? "unknown" : run.terminal?.busyUntil !== undefined && elapsed() < run.terminal.busyUntil ? "busy" : "idle";
  const peers = (socket: FakeTerminalSocket, run: FakeRun) =>
    [...sockets].filter((s) => s !== socket && s.readyState === 1 && s.attached && runOf(s) === run);

  /** `terminal_closed`, then the close frame with the same code, as the relay does. */
  function refuse(socket: FakeTerminalSocket, code: number) {
    const [kind, reason] = SAID[code] ?? ["error", "PartyFact couldn't relay the terminal. Open it again."];
    socket.emit({ event: "terminal_closed", data: { kind, code, reason } });
    socket.end(code, reason);
  }

  /** Why this socket can't take control now; null: it can (or has it). */
  function blockedOf(socket: FakeTerminalSocket, run: FakeRun): string | null {
    if (controls.get(socket)?.mode === "control") return null;
    const writer = run.terminal?.writer;
    if (writer && writer !== socket.controlId) return ELSEWHERE;
    return isDirect(world, run) && run.box ? DIRECT_SHARED : null;
  }

  /** The socket's `terminal_control` frame, as `ControlSession.frame` builds it. */
  function tell(socket: FakeTerminalSocket, run: FakeRun, reason: ControlReason, message: string | null = null) {
    const c = controls.get(socket)!;
    const on = c.mode === "control";
    const writer = run.terminal?.writer;
    const blocked = blockedOf(socket, run);
    socket.emit({
      event: "terminal_control",
      data: {
        socket_id: socket.controlId,
        mode: c.mode,
        can_take_control: !on && blocked === null,
        blocked_reason: blocked,
        writer: writer ? (writer === socket.controlId ? "this" : "other") : null,
        idle_drop_seconds: on ? IDLE_SECONDS : null,
        shared_sandbox: Boolean(run.box),
        turn: on ? c.turn : "unknown",
        held_bytes: on ? new TextEncoder().encode(c.held).length : 0,
        held_preview: on && c.held ? c.held : null,
        pending_confirm: on && c.pending !== null ? "interrupt" : null,
        reason,
        message,
      },
    });
  }

  /** A fresh seed of the pane, as the relay reads it again after a mode change. */
  function reseed(socket: FakeTerminalSocket, run: FakeRun) {
    const on = controls.get(socket)?.mode === "control";
    socket.bytes(seed(run, 80) + (on && turnOf(run) !== "busy" ? prompt(80) : spinner(Math.floor(elapsed() / 1000))));
  }

  function grant(socket: FakeTerminalSocket, run: FakeRun, ticket: unknown) {
    const c = controls.get(socket)!;
    if (c.mode === "control") return;
    const found = typeof ticket === "string" ? tickets.get(ticket) : undefined;
    if (typeof ticket === "string") tickets.delete(ticket);
    if (!found || found.expires <= world.now || found.socketId !== socket.controlId || found.runId !== run.run_id) {
      return tell(socket, run, "refused", BAD_TICKET);
    }
    const blocked = blockedOf(socket, run);
    if (blocked) return tell(socket, run, "refused", blocked);
    run.terminal = { ...run.terminal, writer: socket.controlId };
    // The turn is not read yet: input goes through until the first reading (#362's "unknown")
    Object.assign(c, { mode: "control", held: "", pending: null, lastInput: world.now, line: "", turn: "unknown" });
    tell(socket, run, "granted", run.box ? NOTICE : null);
    reseed(socket, run);
    for (const peer of peers(socket, run)) tell(peer, run, "taken_elsewhere");
  }

  /** Back to view: hand back, idle, or the socket closed (then nothing is said to it). */
  function release(socket: FakeTerminalSocket, run: FakeRun, reason: ControlReason | "closed", message: string | null = null) {
    const c = controls.get(socket);
    if (!c || c.mode !== "control") return;
    const held = new TextEncoder().encode(c.held).length;
    Object.assign(c, { mode: "view", held: "", pending: null, line: "", turn: "unknown" });
    if (run.terminal?.writer === socket.controlId) run.terminal = { ...run.terminal, writer: undefined };
    if (reason !== "closed") {
      tell(socket, run, reason, message ?? (held ? `${held} held bytes were dropped.` : null));
      reseed(socket, run);
    }
    for (const peer of peers(socket, run)) tell(peer, run, "released_elsewhere");
  }

  /** What the owner typed, through #362's gate: Ctrl-C waits, mid-turn is held, `!` is flagged. */
  function typed(socket: FakeTerminalSocket, run: FakeRun, data: string) {
    const c = controls.get(socket)!;
    if (c.mode !== "control") return;
    c.lastInput = world.now;
    const at = data.indexOf("\x03");
    const text = at >= 0 ? data.slice(0, at) : data;
    let bang = false;
    for (const ch of text) {
      if (ch === "\r") {
        bang ||= c.line.startsWith("!");
        c.line = "";
      } else c.line = edited(c.line + ch);
    }
    if (text && text !== "\x1b" && c.turn === "busy") {
      const next = edited(c.held + text);
      const full = new TextEncoder().encode(next).length > HELD_MAX;
      if (!full) c.held = next;
      tell(socket, run, "held", full ? HELD_FULL : HELD);
    } else if (text) socket.bytes(echo(text));
    if (bang) tell(socket, run, "unguarded_command", BANG);
    if (at >= 0) {
      c.pending = world.now;
      tell(socket, run, "confirm_interrupt", CONFIRM);
    }
  }

  function interrupt(socket: FakeTerminalSocket, run: FakeRun, send: boolean) {
    const c = controls.get(socket)!;
    if (c.mode !== "control" || c.pending === null) return;
    c.pending = null;
    if (!send) return tell(socket, run, "interrupt_cancelled");
    // The interrupt ends the worker's turn
    if (c.turn === "busy") run.terminal = { ...run.terminal, busyUntil: elapsed() };
    socket.bytes(`^C\r\n  ${dim("⎿  Interrupted by user")}`);
    tell(socket, run, "interrupt_sent");
  }

  /** A frame the viewer sent: JSON control as text, input as binary. */
  function received(socket: FakeTerminalSocket, data: string | Uint8Array) {
    const run = runOf(socket);
    if (!run || !socket.attached) return;
    if (data.length > FRAME_MAX) {
      socket.emit({ event: "terminal_closed", data: { kind: "too_big", code: 1009, reason: "That frame was too big. Open the terminal again." } });
      return socket.end(1009);
    }
    if (typeof data !== "string") return typed(socket, run, new TextDecoder().decode(data));
    let frame: Record<string, unknown>;
    try {
      frame = JSON.parse(data) as Record<string, unknown>;
    } catch {
      return;
    }
    const c = controls.get(socket)!;
    if (frame.type === "take_control") grant(socket, run, frame.ticket);
    else if (frame.type === "hand_back") release(socket, run, "handed_back");
    else if ((frame.type === "confirm" || frame.type === "cancel") && frame.action === "interrupt") interrupt(socket, run, frame.type === "confirm");
    else if (frame.type === "discard_held" && c.mode === "control" && c.held) {
      c.held = "";
      tell(socket, run, "held_dropped");
    }
  }

  function attach(socket: FakeTerminalSocket, run: FakeRun) {
    socket.attached = true;
    socket.controlId = `fake-socket-${String((made += 1)).padStart(8, "0")}`;
    socket.received = (data) => received(socket, data);
    socket.left = () => release(socket, run, "closed");
    controls.set(socket, { mode: "view", held: "", pending: null, lastInput: world.now, line: "", turn: "unknown" });
    lastPing.set(socket, world.now);
    socket.emit({
      event: "terminal_open",
      data: {
        run_id: run.run_id,
        mode: "view",
        source: isDirect(world, run) ? "sandbox_bridge" : "omni_attach",
        closes_at: new Date(world.now + 3_600_000).toISOString(),
        shared_sandbox: Boolean(run.box),
      },
    });
    tell(socket, run, "opened");
    socket.bytes(seed(run, 80) + spinner(Math.floor(elapsed() / 1000)));
  }

  /** In control, on `advance`: the idle lease, the Ctrl-C confirm's clock, the worker's turn. */
  function steer(socket: FakeTerminalSocket, run: FakeRun): boolean {
    const c = controls.get(socket);
    if (!c || c.mode !== "control") return false;
    if (world.now - c.lastInput >= IDLE_SECONDS * 1000) {
      release(socket, run, "idle", IDLE);
      return true;
    }
    if (c.pending !== null && world.now - c.pending >= CONFIRM_MS) {
      c.pending = null;
      tell(socket, run, "interrupt_cancelled", CONFIRM_TIMED_OUT);
    }
    const was = c.turn;
    c.turn = turnOf(run);
    if (was === "busy" && c.turn !== "busy") {
      socket.bytes(prompt(80));
      if (c.held) {
        socket.bytes(echo(c.held));
        c.held = "";
        tell(socket, run, "held_sent", HELD_SENT);
      } else tell(socket, run, "turn");
    } else if (was !== c.turn) tell(socket, run, "turn");
    return c.turn !== "busy";
  }

  /** Where the run's pane stands now: attach it, tick it, or close with the relay's code. */
  function follow(socket: FakeTerminalSocket) {
    // The route is unmounted with the flag off: the upgrade fails, as a browser sees it
    if (!world.runTerminal) return socket.end(1006);
    const run = runOf(socket);
    if (!run) return refuse(socket, CLOSE.notFound);
    if (run.terminal?.refuse) return refuse(socket, run.terminal.refuse);
    const view = runView(world, run);
    if (!view.omni_session) return refuse(socket, CLOSE.noTerminal);
    const pane = paneOf(view);
    if (pane === "gone") return refuse(socket, CLOSE.gone);
    if (pane === "waiting") return refuse(socket, CLOSE.starting);
    if (!socket.attached) return attach(socket, run);
    if (world.now - (lastPing.get(socket) ?? 0) >= 25_000) {
      lastPing.set(socket, world.now);
      socket.emit({ event: "terminal_ping", data: { at: new Date(world.now).toISOString() } });
    }
    // At the composer the owner types into, the spinner is still
    if (!steer(socket, run)) socket.bytes(spinner(Math.floor(elapsed() / 1000)));
  }

  /** `POST /api/runs/{id}/terminal/control`: a 30 s single-use ticket for one open socket. */
  const routes: ControlRoute[] = [
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/terminal\/control$/,
      (m, body) => {
        if (!world.runTerminal) return { status: 404, body: { detail: "Not Found" } };
        const run = findRun(decodeURIComponent(m[1]));
        const socket = [...sockets].find((s) => s.readyState === 1 && s.attached && s.controlId === body.socket_id);
        if (!run || !socket || runOf(socket) !== run) return { status: 404, body: { detail: NO_SOCKET } };
        if (controls.get(socket)?.mode === "control") return { status: 409, body: { detail: "This tab already has control." } };
        const blocked = blockedOf(socket, run);
        if (blocked) return { status: 409, body: { detail: blocked } };
        const ticket = `fake-ticket-${(made += 1)}-${Math.random().toString(36).slice(2, 12)}`;
        tickets.set(ticket, { runId: run.run_id, socketId: socket.controlId, expires: world.now + TICKET_MS });
        return { status: 200, body: { ticket, expires_at: new Date(world.now + TICKET_MS).toISOString() } };
      },
    ],
  ];

  return {
    sockets,
    routes,
    open(path: string): Socket | null {
      if (!runOfPath(path)) return null;
      const socket = new FakeTerminalSocket(path, follow);
      sockets.add(socket);
      return socket;
    },
    step() {
      for (const socket of [...sockets]) {
        if (socket.readyState >= 2) sockets.delete(socket);
        else if (socket.readyState === 1) follow(socket);
      }
    },
  };
}
