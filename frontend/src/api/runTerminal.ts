import { enc, record, type Http, type Reply, type Socket } from "./http";
import type { TerminalTicketReply } from "./views";

/**
 * Open terminal's wire, as the relay speaks it (#348, PR #354; `shared/events.schema.json`
 * `terminal_*`): `WS /ws/runs/{run_id}/terminal`. Binary frames carry the pane's bytes; text
 * frames are `{event, data}` JSON: `terminal_open` once attached, `terminal_control` right after
 * it and whenever the socket's control state changes (#350), `terminal_state` when the Sandbox's
 * sharing or the path changes in view, `terminal_ping` every 25 s, and `terminal_closed` just
 * before every close the relay makes. Watching, the browser sends nothing at all. Take control
 * (#350, PR #362) mints a ticket over a CSRF-checked POST, sends it as the socket's first frame,
 * then sends input as binary frames (one per xterm `onData`) and its own JSON control frames;
 * never a resize. This module is the one place the frontend reads and writes the protocol.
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
  /** This socket's control state (#350): the newest one is the truth. */
  | { type: "control"; control: TerminalControl }
  /** Mid-stream: whether other runs share the Sandbox now, and the path. */
  | { type: "state"; source: "omni_attach" | "sandbox_bridge"; sharedSandbox: boolean }
  | { type: "ping" }
  /** The close that follows, in the relay's words (plain, with one next step). */
  | { type: "closed"; kind: TerminalCloseKind | null; code: number; reason: string };

/** Why a `terminal_control` frame was sent (`TerminalControlReason` in the events schema). */
export const CONTROL_REASONS = [
  "opened",
  "granted",
  "refused",
  "handed_back",
  "idle",
  "shared_sandbox",
  "taken_elsewhere",
  "released_elsewhere",
  "turn",
  "held",
  "held_sent",
  "held_dropped",
  "confirm_interrupt",
  "interrupt_sent",
  "interrupt_cancelled",
  "unguarded_command",
  "not_sent",
] as const;

export type ControlReason = (typeof CONTROL_REASONS)[number];

/** The worker's turn, as Omnigent reads it while in control on the Omni path (unconfirmed). */
export type WorkerTurn = "busy" | "idle" | "asking" | "unknown";

/** `terminal_control` (`TerminalControlView`): this socket's Take control state (#350). */
export interface TerminalControl {
  /** What the ticket POST names. */
  socketId: string;
  mode: "view" | "control";
  /** A ticket for this socket would be granted now. */
  canTakeControl: boolean;
  /** Why not, in plain words with one next step; null when it can (or has it). */
  blockedReason: string | null;
  /** Which socket holds the run's one writer lease; null: nobody. */
  writer: "this" | "other" | null;
  /** In control: it drops to view after this long without input. */
  idleDropSeconds: number | null;
  /** Other runs' workers in this Sandbox could see this screen: the notice. */
  sharedSandbox: boolean;
  turn: WorkerTurn;
  /** Input held while the worker is mid-turn, sent when the turn ends; 0: none. */
  heldBytes: number;
  heldPreview: string | null;
  /** A Ctrl-C waits for the owner's OK. */
  pendingConfirm: "interrupt" | null;
  /** Why this frame came; null: a reason this build doesn't know (the state still holds). */
  reason: ControlReason | null;
  /** The relay's plain words for it, when it needs saying. */
  message: string | null;
}

const TURNS: readonly string[] = ["busy", "idle", "asking", "unknown"] satisfies WorkerTurn[];
const text = (v: unknown) => (typeof v === "string" ? v : null);

