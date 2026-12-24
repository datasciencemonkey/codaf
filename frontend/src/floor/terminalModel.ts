import { CLOSE, type TerminalControl, type WorkerTurn } from "../api/runTerminal";
import type { RunView } from "../api/types";

/**
 * Open terminal on a run (design 2026-12-23 "Edge cases", "UX"; #349): what each close from the
 * relay (#348) means, the plain words and next step for every state, and the SSH command. Every
 * failure names its cause and one next step. What the run offers is `RunView.terminal` itself.
 */

export type TerminalPhase =
  | "connecting"
  | "watching"
  | "waiting"
  | "slowStart"
  | "reconnecting"
  | "restarting"
  | "lagging"
  | "exited"
  | "gone"
  | "busy"
  | "signedOut"
  | "expired"
  | "unreachable"
  | "noTerminal"
  | "notFound"
  | "error"
  | "paused";

/** What the owner can do next. `auto`: nothing; it happens on its own, and the words say so. */
export type NextStep = "auto" | "retry" | "results" | "rerun" | "omni" | "signIn" | "reload" | "close";

export interface PhaseCopy {
  /** The panel bar's word for it. */
  word: string;
  /** The message over the screen; null while watching. */
  text: string | null;
  /** Its next steps, best first; the panel offers those it can. */
  next: readonly NextStep[];
}

export const PHASE_COPY: Record<TerminalPhase, PhaseCopy> = {
  connecting: { word: "Connecting…", text: "Connecting to the worker's screen…", next: ["auto"] },
  watching: { word: "Watching · view-only", text: null, next: [] },
  waiting: { word: "Worker starting…", text: "Worker starting… The screen opens here on its own once it's ready.", next: ["auto"] },
  slowStart: { word: "Still starting", text: "The worker is taking a while to start.", next: ["retry", "omni"] },
  reconnecting: { word: "Reconnecting…", text: "The connection dropped. Reconnecting…", next: ["auto"] },
  restarting: { word: "Reconnecting…", text: "PartyFact restarted. Reconnecting, view-only…", next: ["auto"] },
  lagging: { word: "Repainting…", text: "The screen fell behind. Repainting it…", next: ["auto"] },
  exited: {
    word: "Claude exited",
    text: "Claude exited in the worker's pane. Message the worker to start it again, then watch again.",
    next: ["retry", "omni"],
  },
  gone: { word: "Run closed", text: "The run is closed and its Sandbox is gone, so there's no screen left to watch.", next: ["results", "rerun"] },
  busy: { word: "Not watching", text: "This run already has 3 terminals open. Close one of them, then try again.", next: ["retry"] },
  signedOut: { word: "Signed out", text: "Watching needs your secure-code sign-in to Databricks. Sign in, then watch again.", next: ["signIn", "retry"] },
  expired: { word: "Signed out", text: "Your browser sign-in expired. Reload the page to keep watching.", next: ["reload"] },
  unreachable: { word: "Can't attach", text: "Omni isn't answering, so the worker's screen can't be reached right now.", next: ["retry", "omni"] },
  noTerminal: { word: "No terminal", text: "This run's worker isn't an Omni session PartyFact can reach, so it has no terminal.", next: ["omni"] },
  notFound: { word: "Not watching", text: "This run isn't here any more.", next: [] },
  error: { word: "Not watching", text: "PartyFact couldn't relay the terminal.", next: ["retry"] },
  paused: { word: "Paused", text: "Stopped watching while this tab was hidden. It picks up again when you come back.", next: ["retry"] },
};

/** The phase's next steps the panel can offer now; closing the panel when it can offer none. */
export function nextSteps(phase: TerminalPhase, available: ReadonlySet<NextStep>): NextStep[] {
  const always: readonly NextStep[] = ["auto", "retry", "reload"];
  const offered = PHASE_COPY[phase].next.filter((s) => always.includes(s) || available.has(s));
  return offered.length > 0 ? offered : ["close"];
}

/** How to go on after a close: at once, after the backoff, on the starting schedule, or not. */
export type Retry = "now" | "later" | "starting" | "no";

/**
 * After the relay closed the socket: the phase it means, and whether to reconnect. `phase`
 * null: stay as it was (the browser token's expiry reconnects silently).
 */
export function afterClose(code: number): { phase: TerminalPhase | null; retry: Retry } {
  switch (code) {
    case CLOSE.expired:
      return { phase: null, retry: "now" };
    case CLOSE.starting:
      return { phase: "waiting", retry: "starting" };
    case CLOSE.lagging:
      return { phase: "lagging", retry: "later" };
    case CLOSE.restart:
      return { phase: "restarting", retry: "later" };
    case CLOSE.signedOut:
      return { phase: "signedOut", retry: "no" };
    case CLOSE.notFound:
      return { phase: "notFound", retry: "no" };
    case CLOSE.noTerminal:
      return { phase: "noTerminal", retry: "no" };
    case CLOSE.gone:
      return { phase: "gone", retry: "no" };
    case CLOSE.exited:
      return { phase: "exited", retry: "no" };
    case CLOSE.busy:
      return { phase: "busy", retry: "no" };
    case CLOSE.unreachable:
      return { phase: "unreachable", retry: "no" };
    case CLOSE.closed:
    case CLOSE.tooBig:
    case CLOSE.error:
      return { phase: "error", retry: "no" };
    default:
      // A dropped connection (1006, 1001, …) comes back; an app code this build doesn't know does not
      return code >= 4000 ? { phase: "error", retry: "no" } : { phase: "reconnecting", retry: "later" };
  }
}

