import type { Socket } from "../http";
import { CLOSE } from "../runTerminal";
import type { RunView } from "../types";
import type { FakeRun, World } from "./scenarios.fake";
import { runView } from "./views.fake";

/**
 * Open terminal's relay in memory (#349), speaking #348's `WS /ws/runs/{run_id}/terminal`: on
 * open the run's pane is attached (`terminal_open`, then a seed of the worker's screen), or the
 * relay says why not (`terminal_closed`, then the close with its code). `advance` pings every
 * 25 s, ticks the worker's spinner and follows the run: a run closed or its Sandbox gone closes
 * 4410. The route is mounted only while the world's `runTerminal` flag is on.
 */

/** How a run's relay behaves; unset: it attaches the run's Omni pane. */
export interface FakeTerminal {
  /** The relay refuses the socket with this close code once it opens. */
  refuse?: number;
  /** Its pane is reached directly inside the Sandbox (PR4's path), as `RunView.terminal.path` says. */
  direct?: boolean;
}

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
  /** Attached to the pane (a `hello` went out). */
  attached = false;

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

  send(data: string) {
    if (this.readyState !== 1) throw new Error("The socket is not open");
    this.sent.push(data);
  }

  close(code = 1000, reason = "") {
    if (this.readyState >= 2) return;
    this.readyState = 3;
    this.closedWith = code;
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
  const common = { can_take_control: false, control_blocked_reason: null, shared_sandbox, sandbox_id };
  if (refused !== null) return { ...common, can_open: false, blocked_reason: SAID[refused][1], path: null };
  const direct = run.terminal?.direct || world.secureCode.state !== "signed_in";
  return { ...common, can_open: true, blocked_reason: null, path: direct ? "direct" : "omni" };
}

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

/** The relay for one fake backend: sockets it opened, and its step on `advance`. */
export function fakeRelay(world: World, findRun: (runId: string) => FakeRun | undefined) {
  const sockets = new Set<FakeTerminalSocket>();

  const lastPing = new WeakMap<FakeTerminalSocket, number>();

  /** `terminal_closed`, then the close frame with the same code, as the relay does. */
  function refuse(socket: FakeTerminalSocket, code: number) {
    const [kind, reason] = SAID[code] ?? ["error", "PartyFact couldn't relay the terminal. Open it again."];
    socket.emit({ event: "terminal_closed", data: { kind, code, reason } });
    socket.end(code, reason);
  }

  function attach(socket: FakeTerminalSocket, run: FakeRun) {
    socket.attached = true;
    lastPing.set(socket, world.now);
    socket.emit({
      event: "terminal_open",
      data: {
        run_id: run.run_id,
        mode: "view",
        source: run.terminal?.direct || world.secureCode.state !== "signed_in" ? "sandbox_bridge" : "omni_attach",
        closes_at: new Date(world.now + 3_600_000).toISOString(),
        shared_sandbox: Boolean(run.box),
      },
    });
    socket.bytes(seed(run, 80) + spinner(Math.floor((world.now - world.start) / 1000)));
  }

  /** Where the run's pane stands now: attach it, tick it, or close with the relay's code. */
  function follow(socket: FakeTerminalSocket) {
    // The route is unmounted with the flag off: the upgrade fails, as a browser sees it
    if (!world.runTerminal) return socket.end(1006);
    const run = findRun(decodeURIComponent(runOfPath(socket.path) ?? ""));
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
    socket.bytes(spinner(Math.floor((world.now - world.start) / 1000)));
  }

  return {
    sockets,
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
