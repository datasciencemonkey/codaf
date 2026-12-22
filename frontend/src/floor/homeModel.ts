import type { ConnectionsSummary } from "./connectionsText";

/**
 * What Home (#271) says, from what the Floor already read (`floorModel`, `connectionsSummary`).
 * Pure. A count is a real number or absent: while the first reads are on their way it is
 * "checking", and when a read failed it is "unknown", never the last good number or a zero.
 */
export interface HomeCounts {
  state: "checking" | "ready" | "unknown";
  needsYou: number | null;
  working: number | null;
  shipped: number | null;
}

export function homeCounts({
  checking,
  unreadable,
  model,
}: {
  /** The session or a view has not been read yet. */
  checking: boolean;
  /** The Floor's own "can't reach" test: a view failed, the session failed, or the poll is backing off. */
  unreadable: boolean;
  model: { waiting: readonly unknown[]; working: readonly unknown[]; chatting?: number; shippedTotal: number };
}): HomeCounts {
  const none = { needsYou: null, working: null, shipped: null };
  if (unreadable) return { state: "unknown", ...none };
  if (checking) return { state: "checking", ...none };
  return { state: "ready", needsYou: model.waiting.length, working: model.working.length - (model.chatting ?? 0), shipped: model.shippedTotal };
}

/** Each sign-in in a word or two, as the Connections control's dots draw them. */
export function homeConnections(summary: ConnectionsSummary): { databricks: string; github: string } {
  const databricks = { on: "Signed in", off: "Not signed in", expired: "Sign in again", unknown: "Can't tell" }[
    summary.databricks
  ];
  const github = {
    connected: "Connected",
    disconnected: "Not connected",
    not_set_up: "Not set up",
    unknown: "Can't tell",
  }[summary.github];
  return { databricks, github };
}
