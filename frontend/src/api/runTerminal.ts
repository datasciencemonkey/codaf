import { enc, record, type Http, type Socket } from "./http";

/**
 * Open terminal's wire, as the relay speaks it (#348, PR #354; `shared/events.schema.json`
 * `terminal_*`): `WS /ws/runs/{run_id}/terminal`. Binary frames carry the pane's bytes; text
 * frames are `{event, data}` JSON: `terminal_open` once attached, `terminal_state` when the
 * Sandbox's sharing or the path changes, `terminal_ping` every 25 s, and `terminal_closed` just
 * before every close the relay makes. View-only, the browser sends
 * nothing at all. This module is the one place the frontend reads the protocol.
 */

/** Why the relay closed (`TerminalCloseKind`); each has its own close code below. */
export type TerminalCloseKind =
  | "closed"
  | "too_big"
  | "error"
  | "expired"
  | "signed_out"
  | "not_found"
  | "lagging"
  | "no_terminal"
  | "gone"
  | "exited"
  | "starting"
  | "busy"
  | "unreachable";

export type ServerFrame =
  | { type: "data"; bytes: Uint8Array }
  /**
   * Attached: the pane's screen follows as binary frames, then its live output. `source`:
   * Omnigent's attach, or the direct path inside the Sandbox (#351).
   */
  | { type: "open"; source: "omni_attach" | "sandbox_bridge"; sharedSandbox: boolean; closesAt: string | null }
  /** Mid-stream: whether other runs share the Sandbox now, and the path. */
  | { type: "state"; source: "omni_attach" | "sandbox_bridge"; sharedSandbox: boolean }
  | { type: "ping" }
  /** The close that follows, in the relay's words (plain, with one next step). */
  | { type: "closed"; kind: TerminalCloseKind | null; code: number; reason: string };

/** The relay's close codes (`run_relay.CLOSES`); uvicorn's shutdown sends 1012. */
export const CLOSE = {
  closed: 1000,
  tooBig: 1009,
  error: 1011,
  restart: 1012,
  expired: 4401,
  signedOut: 4403,
  notFound: 4404,
  lagging: 4408,
  noTerminal: 4409,
  gone: 4410,
  exited: 4411,
  starting: 4425,
  busy: 4429,
  unreachable: 4502,
} as const;

const KINDS: readonly string[] = [
  "closed", "too_big", "error", "expired", "signed_out", "not_found", "lagging",
  "no_terminal", "gone", "exited", "starting", "busy", "unreachable",
] satisfies TerminalCloseKind[];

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
  const d = record(body?.data);
  if (!d) return null;
  switch (body?.event) {
    case "terminal_open":
      return {
        type: "open",
        source: d.source === "sandbox_bridge" ? "sandbox_bridge" : "omni_attach",
        sharedSandbox: d.shared_sandbox === true,
        closesAt: typeof d.closes_at === "string" ? d.closes_at : null,
      };
    case "terminal_state":
      return { type: "state", source: d.source === "sandbox_bridge" ? "sandbox_bridge" : "omni_attach", sharedSandbox: d.shared_sandbox === true };
    case "terminal_ping":
      return { type: "ping" };
    case "terminal_closed":
      return typeof d.code === "number"
        ? {
            type: "closed",
            kind: typeof d.kind === "string" && KINDS.includes(d.kind) ? (d.kind as TerminalCloseKind) : null,
            code: d.code,
            reason: typeof d.reason === "string" ? d.reason : "",
          }
        : null;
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
