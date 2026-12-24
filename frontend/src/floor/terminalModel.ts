import type { RunView } from "../api/types";
import { CLOSE } from "../api/runTerminal";

/**
 * Open terminal on a run (design 2026-12-23 "Edge cases", "UX"; #349): which runs have a worker
 * pane to watch, what each close from the relay means, and the plain words and next step for
 * every state. Every failure names its cause and one next step.
 */

/**
 * What the run view says about the worker's pane. `none`: no Omni worker (a headless run has no
 * TUI; its activity is already on the Floor). `waiting`: the worker is starting. `ready`: attach.
 * `gone`: its Sandbox was stopped or deleted. `closed`: the run's session is over.
 */
export type TerminalSource = "none" | "waiting" | "ready" | "gone" | "closed";

export function terminalSource(run: RunView): TerminalSource {
  const session = run.omni_session;
  if (!session) return "none";
  const box = run.sandbox;
  // The owner's reusable Sandbox outlives the attempt (#290): an open chat goes on in it
  if (box?.state === "deleted" || (box?.state === "ended" && !box.reusable)) return "gone";
  if (session.state === "ended") return "closed";
  if (session.state === "starting" || !box || box.state === "starting") return "waiting";
  return "ready";
}

export type TerminalPhase =
  | "waiting"
  | "connecting"
  | "watching"
  | "reconnecting"
  | "restarting"
  | "relaunching"
  | "exited"
  | "gone"
  | "closed"
  | "busy"
  | "signedOut"
  | "unreachable"
  | "refused"
  | "lost"
  | "paused";

/** What the owner can do next. `auto`: nothing; it happens on its own, and the words say so. */
export type NextStep = "auto" | "retry" | "results" | "rerun" | "omni" | "signIn" | "close";

export interface PhaseCopy {
  /** The panel bar's word for it. */
  word: string;
  /** The message over the screen; null while watching. */
  text: string | null;
  /** Its next steps, best first; the panel offers those it can. */
  next: readonly NextStep[];
}

export const PHASE_COPY: Record<TerminalPhase, PhaseCopy> = {
  waiting: { word: "Worker starting…", text: "Worker starting… The screen opens here on its own once the worker is up.", next: ["auto"] },
  connecting: { word: "Connecting…", text: "Connecting to the worker's screen…", next: ["auto"] },
  watching: { word: "Watching · view-only", text: null, next: [] },
  reconnecting: { word: "Reconnecting…", text: "The connection dropped. Reconnecting…", next: ["auto"] },
  restarting: { word: "Reconnecting…", text: "PartyFact restarted. Reconnecting, view-only…", next: ["auto"] },
  relaunching: { word: "Reattaching…", text: "The worker is restarting. Reattaching with a fresh screen…", next: ["auto"] },
  exited: {
    word: "Claude exited",
    text: "Claude exited in this Sandbox. Message the worker to resume it; the screen comes back here on its own.",
    next: ["auto", "omni"],
  },
  gone: { word: "Sandbox gone", text: "Sandbox gone: it was stopped or deleted, so there is no screen left to watch.", next: ["results", "rerun"] },
  closed: { word: "Run closed", text: "This run is closed, so its worker's screen is gone.", next: ["results"] },
  busy: { word: "Not watching", text: "Three viewers are already watching this run. Close one of them, then try again.", next: ["retry"] },
  signedOut: { word: "Signed out", text: "Watching needs your Databricks sign-in, and it has ended.", next: ["signIn"] },
  unreachable: { word: "Can't attach", text: "Omni isn't answering, so the worker's screen can't be reached right now.", next: ["retry", "omni"] },
  refused: { word: "Off", text: "Open terminal is off for this app.", next: ["omni"] },
  lost: { word: "Not watching", text: "Couldn't reach the worker's screen.", next: ["retry"] },
  paused: { word: "Paused", text: "Stopped watching while this tab was hidden. It picks up again when you come back.", next: ["retry"] },
};

/** The phase's next steps the panel can offer now; closing the panel when it can offer none. */
export function nextSteps(phase: TerminalPhase, available: ReadonlySet<NextStep>): NextStep[] {
  const offered = PHASE_COPY[phase].next.filter((s) => s === "auto" || s === "retry" || available.has(s));
  return offered.length > 0 ? offered : ["close"];
}

/**
 * After the relay closed the socket: the phase it means, and whether to reconnect. `phase` null:
 * stay as it was (the OBO token's expiry reconnects silently).
 */
export function afterClose(code: number): { phase: TerminalPhase | null; retry: "now" | "later" | "no" } {
  switch (code) {
    case CLOSE.expired:
      return { phase: null, retry: "now" };
    case CLOSE.restart:
      return { phase: "restarting", retry: "later" };
    case CLOSE.normal:
      return { phase: "lost", retry: "no" };
    case CLOSE.refused:
      return { phase: "refused", retry: "no" };
    case CLOSE.sandboxGone:
      return { phase: "gone", retry: "no" };
    case CLOSE.runClosed:
      return { phase: "closed", retry: "no" };
    case CLOSE.busy:
      return { phase: "busy", retry: "no" };
    case CLOSE.unreachable:
      return { phase: "unreachable", retry: "no" };
    default:
      return { phase: "reconnecting", retry: "later" };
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
