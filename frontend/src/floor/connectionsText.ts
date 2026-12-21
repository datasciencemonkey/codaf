import type { SecureCodeStatus } from "../api/secureCode";

/**
 * The two sign-ins in a word each (spec §2.6, §6.5). The Connections control is the only place
 * auth status appears on the Floor; it names something only when the owner must act.
 */
export type DatabricksDot = "on" | "off" | "expired" | "unknown";
export type GitHubDot = "connected" | "disconnected" | "not_set_up";

export interface ConnectionsSummary {
  databricks: DatabricksDot;
  github: GitHubDot;
  /** The one thing needed, or null when both are fine. */
  need: string | null;
  /** The control's accessible name. */
  label: string;
}

export function connectionsSummary({
  secureCode,
  githubLogin,
  githubConfigured,
}: {
  secureCode: SecureCodeStatus | null;
  githubLogin: string | null;
  githubConfigured: boolean;
}): ConnectionsSummary {
  const state = secureCode?.state;
  const databricks: DatabricksDot =
    state === "signed_in" ? "on" : state === "sign_in_again" ? "expired" : state === "signed_out" ? "off" : "unknown";
  const github: GitHubDot = githubLogin ? "connected" : githubConfigured ? "disconnected" : "not_set_up";
  const need =
    databricks === "expired"
      ? "Sign in again"
      : github === "disconnected"
        ? "Connect GitHub"
        : databricks === "off"
          ? "Sign in with a code"
          : null;
  const dbWord = { on: "signed in", off: "not signed in", expired: "sign-in ended", unknown: "checking" }[databricks];
  const ghWord = { connected: "connected", disconnected: "not connected", not_set_up: "not set up" }[github];
  return { databricks, github, need, label: `Connections: Databricks ${dbWord}, GitHub ${ghWord}` };
}