function parseControl(d: Record<string, unknown>): TerminalControl | null {
  if (typeof d.socket_id !== "string" || !d.socket_id || (d.mode !== "view" && d.mode !== "control")) return null;
  const held = typeof d.held_bytes === "number" && d.held_bytes > 0 ? d.held_bytes : 0;
  return {
    socketId: d.socket_id,
    mode: d.mode,
    canTakeControl: d.can_take_control === true,
    blockedReason: text(d.blocked_reason),
    writer: d.writer === "this" || d.writer === "other" ? d.writer : null,
    idleDropSeconds: typeof d.idle_drop_seconds === "number" ? d.idle_drop_seconds : null,
    sharedSandbox: d.shared_sandbox === true,
    turn: typeof d.turn === "string" && TURNS.includes(d.turn) ? (d.turn as WorkerTurn) : "unknown",
    heldBytes: held,
    heldPreview: held > 0 ? text(d.held_preview) : null,
    pendingConfirm: d.pending_confirm === "interrupt" ? "interrupt" : null,
    reason: typeof d.reason === "string" && (CONTROL_REASONS as readonly string[]).includes(d.reason) ? (d.reason as ControlReason) : null,
    message: text(d.message),
  };
}

/** The browser's JSON control frames (#350): text frames, never the pane's input. */
export const toRelay = {
  /** The ticket the POST minted for this socket: the first frame it sends. */
  takeControl: (ticket: string) => JSON.stringify({ type: "take_control", ticket }),
  handBack: () => JSON.stringify({ type: "hand_back" }),
  /** The Ctrl-C guard's answer: send the held Ctrl-C, or don't. */
  interrupt: (send: boolean) => JSON.stringify({ type: send ? "confirm" : "cancel", action: "interrupt" }),
  discardHeld: () => JSON.stringify({ type: "discard_held" }),
};

/** What the owner typed (one xterm `onData`), as the binary frame the relay takes as input. */
export const inputFrame = (data: string): Uint8Array => new TextEncoder().encode(data);

/** The relay closes a socket (1009) whose frame is bigger than this (`run_relay.FRAME_MAX`). */
export const INPUT_FRAME_MAX = 64 * 1024;

// The answers a terminal sends to a program's queries, and its focus reports: #362's `_REPLY`
// set, plus the DEC cursor report (`CSI ? r ; c R`) and focus in/out (`CSI I`, `CSI O`)
const ANSWER =
  /^(?:\x1b\[\??\d+;\d+R|\x1b\[[?>=][\d;]*c|\x1b\[\??\d+;\d+\$y|\x1b\[\d+n|\x1b\[\?\d+u|\x1b\[\d+(?:;\d+){1,2}t|\x1b\][\d;]*[^\x07\x1b]*(?:\x07|\x1b\\)|\x1bP[^\x1b]*\x1b\\|\x1b\[[IO])+$/;

/**
 * Bytes xterm sent on its own, not the owner's typing: they never go to the pane (the relay
 * drops them too, since tmux already answered), nor count as input for the idle lease.
 */
export const isTerminalAnswer = (data: string): boolean => ANSWER.test(data);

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
    case "terminal_control": {
      const control = parseControl(d);
      return control ? { type: "control", control } : null;
    }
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
  /**
   * A single-use, 30 s ticket that makes this open socket the run's writer (#350); send it on
   * that socket with `toRelay.takeControl`. A 409's `error` says why not, in plain words.
   */
  takeControl(runId: string, socketId: string, csrf: string): Promise<Reply<TerminalTicketReply>>;
}

function parseTicket(body: unknown): TerminalTicketReply | null {
  const b = record(body);
  return typeof b?.ticket === "string" && b.ticket && typeof b.expires_at === "string" ? { ticket: b.ticket, expires_at: b.expires_at } : null;
}

export function createRunTerminalApi(http: Http): RunTerminalApi {
  return {
    open: (runId) => http.socket(`/ws/runs/${enc(runId)}/terminal`),
    takeControl: (runId, socketId, csrf) =>
      http.write<TerminalTicketReply | null>("POST", `/api/runs/${enc(runId)}/terminal/control`, csrf, { socket_id: socketId }, parseTicket),
  };
}
