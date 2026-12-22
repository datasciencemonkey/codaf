import { record, type Http, type Read, type Reply } from "./http";
import { createSecureCodeClient, type SecureCodeClient } from "./secureCode";
import type {
  AuthStatus,
  GitHubDeviceStart,
  GitHubPoll,
  GitHubStatus,
  OmnigentStatusData,
  SetupStatusData,
} from "./types";

/**
 * The owner's two sign-ins and the install readout: the Databricks session (`auth/status` and
 * the secure-code background sign-in), GitHub's device flow, and the setup/Omnigent status.
 * The contract folds these into one `ConnectionsView` (spec §7.2).
 */
export interface ConnectionsApi {
  authStatus(): Promise<Read<AuthStatus>>;
  githubStatus(): Promise<Read<GitHubStatus>>;
  startGitHubLogin(csrf: string): Promise<Reply<GitHubDeviceStart>>;
  pollGitHubLogin(flowId: string, csrf: string): Promise<Reply<GitHubPoll>>;
  logoutGitHub(csrf: string): Promise<Reply<unknown>>;
  setupStatus(): Promise<Read<SetupStatusData>>;
  omnigentStatus(): Promise<Read<OmnigentStatusData>>;
  /** The background ("secure code") Databricks sign-in: it reads `/api/me` for its own CSRF. */
  secureCode: SecureCodeClient;
}

export function parseGitHubStatus(body: unknown): GitHubStatus {
  const b = record(body) ?? {};
  return {
    login: b.authenticated ? String(b.login ?? "authenticated") : null,
    configured: typeof b.configured === "boolean" ? b.configured : null,
  };
}

export function createConnectionsApi(http: Http): ConnectionsApi {
  return {
    authStatus: () =>
      http.read("/api/auth/status", (b) => {
        const state = record(b)?.auth_state;
        return { authState: state ? String(state) : null };
      }),
    githubStatus: () => http.read("/api/github/auth/status", parseGitHubStatus),
    startGitHubLogin: (csrf) => http.write<GitHubDeviceStart>("POST", "/api/github/auth/start", csrf),
    pollGitHubLogin: (flowId, csrf) =>
      http.write<GitHubPoll>("POST", "/api/github/auth/poll", csrf, { flow_id: flowId }),
    logoutGitHub: (csrf) => http.write("POST", "/api/github/auth/logout", csrf),
    setupStatus: () => http.read("/api/setup/status", (b) => b as SetupStatusData),
    omnigentStatus: () => http.read("/api/omnigent/status", (b) => b as OmnigentStatusData),
    // Through `http.fetch`, so its cached token recovers after a restart like every write (#336)
    secureCode: createSecureCodeClient((input, init) => http.fetch(String(input), init)),
  };
}
