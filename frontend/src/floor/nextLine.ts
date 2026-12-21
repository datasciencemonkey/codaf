/**
 * The Next line (Floorplan spec §2.4): one sentence naming the single next thing, with at most
 * one action. Derived, never stored; the first rule that matches wins. Rule 10 is the first-run
 * tutorial's step (`firstRunStep.ts`, S6): earlier rules still win, so a missing sign-in or a
 * run waiting for the owner is always what the line says first.
 */
export interface NextLineInput {
  loading: boolean;
  /** The session or the runs could not be read, or the live poll is backing off. */
  unreachable: boolean;
  /** `ConnectionsView.databricks.background.state`; null until read. */
  background: "off" | "pending" | "on" | "expired" | "unavailable" | null;
  /** `ConnectionsView.github.state`; null until read. */
  github: "not_set_up" | "disconnected" | "pending" | "connected" | null;
  /** Pending approvals plus stopped runs: what waits on the owner. */
  waiting: number;
  paused: boolean;
  queued: number;
  workerOnline: boolean | null;
  /** Seconds since the worker was last seen, or null. */
  lastSeenSeconds: number | null;
  working: number;
  shipped: number;
  /** The first-run tutorial's line for its current step (rule 10); null or absent after it. */
  firstRun?: string | null;
  /** The first-run stage shows both sign-in cards inline, so rules 4 and 5 need no button. */
  firstRunInline?: boolean;
}

export type NextAction = "retry" | "sign_in" | "review" | "connect_github" | "resume";

export interface NextLine {
  text: string;
  action: { kind: NextAction; label: string } | null;
}

const line = (text: string, action: NextLine["action"] = null): NextLine => ({ text, action });

function lastSeen(seconds: number | null): string {
  if (seconds === null) return "";
  if (seconds < 60) return " Last seen just now.";
  if (seconds < 3600) return ` Last seen ${Math.floor(seconds / 60)}m ago.`;
  return ` Last seen ${Math.floor(seconds / 3600)}h ago.`;
}

export function nextLine(i: NextLineInput): NextLine {
  if (i.loading) return line("Checking what's running…");
  if (i.unreachable) return line("Can't reach PartyFact.", { kind: "retry", label: "Try again" });
  if (i.background === "expired") {
    return line("Sign in again to keep runs going.", { kind: "sign_in", label: "Sign in" });
  }
  if (i.waiting > 0) {
    const text = i.waiting === 1 ? "1 run is waiting for you." : `${i.waiting} runs are waiting for you.`;
    return line(text, { kind: "review", label: "Review" });
  }
  if (i.firstRun && i.firstRunInline && (i.github === "disconnected" || i.background === "off")) {
    return line(i.firstRun);
  }
  if (i.github === "disconnected") {
    return line("Connect GitHub so runs can open pull requests.", { kind: "connect_github", label: "Connect" });
  }
  // The worker holds queued runs until GitHub is connected (#258), and an install with no GitHub
  // client can't connect: nothing the owner can do here, so no button
  if (i.github === "not_set_up" && i.queued > 0) {
    return line("GitHub isn't set up on this install, so queued runs can't start.");
  }
  if (i.background === "off") {
    return line("Sign in with a code so runs keep going for 24 hours.", { kind: "sign_in", label: "Sign in" });
  }
  if (i.paused && i.queued > 0) return line("New runs are paused.", { kind: "resume", label: "Resume" });
  if (i.workerOnline === false) {
    return line(`Runs aren't being picked up right now.${lastSeen(i.lastSeenSeconds)}`);
  }
  if (i.working > 0) {
    return line(`${i.working} ${i.working === 1 ? "run" : "runs"} working. Nothing needed from you.`);
  }
  if (i.shipped > 0) return line("Tell the agent what to validate next.");
  return line(i.firstRun ?? "Tell the agent what to validate first.");
}
