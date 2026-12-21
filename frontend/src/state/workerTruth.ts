/**
 * What the worker's heartbeat means for a queued run, in words (#107). Pure: the hooks and
 * both UIs quote the same age buckets as the backend's `stale_heartbeat` summary.
 */

export type NoticeTone = "ok" | "warn" | "err";

export interface Notice {
  text: string;
  tone: NoticeTone;
}

/** The worker as `/api/worker/status` reports it; `online` is null until a heartbeat exists. */
export interface WorkerTruth {
  paused: boolean;
  online: boolean | null;
  heartbeatAgeSeconds: number | null;
}

export const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);

/** Same buckets as the backend's stale_heartbeat summary, so every surface quotes one age. */
export function humanizeAge(seconds: number): string {
  if (seconds < 2 * 3600) return `${Math.floor(seconds / 60)} min`;
  if (seconds < 2 * 86400) return `${Math.floor(seconds / 3600)} h`;
  return `${Math.floor(seconds / 86400)} days`;
}

function heartbeatAge(worker: WorkerTruth): string {
  return worker.heartbeatAgeSeconds === null
    ? "stale"
    : `${humanizeAge(worker.heartbeatAgeSeconds)} old`;
}

/** Why a queued run will not start yet; null while the worker should pick it up. */
export function workerHold(worker: WorkerTruth): { state: string; until: string } | null {
  if (worker.paused) {
    return { state: "the worker is paused", until: "it starts when you resume the worker" };
  }
  if (worker.online === false) {
    return {
      state: `the factory worker is offline (heartbeat ${heartbeatAge(worker)})`,
      until: "it starts when the worker is back",
    };
  }
  return null;
}

/** Sidebar Worker pill: a pause outranks a stale heartbeat; unknown liveness stays ACTIVE. */
export function workerPill(worker: WorkerTruth): {
  value: "PAUSED" | "OFFLINE" | "ACTIVE";
  tone: "ok" | "warn";
  title: string;
} {
  if (worker.paused) {
    return {
      value: "PAUSED",
      tone: "warn",
      title: "Worker paused — queued runs wait until you resume it",
    };
  }
  if (worker.online === false) {
    return {
      value: "OFFLINE",
      tone: "warn",
      title: `Factory worker heartbeat is ${heartbeatAge(worker)} — queued runs will not start`,
    };
  }
  return {
    value: "ACTIVE",
    tone: "ok",
    title:
      worker.online === true
        ? "Factory worker heartbeat is fresh"
        : "Factory worker has not reported a heartbeat yet",
  };
}

export function queuedRunNotice(queued: string, worker: WorkerTruth): Notice {
  const hold = workerHold(worker);
  return hold
    ? { text: `${queued}, but ${hold.state}; ${hold.until}.`, tone: "warn" }
    : { text: queued, tone: "ok" };
}

export function approvedTicketNotice(
  issueNumber: number,
  launch: { run_id?: string | null; run_state?: string | null; already_active?: boolean },
  worker: WorkerTruth
): Notice {
  if (!launch.run_id) return { text: `Approved #${issueNumber}`, tone: "ok" };
  const run = `Approved #${issueNumber} — run ${launch.run_id}`;
  const hold = workerHold(worker);
  if (launch.already_active) {
    const state = (launch.run_state ?? "active").replace(/_/g, " ");
    const text = `${run} is already ${state} (no duplicate launched)`;
    return hold ? { text: `${text}, but ${hold.state}.`, tone: "warn" } : { text, tone: "ok" };
  }
  return hold
    ? queuedRunNotice(`${run} queued`, worker)
    : { text: `${run} queued for the 6-check Gate`, tone: "ok" };
}

export function syncedIssuesNotice(synced: number, needsApproval: number, repo: string): string {
  return (
    `Synced ${synced} open ${plural(synced, "issue", "issues")} from ${repo} — ` +
    `${needsApproval} ${plural(needsApproval, "needs", "need")} approval`
  );
}
