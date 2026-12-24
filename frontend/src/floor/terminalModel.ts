import { record } from "../api/http";
import { CLOSE } from "../api/runTerminal";
import type { RunView } from "../api/types";

/**
 * Open terminal on a run (design 2026-12-23 "Edge cases", "UX"; #349): what the run view offers,
 * what each close from the relay (#348) means, and the plain words and next step for every
 * state. Every failure names its cause and one next step.
 */

/**
 * `RunView.terminal`, which #354 adds to the contract (null while the app's flag is off). Read
 * here, ahead of the generated types, so a run without it (today's backend) offers nothing.
 * `sandbox_id` is the backend ask for Copy SSH command: the id `databricks sandbox ssh` takes.
 */
export interface TerminalOffer {
  canOpen: boolean;
  /** Why it can't open now, in the backend's words. */
  blockedReason: string | null;
  /** How the pane is reached: Omni's attach, or directly inside the Sandbox (PR4). */
  path: "omni" | "direct" | null;
  /** The run's worker shares its Sandbox with other runs' workers. */
  sharedSandbox: boolean;
  sandboxId: string | null;
}

export function terminalOffer(run: RunView): TerminalOffer | null {
  const t = record((run as unknown as Record<string, unknown>).terminal);
  if (!t) return null;
  return {
    canOpen: t.can_open === true,
    blockedReason: typeof t.blocked_reason === "string" && t.blocked_reason ? t.blocked_reason : null,
    path: t.path === "omni" || t.path === "direct" ? t.path : null,
    sharedSandbox: t.shared_sandbox === true,
    sandboxId: typeof t.sandbox_id === "string" ? t.sandbox_id : null,
  };
}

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
