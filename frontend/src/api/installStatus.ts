import { liveTransport } from "./http";

/**
 * The install half of Launch's "This install" readout (design spec §7.3, #163): Sandboxes, the
 * injection judge and tracing, read from `GET /api/setup/status`.
 *
 * Each field is parsed on its own. A field the backend did not report, or sent in a shape this
 * page does not know, becomes null and its row is left out (§11: never show a state the backend
 * did not confirm).
 */

export type SandboxesState = "reachable" | "unreachable" | "needs_sign_in";

export interface InstallStatus {
  sandboxes: { state: SandboxesState; error: string | null } | null;
  /** `warehouseId` null: the worker discovers a serverless PRO warehouse inside the Sandbox. */
  judge: { warehouseId: string | null; block: number; flag: number } | null;
  tracing: { state: "unknown" } | null;
}

const SANDBOX_STATES: ReadonlySet<string> = new Set(["reachable", "unreachable", "needs_sign_in"]);

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : null;
}

function asSandboxes(value: unknown): InstallStatus["sandboxes"] {
  const v = record(value);
  if (!v || typeof v.state !== "string" || !SANDBOX_STATES.has(v.state)) return null;
  return { state: v.state as SandboxesState, error: typeof v.error === "string" ? v.error : null };
}

function asJudge(value: unknown): InstallStatus["judge"] {
  const v = record(value);
  if (!v || typeof v.block_threshold !== "number" || typeof v.flag_threshold !== "number") return null;
  if (v.warehouse_id !== null && typeof v.warehouse_id !== "string") return null;
  return { warehouseId: v.warehouse_id, block: v.block_threshold, flag: v.flag_threshold };
}

function asTracing(value: unknown): InstallStatus["tracing"] {
  return record(value)?.state === "unknown" ? { state: "unknown" } : null;
}

/** The install status, or null when it could not be read at all. */
export async function fetchInstallStatus(
  fetchImpl: typeof fetch = (i, o) => liveTransport.fetch(String(i), o)
): Promise<InstallStatus | null> {
  try {
    const res = await fetchImpl("/api/setup/status");
    if (!res.ok) return null;
    const body = record(await res.json());
    if (!body) return null;
    return {
      sandboxes: asSandboxes(body.sandboxes),
      judge: asJudge(body.injection_judge),
      tracing: asTracing(body.unified_tracing),
    };
  } catch {
    return null;
  }
}

function sandboxesText(s: NonNullable<InstallStatus["sandboxes"]>): string {
  if (s.state === "reachable") return "Reachable";
  if (s.state === "needs_sign_in") return "Checked after the secure-code sign-in";
  if (!s.error) return "Not reachable";
  return `Not reachable (${s.error === "TimeoutError" ? "timed out" : s.error})`;
}

/** §7.3's last three rows, in its order. */
export function installRows(status: InstallStatus | null): [string, string][] {
  if (!status) return [];
  const rows: [string, string][] = [];
  if (status.sandboxes) rows.push(["Sandboxes", sandboxesText(status.sandboxes)]);
  if (status.judge) {
    const { warehouseId, block, flag } = status.judge;
    const warehouse = warehouseId ? `Configured warehouse ${warehouseId}` : "Warehouse auto-discovered in the Sandbox";
    rows.push(["Injection judge", `${warehouse} · blocks ≥ ${block}, flags ${flag}–${block}`]);
  }
  if (status.tracing) rows.push(["Tracing", "Unknown: not checked by this app"]);
  return rows;
}
