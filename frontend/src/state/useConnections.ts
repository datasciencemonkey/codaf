import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SecureCodeStatus } from "../api/secureCode";
import type { GitHubDeviceFlowState, OmnigentStatusData, SetupStatusData } from "../api/types";
import type { LiveSlice, Session } from "./useSession";

/**
 * The owner's two sign-ins (#201): the Databricks session and its background ("secure code")
 * sign-in, and GitHub with its device flow; plus the install readout the Settings view shows.
 */
export interface ConnectionsState {
  /** `/api/auth/status`: "LOADING" until read, e.g. "RUNNING" or "INTERACTIVE_OBO_ONLY". */
  authState: string;
  /** The GitHub login ("authenticated" when the backend named none), or null. */
  githubLogin: string | null;
  githubConfigured: boolean;
  githubFlow: GitHubDeviceFlowState | null;
  /** Why a GitHub-backed action cannot run yet, or null when GitHub is ready. */
  githubBlockedReason: string | null;
  setupStatus: SetupStatusData | null;
  omnigentStatus: OmnigentStatusData | null;
  /** The background sign-in; null until read, and always null unless `withSecureCode`. */
  secureCode: SecureCodeStatus | null;
  startGitHubLogin(): Promise<void>;
  cancelGitHubLogin(): void;
  logoutGitHub(): Promise<void>;
  slice: LiveSlice;
}

export function useConnections(
  session: Session,
  {
    initialAuthState,
    initialGithubLogin = null,
    withSecureCode = false,
  }: {
    initialAuthState?: string;
    initialGithubLogin?: string | null;
    /**
     * Also read the background sign-in on every refresh. The Floor's Connections control
     * shows it; the workstation leaves it to its own header control (`SecureCodeSignIn`).
     */
    withSecureCode?: boolean;
  } = {}
): ConnectionsState {
  const { api, live, csrfToken, notify, refreshAll } = session;
  const [authState, setAuthState] = useState<string>(
    initialAuthState ?? (live ? "LOADING" : "RUNNING")
  );
  const [githubLogin, setGithubLogin] = useState<string | null>(initialGithubLogin);
  const [githubConfigured, setGithubConfigured] = useState(true);
  const [githubFlow, setGithubFlow] = useState<GitHubDeviceFlowState | null>(null);
  const [setupStatus, setSetupStatus] = useState<SetupStatusData | null>(null);
  const [omnigentStatus, setOmnigentStatus] = useState<OmnigentStatusData | null>(null);
  const [secureCode, setSecureCode] = useState<SecureCodeStatus | null>(null);
  const pollTimer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (pollTimer.current !== null) window.clearTimeout(pollTimer.current);
    },
    []
  );

  const slice = useMemo<LiveSlice>(
    () => ({
      async load() {
        const c = api.connections;
        const [auth, gh, setup, omni, sc] = await Promise.allSettled([
          c.authStatus(),
          c.githubStatus(),
          c.setupStatus(),
          c.omnigentStatus(),
          withSecureCode ? c.secureCode.status() : Promise.resolve(null),
        ]);
        const data = <T,>(r: PromiseSettledResult<{ data: T | null }>) =>
          r.status === "fulfilled" ? r.value.data : null;
        return () => {
          const a = data(auth);
          if (a?.authState) setAuthState(a.authState);
          const g = data(gh);
          if (g) {
            setGithubLogin(g.login);
            if (g.configured !== null) setGithubConfigured(g.configured);
          }
          const s = data(setup);
          if (s) setSetupStatus(s);
          const o = data(omni);
          if (o) setOmnigentStatus(o);
          if (withSecureCode && sc.status === "fulfilled" && sc.value) setSecureCode(sc.value);
        };
      },
    }),
    [api, withSecureCode]
  );

  const cancelGitHubLogin = useCallback(() => {
    if (pollTimer.current !== null) {
      window.clearTimeout(pollTimer.current);
      pollTimer.current = null;
    }
    setGithubFlow(null);
  }, []);

  const startGitHubLogin = useCallback(async () => {
    if (!live || !csrfToken) return;
    cancelGitHubLogin();
    const reply = await api.connections.startGitHubLogin(csrfToken);
    if (!reply.ok) {
      notify(reply.error, "err");
      return;
    }
    const data = reply.data;
    if (!data) return;
    const baseInterval = Math.max(2, Number(data.interval ?? 5));
    setGithubFlow({
      flow_id: data.flow_id,
      user_code: data.user_code,
      verification_uri: data.verification_uri || "https://github.com/login/device",
      interval: baseInterval,
      polling: true,
      error: null,
    });
    const failFlow = (error: string) =>
      setGithubFlow((prev) =>
        prev && prev.flow_id === data.flow_id ? { ...prev, polling: false, error } : prev
      );

    const pollOnce = async (delaySec: number) => {
      try {
        const poll = await api.connections.pollGitHubLogin(data.flow_id, csrfToken);
        if (!poll.ok) {
          failFlow(poll.error);
          return;
        }
        const p = poll.data ?? {};
        if (p.status === "authenticated") {
          setGithubFlow(null);
          notify(`Signed in to GitHub${p.login ? ` as ${p.login}` : ""}`);
          await refreshAll();
          return;
        }
        if (p.status === "pending") {
          const nextDelay = p.error === "slow_down" ? delaySec + 5 : delaySec;
          pollTimer.current = window.setTimeout(() => void pollOnce(nextDelay), nextDelay * 1000);
          return;
        }
        failFlow(p.error ?? "GitHub authorization did not complete.");
      } catch (err) {
        failFlow(err instanceof Error ? err.message : "Polling failed");
      }
    };

    pollTimer.current = window.setTimeout(() => void pollOnce(baseInterval), baseInterval * 1000);
  }, [live, csrfToken, api, notify, refreshAll, cancelGitHubLogin]);

  const logoutGitHub = useCallback(async () => {
    if (!live || !csrfToken) return;
    const reply = await api.connections.logoutGitHub(csrfToken);
    if (reply.ok) {
      notify("Cleared in-memory GitHub session");
      await refreshAll();
    } else {
      notify(reply.error, "err");
    }
  }, [live, csrfToken, api, notify, refreshAll]);

  const githubBlockedReason = !githubConfigured
    ? "GitHub sign-in is not configured yet — see Settings to set it up"
    : !githubLogin
      ? "Connect GitHub in Settings to sync issues"
      : null;

  return {
    authState,
    githubLogin,
    githubConfigured,
    githubFlow,
    githubBlockedReason,
    setupStatus,
    omnigentStatus,
    secureCode,
    startGitHubLogin,
    cancelGitHubLogin,
    logoutGitHub,
    slice,
  };
}
