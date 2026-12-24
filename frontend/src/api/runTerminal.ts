import { enc, record, type Http, type Socket } from "./http";

/**
 * Open terminal's wire (design 2026-12-23 "Architecture", must-haves 7-10): `WS
 * /ws/runs/{run_id}/terminal`. Binary frames carry the pane's bytes; text frames carry typed JSON
 * control. A viewer sends no input and no resize, only `pong`. The relay (#348) owns this
 * protocol: this module is the one place the frontend reads it, so a change there is a change here.
 */

/** Which path reached the pane: Omnigent's attach, or the direct path inside the Sandbox (PR4). */
export type TerminalPath = "omni_attach" | "sandbox_bridge";

/** What the relay says while no pane is on the wire: up soon, coming back, or Claude has exited. */
export type TerminalStatus = "starting" | "relaunching" | "exited";

export type ServerFrame =
  | { type: "data"; bytes: Uint8Array }
  /** Attached (again): the screen is reset, then repainted from a fresh seed at the pane's size. */
  | { type: "hello"; path: TerminalPath; cols: number; rows: number; sandboxId: string | null; shared: boolean }
  | { type: "status"; status: TerminalStatus }
  /** The pane's own size changed. */
  | { type: "resize"; cols: number; rows: number }
  /** Output was dropped (a slow viewer never slows the worker): the screen is repainted. */
  | { type: "reseed" }
  | { type: "ping" };

/**
 * The close codes the panel reads. Refusals come after `accept()` (must-have 10), so the browser
 * sees the code; a refusal before it reaches the browser as 1006.
 */
export const CLOSE = {
  /** The server ended the stream. */
  normal: 1000,
  /** The app restarted (or is redeploying): reconnect, view-only. */
  restart: 1012,
  /** The OBO token that opened the socket expired: reconnect at once. */
  expired: 4401,
  /** Open terminal is off, or this is not the owner's run. */
  refused: 4403,
  /** The run's Sandbox was stopped or deleted. */
  sandboxGone: 4404,
  /** The run is closed. */
  runClosed: 4410,
  /** Three viewers are already watching. */
  busy: 4429,
  /** Omnigent can't be reached, and no direct path is open yet. */
  unreachable: 4502,
} as const;

/** The only frame a viewer sends: the answer to the relay's `ping` (heartbeat, must-have 9). */
export const PONG = JSON.stringify({ type: "pong" });

const STATUSES: readonly string[] = ["starting", "relaunching", "exited"] satisfies TerminalStatus[];

/** A PTY size the relay may set: 1-500, as `PtySize` allows at start. */
function size(value: unknown, fallback: number): number | null {
  if (value === undefined) return fallback;
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 500 ? value : null;
}

/** One frame off the wire, or null for anything the panel doesn't read. */
export function parseFrame(data: unknown): ServerFrame | null {
  // By tag, not instanceof: a buffer from another realm (a worker, a test's encoder) is one too
  if (Object.prototype.toString.call(data) === "[object ArrayBuffer]") return { type: "data", bytes: new Uint8Array(data as ArrayBuffer) };
  if (ArrayBuffer.isView(data)) return { type: "data", bytes: new Uint8Array(data.buffer, data.byteOffset, data.byteLength) };
  if (typeof data !== "string") return null;
  let body: Record<string, unknown> | null;
  try {
    body = record(JSON.parse(data));
  } catch {
    return null;
  }
  switch (body?.type) {
    case "hello": {
      const cols = size(body.cols, 80);
      const rows = size(body.rows, 24);
      if (cols === null || rows === null) return null;
      return {
        type: "hello",
        path: body.path === "sandbox_bridge" ? "sandbox_bridge" : "omni_attach",
        cols,
        rows,
        sandboxId: typeof body.sandbox_id === "string" ? body.sandbox_id : null,
        shared: body.shared === true,
      };
    }
    case "status":
      return typeof body.status === "string" && STATUSES.includes(body.status)
        ? { type: "status", status: body.status as TerminalStatus }
        : null;
    case "resize": {
      const cols = size(body.cols, -1);
      const rows = size(body.rows, -1);
      return cols !== null && rows !== null && cols > 0 && rows > 0 ? { type: "resize", cols, rows } : null;
    }
    case "reseed":
      return { type: "reseed" };
    case "ping":
      return { type: "ping" };
    default:
      return null;
  }
}

export interface RunTerminalApi {
  /** Watch the run's worker pane, view-only; null where the browser has no WebSocket. */
  open(runId: string): Socket | null;
}

export function createRunTerminalApi(http: Http): RunTerminalApi {
  return { open: (runId) => http.socket(`/ws/runs/${enc(runId)}/terminal`) };
}
