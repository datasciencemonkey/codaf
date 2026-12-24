import type { Socket } from "../http";
import type { TerminalPath } from "../runTerminal";
import { CLOSE } from "../runTerminal";
import type { FakeRun, World } from "./scenarios.fake";
import { runView } from "./views.fake";

/**
 * Open terminal's relay in memory (#349; the real one is #348's `WS /ws/runs/{run_id}/terminal`).
 * It speaks the frames `runTerminal.ts` reads: on open the run's pane is attached (`hello`, then
 * a seed of the worker's screen), or it says the worker is starting, or it closes with the code
 * the real relay would. `advance` ticks the worker's spinner and follows the run: a Sandbox gone
 * closes 4404, a run closed 4410.
 */

/** How a run's relay behaves; unset: it attaches Omni's pane at 100x30. */
export interface FakeTerminal {
  path?: TerminalPath;
  cols?: number;
  rows?: number;
  /** The relay refuses the socket with this close code once it opens. */
  refuse?: number;
}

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
  /** Said the worker is starting. */
  waiting = false;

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

/** The run's Sandbox id, the one `databricks sandbox ssh` takes (not its `pf-run-*` name). */
export function fakeSandboxId(run: FakeRun): string {
  return run.box ?? `pf-run-${run.run_id.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-0a1b2c3d4e`;
}

type Pane = "waiting" | "ready" | "gone" | "closed";

function paneOf(world: World, run: FakeRun): Pane {
  const view = runView(world, run);
  const box = view.sandbox;
  if (box?.state === "deleted" || (box?.state === "ended" && !box.reusable)) return "gone";
  if (!view.omni_session || view.omni_session.state === "ended") return "closed";
  return view.omni_session.state === "starting" || !box || box.state === "starting" ? "waiting" : "ready";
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
    `${tone(32, "⏺")} I'll start with how the connector builds its HTTP requests.`,
    "",
    `${tone(32, "⏺")} ${"Read"}(src/client.py)`,
    `  ${dim("⎿  Read 182 lines")}`,
    "",
    `${tone(32, "⏺")} Every request goes through one session, so the header belongs there.`,
    "",
    `${tone(32, "⏺")} Update(src/client.py)`,
    `  ${dim("⎿  Updated src/client.py with 3 additions")}`,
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

  function attach(socket: FakeTerminalSocket, run: FakeRun) {
    const cols = run.terminal?.cols ?? 100;
    const rows = run.terminal?.rows ?? 30;
    socket.attached = true;
    socket.emit({
      type: "hello",
      path: run.terminal?.path ?? "omni_attach",
      mode: "view",
      cols,
      rows,
      sandbox_id: fakeSandboxId(run),
      shared: Boolean(run.box),
    });
    socket.bytes(seed(run, cols) + spinner(Math.floor((world.now - world.start) / 1000)));
  }

  /** Where the run's pane stands now: attach it, or close with the relay's code. */
  function follow(socket: FakeTerminalSocket) {
    const run = findRun(decodeURIComponent(runOfPath(socket.path) ?? ""));
    if (!run || !world.me.run_terminal) return socket.end(run ? CLOSE.refused : CLOSE.runClosed);
    if (run.terminal?.refuse) return socket.end(run.terminal.refuse);
    const pane = paneOf(world, run);
    if (pane === "gone") return socket.end(CLOSE.sandboxGone);
    if (pane === "closed") return socket.end(CLOSE.runClosed);
    if (pane === "waiting") {
      if (!socket.waiting) socket.emit({ type: "status", status: "starting" });
      socket.waiting = true;
      return;
    }
    if (!socket.attached) return attach(socket, run);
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
