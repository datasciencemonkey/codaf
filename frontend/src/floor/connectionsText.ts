import type { ConnectionsView } from "../api/types";

/**
 * The two sign-ins in a word each (spec §2.6, §6.5), from `ConnectionsView`. The Connections
 * control is the only place auth status appears; it names something only when the owner must
 * act, and it never claims a state it cannot know (unreachable or unread is "unknown").
 */
export type DatabricksDot = "on" | "off" | "expired" | "unknown";
export type GitHubDot = "connected" | "disconnected" | "not_set_up" | "unknown";

export interface ConnectionsSummary {
  /** The background ("secure code") sign-in that keeps runs going. */
  databricks: DatabricksDot;
  github: GitHubDot;
  /** The one thing needed, or null. */
  need: string | null;
  /** The control's accessible name. */
  label: string;
}

export function connectionsSummary(
  view: ConnectionsView | null,
  { unreachable = false }: { unreachable?: boolean } = {}
): ConnectionsSummary {
  const known = view !== null && !unreachable;
  const bg = view?.databricks.background.state;
  const databricks: DatabricksDot = !known
    ? "unknown"
    : bg === "on"
      ? "on"
      : bg === "expired"
        ? "expired"
        : bg === "off" || bg === "pending"
          ? "off"
          : "unknown";
  const gh = view?.github.state;
  const github: GitHubDot = !known
    ? "unknown"
    : gh === "connected"
      ? "connected"
      : gh === "not_set_up"
        ? "not_set_up"
        : "disconnected";
  const need =
    databricks === "expired"
      ? "Sign in again"
      : github === "disconnected"
        ? "Connect GitHub"
        : databricks === "off"
          ? "Sign in with a code"
          : null;
  const dbWord = { on: "on", off: "off", expired: "ended", unknown: "unknown" }[databricks];
  const ghWord = { connected: "connected", disconnected: "not connected", not_set_up: "not set up", unknown: "unknown" }[
    github
  ];
  return { databricks, github, need, label: `Connections: Databricks background sign-in ${dbWord}, GitHub ${ghWord}` };
}

/** A device flow that is gone reads the same to the owner, whatever ended it (spec §6.5). */
export const EXPIRED_NOTE = "That sign-in expired. Start again.";

/** Why connecting GitHub couldn't start, from the start reply's HTTP status, in plain words. */
export function githubStartProblem(status: number): string {
  if (status === 503) return "GitHub isn't set up on this install. Ask whoever installed PartyFact.";
  if (status === 429) return "GitHub is busy right now. Try again in a minute.";
  if (status === 401 || status === 403) return "PartyFact didn't accept this request from the page. Reload it and try again.";
  if (status === 0 || status >= 500) return "Couldn't reach GitHub. Try again.";
  return "Couldn't start connecting to GitHub. Try again.";
}

/** A poll answer that ends the GitHub flow (the vault's detail or GitHub's error code), in plain words. */
export function githubPollProblem(detail: string): string {
  if (/access_denied/.test(detail)) return "You declined on GitHub. Start again to connect.";
  if (/expired|unknown/i.test(detail)) return EXPIRED_NOTE;
  return "GitHub didn't finish connecting. Start again.";
}

/** The secure-code service's copy for an empty confirmation code (the page checks first). */
export const EMPTY_CODE = "Enter the confirmation code.";

/** Backend codes for a secure-code flow that is gone. Other failures keep their own fixed copy. */
const GONE: ReadonlySet<string> = new Set(["flow_expired", "unknown_flow", "invalid_device_code"]);

/** A failed secure-code step (`api/secureCode.ts` failure), in plain words. */
export function secureCodeProblem(error: { code: string; message: string; triesLeft: number | null }): string {
  if (error.code === "not_enabled") {
    return "Signing in with a code isn't turned on for this workspace. Ask your admin.";
  }
  if (GONE.has(error.code)) return EXPIRED_NOTE;
  // The backend's own copy for an empty code also carries tries_left; it used none
  const wrongCode = error.code === "invalid_confirmation_code" && error.message !== EMPTY_CODE;
  if (wrongCode && error.triesLeft !== null && error.triesLeft > 0) {
    const n = error.triesLeft;
    return `That code didn't match. ${n} ${n === 1 ? "try" : "tries"} left.`;
  }
  return error.message;
}

/** The local wall-clock time of an ISO timestamp, "14:32". */
export function formatClock(iso: string): string {
  const at = new Date(iso);
  return `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`;
}

/** A code read out one character at a time, so a screen reader spells it. */
export function spellCode(code: string): string {
  return code.split("").join(" ");
}


const pad2 = (n: number) => (n < 10 ? `0${n}` : String(n));
const dayKey = (d: Date) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;

/** "14:05 today", "14:05 tomorrow" or "14:05 on Dec 21" (owner's local time). */
export function formatRenewsUntil(epochSeconds: number, now: Date): string {
  const at = new Date(epochSeconds * 1000);
  const time = `${pad2(at.getHours())}:${pad2(at.getMinutes())}`;
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  if (dayKey(at) === dayKey(now)) return `${time} today`;
  if (dayKey(at) === dayKey(tomorrow)) return `${time} tomorrow`;
  const month = at.toLocaleString("en-US", { month: "short" });
  return `${time} on ${month} ${at.getDate()}`;
}