/** The platform's Sandbox id grammar (`[a-z][a-z0-9-]*[a-z0-9]`, at most 63). */
const SANDBOX_ID = /^[a-z][a-z0-9-]{0,61}[a-z0-9]$/;

/**
 * "Copy SSH command": `databricks sandbox ssh` takes the Sandbox's id, not its `pf-run-*` display
 * name (#139 made them differ). Only an id the platform could have issued is ever put in a
 * command the owner pastes into a shell.
 */
export function sshCommand(sandboxId: string | null | undefined): string | null {
  return sandboxId && SANDBOX_ID.test(sandboxId) ? `databricks sandbox ssh ${sandboxId}` : null;
}

/** The run's SSH command, from `RunView.terminal.sandbox_id` (#359); null while it has none. */
export function sshCommandOf(run: RunView): string | null {
  return sshCommand(run.terminal?.sandbox_id);
}

/**
 * Take control (#350; design 2026-12-23 "UX", owner decisions 2 and 3): the banner's words, the
 * held input's, the `!` warning and the shared-Sandbox notice while the owner types.
 */
export const CONTROL_COPY = {
  inControl: "You're in control",
  explain: "What you type goes to the worker's pane. Esc interrupts it; F6 leaves the screen.",
  held: "Will send when the worker finishes",
  /** Owner decision 2: `!` is allowed, with this one-line warning. */
  unguarded: "Commands you type here aren't checked by guardrails.",
  /** Owner decision 3: Take control in a shared Sandbox is allowed, with this notice. */
  sharedInControl: "Other runs' workers in this Sandbox could see this screen. Don't type secrets.",
  confirm: "Ctrl-C interrupts the worker, and a second one exits Claude. Send it?",
  /** The socket itself dropped while the owner had control, and comes back on its own. */
  connectionLost: "The connection dropped, so control ended. Take control again once the screen is back.",
  /** The socket closed in control for good (the run closed, Claude exited, …). */
  controlEnded: "Control ended with the terminal.",
  /** Keys the owner can't see go anywhere: the way out of the screen. */
  leave: "F6 leaves the screen.",
  tooBig: "That paste is over 64 KiB, so it wasn't sent. Paste less at a time.",
} as const;

/** The worker's turn as the banner says it: Omnigent's reading, so never more than that. */
export const TURN_WORD: Record<WorkerTurn, string | null> = {
  busy: "Worker mid-turn",
  idle: "Worker idle",
  asking: "Worker is asking you",
  unknown: null,
};

export interface ControlSaid {
  text: string;
  /** `warn`: control ended or didn't happen without the owner asking; `info`: what they did. */
  tone: "info" | "warn";
}

const warn = (text: string): ControlSaid => ({ text, tone: "warn" });
const info = (text: string): ControlSaid => ({ text, tone: "info" });

/**
 * What a new `terminal_control` frame says once, beside the screen: why control ended (idle,
 * another run joining on the direct path, the owner's own hand back), a refusal, input that
 * didn't arrive, a held send, a Ctrl-C sent or not. The relay's own words when it has them.
 * Null where the banner, the held line, the confirm or the button already say it.
 */
export function controlSaid(was: TerminalControl | null, now: TerminalControl): ControlSaid | null {
  if (now.reason === "refused") return warn(now.message ?? "Take control wasn't allowed. Try again.");
  if (was?.mode === "control" && now.mode === "view") {
    switch (now.reason) {
      case "handed_back":
        return info(`You handed back control. ${now.message ?? "Watching, view-only."}`);
      case "idle":
        return warn(now.message ?? "Nothing was typed for a while, so control went back to view. Take control to type again.");
      case "shared_sandbox":
        return warn(now.message ?? "Another run joined this Sandbox, so control went back to view. Sign in with secure code to take control.");
      default:
        return warn(now.message ?? "Control ended, so you're watching view-only again.");
    }
  }
  // Held, but it didn't grow: the held input is full and what was typed was dropped
  if (now.reason === "held" && was !== null && was.mode === "control" && now.heldBytes > 0 && now.heldBytes === was.heldBytes) {
    return warn(now.message ?? "Held input is full, so that wasn't kept. Wait for the turn to end, or discard it.");
  }
  switch (now.reason) {
    case "not_sent":
      return warn(now.message ?? "What you typed didn't reach the worker.");
    case "held_sent":
      return info(now.message ?? "Sent what you typed while the worker was mid-turn.");
    case "held_dropped":
      return info("Discarded what you typed while the worker was mid-turn.");
    case "interrupt_sent":
      return info("Sent Ctrl-C to the worker.");
    case "interrupt_cancelled":
      return now.message ? info(now.message) : null;
    default:
      return null;
  }
}
