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
