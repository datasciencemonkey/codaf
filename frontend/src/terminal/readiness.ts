/**
 * One truthful Browser Terminal readiness vocabulary (#126), shared by the terminal bar's pill
 * and the topology's Unity Gateway node so the two can never disagree. No DOM, no xterm.
 */

export type UgPhase =
  | "idle"
  | "provisioning"
  | "awaiting_bearer"
  | "awaiting_session"
  | "paused_auth"
  | "ready"
  | "error"
  | "disabled";

export interface PhaseInput {
  phase?: UgPhase;
  installing?: boolean;
  last_error?: string | null;
  installed?: boolean;
  configured?: boolean;
}

export function derivePhase(status: PhaseInput | null, settingUp: boolean): UgPhase {
  if (status?.phase === "disabled") return "disabled";
  if (settingUp || status?.installing) return "provisioning";
  if (status?.phase) return status.phase;
  if (status?.last_error) return "error";
  if (status?.installed && status?.configured) return "ready";
  return "idle";
}

export const PAUSED_LABEL = "Paused · Sign in again";
export const WAITING_LABEL = "Waiting for your session";

export function readinessLabel(phase: UgPhase, modelLocation = "system.ai"): string {
  switch (phase) {
    case "provisioning":
    case "awaiting_bearer":
      return "Setting up coding agents…";
    case "ready":
      return `Ready · ${modelLocation}`;
    case "awaiting_session":
      return WAITING_LABEL;
    case "paused_auth":
      return PAUSED_LABEL;
    case "error":
      return "Setup needs attention";
    case "disabled":
      return "Terminal off";
    default:
      return "Coding agents not set up";
  }
}

/**
 * How often the SPA re-reads `/api/terminal/ug/status`: briskly while something is moving,
 * every 60 s while ready (so a lapsed session stops reading Ready), never when nothing can change.
 */
export function statusPollMs(phase: UgPhase, knobState: string | null): number {
  if (phase === "provisioning" || knobState === "enabling") return 3000;
  if (phase === "awaiting_bearer" || phase === "awaiting_session") return 15000;
  if (phase === "ready" || phase === "paused_auth" || knobState === "active") return 60000;
  return 0;
}
