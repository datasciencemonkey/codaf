import { useCallback, useEffect, useRef, useState } from "react";
import type { ConnectionsView, DeviceFlowView } from "../api/views";
import {
  EMPTY_CODE,
  EXPIRED_NOTE,
  formatRenewsUntil,
  githubPollProblem,
  githubStartProblem,
  secureCodeProblem,
  spellCode,
} from "../floor/connectionsText";
import type { Session } from "./useSession";
import type { ViewState } from "./useView";

/**
 * Both device-code sign-ins as the owner lives them (Floorplan spec §2.6, S3 #211): the
 * Databricks background ("secure code") sign-in and GitHub, side by side.
 *
 * - **Writes** go through the existing modules: `api.connections.secureCode` and the GitHub
 *   device-flow routes. The device code never reaches the page; a flow is an opaque id, the user
 *   code, the verification URL and an expiry.
 * - **Flows** are the ones this page started, else one `ConnectionsView` reports (a reload in the
 *   middle of a sign-in), unless the owner cancelled it or it ended.
 * - **GitHub** is polled on GitHub's own interval (plus 5 s on `slow_down`). Coming back to the tab
 *   polls at once if the interval has passed, so approving on GitHub shows here without waiting
 *   out a throttled background timer. A blip (network, 429, 5xx) keeps polling until the expiry.
 * - **Success** shows from the reply itself, then only the Connections view is read again (not
 *   every view), so nothing slower holds up the reveal. A start or a poll that finds GitHub
 *   already connected (409 "already connected", 400 "already authenticated") is success too.
 * - **Expiry** ends a flow at its `expires_at` with "That sign-in expired. Start again."
 * - **Paused** (the validation view, #378), a flow keeps its place and nothing is asked or timed.
 */

type Background = ConnectionsView["databricks"]["background"];

interface Side<Busy> {
  /** The flow the owner is in, or null. */
  flow: DeviceFlowView | null;
  /** The request in flight, or null. */
  busy: Busy | null;
  /** The last problem in plain words, or null. */
  error: string | null;
  /** The problem ended the flow: the owner starts again. */
  restart: boolean;
}

export interface DatabricksSide extends Side<"start" | "confirm" | "sign_out"> {
  background: Background;
}

export interface GitHubSide extends Side<"start" | "disconnect"> {
  state: ConnectionsView["github"]["state"];
  login: string | null;
}

export interface ConnectionFlows {
  /** Null until the Connections view is first read. */
  databricks: DatabricksSide | null;
  github: GitHubSide | null;
  /** The latest code or connection worth reading out (a polite live region shows it). Errors
   *  are not here: the card shows them with `role="alert"`. */
  announcement: string;
  startDatabricks(): void;
  confirmDatabricks(code: string): void;
  cancelDatabricks(): void;
  signOutDatabricks(): void;
  startGitHub(): void;
  cancelGitHub(): void;
  disconnectGitHub(): void;
}

interface Local<Busy, Revealed> extends Side<Busy> {
  /** Success from the reply, shown until the Connections view is read again. */
  revealed: Revealed | null;
}

type DatabricksLocal = Local<DatabricksSide["busy"] & string, { expiresAt: string | null }>;
type GitHubLocal = Local<GitHubSide["busy"] & string, { login: string | null }>;

const IDLE = { flow: null, busy: null, error: null, restart: false, revealed: null } as const;

/** GitHub's default poll interval and the backends' default code lifetimes, in seconds. */
const GITHUB_INTERVAL = 5;
const GITHUB_TTL = 900;
const SECURE_CODE_TTL = 600;

const isoIn = (seconds: number) => new Date(Date.now() + seconds * 1000).toISOString();
const expired = (flow: DeviceFlowView) => Date.parse(flow.expires_at) <= Date.now();
/** A poll that failed on the way (network, rate limit, upstream): try again on the next beat. */
const transient = (status: number) => status === 0 || status === 429 || status >= 500;

export function useConnectionFlows(session: Session, connections: ViewState<ConnectionsView>, { paused = false }: { paused?: boolean } = {}): ConnectionFlows {
  const { api, csrfToken } = session;
  const view = connections.view;
  const [db, setDb] = useState<DatabricksLocal>(IDLE);
  const [gh, setGh] = useState<GitHubLocal>(IDLE);
  const [announcement, setAnnouncement] = useState("");
  // View flows the owner cancelled, or that ended here: never shown again
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(() => new Set());
  const dismiss = useCallback((flowId: string) => setDismissed((s) => new Set(s).add(flowId)), []);
  // A reply that arrives after a newer action (cancel, start again) is dropped
  const dbGen = useRef(0);
  const ghGen = useRef(0);
  // GitHub's interval (it grows on slow_down) and when it was last asked, across effect runs
  const ghInterval = useRef(GITHUB_INTERVAL);
  const ghLastAsked = useRef(0);

  const adopt = (local: DeviceFlowView | null, fromView: DeviceFlowView | null | undefined) =>
    local ?? (fromView && !dismissed.has(fromView.flow_id) && !expired(fromView) ? fromView : null);
  const dbFlow = db.revealed ? null : adopt(db.flow, view?.databricks.flow);
  const ghFlow = gh.revealed ? null : adopt(gh.flow, view?.github.flow);

  /** Read the Connections view again and commit it in the same tick as `then`. */
  const slice = connections.slice;
  const reread = useCallback(
    async (then: () => void) => {
      const commit = await slice.load();
      commit();
      then();
    },
    [slice]
  );

  const endFlow = useCallback(
    (side: "databricks" | "github", flowId: string, error: string | null) => {
      dismiss(flowId);
      const ended = { flow: null, busy: null, error, restart: error !== null };
      if (side === "databricks") {
        dbGen.current += 1;
        setDb((s) => ({ ...s, ...ended }));
      } else {
        ghGen.current += 1;
        setGh((s) => ({ ...s, ...ended }));
      }
      // The view may be behind what really happened (a reply that was dropped): read it again
      if (error !== null) void reread(() => {});
    },
    [dismiss, reread]
  );

  // --- GitHub -------------------------------------------------------------------------------

  const connectedGitHub = useCallback(
    (flowId: string | null, login: string | null) => {
      if (flowId) dismiss(flowId);
      ghGen.current += 1;
      setGh({ ...IDLE, revealed: { login } });
      setAnnouncement(`GitHub connected${login ? ` as ${login}` : ""}.`);
      void reread(() => setGh((s) => ({ ...s, revealed: null })));
    },
    [dismiss, reread]
  );

  // Any step the contract allows: a GitHub flow only ever waits on the owner approving
  const pollingId = ghFlow?.flow_id ?? null;
  useEffect(() => {
    if (!pollingId || !csrfToken || paused) return;
    let stopped = false;
    let inFlight = false;
    let timer: number | undefined;
    if (!ghLastAsked.current) ghLastAsked.current = Date.now();
    const schedule = (ms: number) => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => void poll(), Math.max(0, ms));
    };
    const poll = async () => {
      if (stopped || inFlight) return;
      inFlight = true;
      ghLastAsked.current = Date.now();
      const reply = await api.connections.pollGitHubLogin(pollingId, csrfToken).catch(() => null);
      inFlight = false;
      if (stopped) return;
      if (reply === null || (!reply.ok && transient(reply.status))) return schedule(ghInterval.current * 1000);
      // The vault already holds a token (a lost "authenticated" reply, or another tab): connected
      if (!reply.ok && /already authenticated/i.test(reply.error)) return connectedGitHub(pollingId, null);
      if (!reply.ok) return endFlow("github", pollingId, githubPollProblem(reply.error));
      const p = reply.data ?? {};
      if (p.status === "authenticated") return connectedGitHub(pollingId, p.login ?? null);
      if (p.status === "pending") {
        if (p.error === "slow_down") ghInterval.current += 5;
        return schedule(ghInterval.current * 1000);
      }
      endFlow("github", pollingId, githubPollProblem(p.error ?? ""));
    };
    // Back on the tab: check now if GitHub allows it, rather than when a throttled timer fires
    const onReturn = () => {
      if (document.visibilityState !== "visible" || inFlight) return;
      if (Date.now() - ghLastAsked.current >= ghInterval.current * 1000) void poll();
    };
    schedule(ghInterval.current * 1000 - (Date.now() - ghLastAsked.current));
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("focus", onReturn);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onReturn);
      window.removeEventListener("focus", onReturn);
    };
  }, [pollingId, csrfToken, paused, api, connectedGitHub, endFlow]);

  const startGitHub = useCallback(() => {
    if (!csrfToken || gh.busy || ghFlow) return;
    const gen = ++ghGen.current;
    setGh({ ...IDLE, busy: "start" });
    void api.connections
      .startGitHubLogin(csrfToken)
      .catch(() => ({ ok: false as const, status: 0, error: "" }))
      .then((reply) => {
        if (gen !== ghGen.current) return;
        // 409: the vault already holds a token (connected in another tab, or this view is stale)
        if (!reply.ok && reply.status === 409) return connectedGitHub(null, null);
        if (!reply.ok || !reply.data) {
          setGh({ ...IDLE, error: githubStartProblem(reply.ok ? 0 : reply.status) });
          return;
        }
        const d = reply.data;
        ghInterval.current = Math.max(1, Number(d.interval ?? GITHUB_INTERVAL));
        ghLastAsked.current = Date.now();
        setGh({
          ...IDLE,
          flow: {
            flow_id: d.flow_id,
            user_code: d.user_code,
            verification_uri: d.verification_uri,
            expires_at: isoIn(d.expires_in ?? GITHUB_TTL),
            step: "waiting",
            error: null,
          },
        });
        setAnnouncement(`GitHub code ${spellCode(d.user_code)}. Copy it, then open GitHub.`);
      });
  }, [api, csrfToken, gh.busy, ghFlow, connectedGitHub]);

  const cancelGitHub = useCallback(() => {
    if (ghFlow) dismiss(ghFlow.flow_id);
    ghGen.current += 1;
    setGh(IDLE);
  }, [dismiss, ghFlow]);

  const disconnectGitHub = useCallback(() => {
    if (!csrfToken || gh.busy) return;
    const gen = ++ghGen.current;
    setGh({ ...IDLE, busy: "disconnect" });
    void api.connections
      .logoutGitHub(csrfToken)
      .catch(() => ({ ok: false as const, status: 0, error: "" }))
      .then((reply) => {
        if (gen !== ghGen.current) return;
        if (!reply.ok) {
          setGh({ ...IDLE, error: "Couldn't disconnect GitHub. Try again." });
          return;
        }
        void reread(() => setGh((s) => (s.busy === "disconnect" ? IDLE : s)));
      });
  }, [api, csrfToken, gh.busy, reread]);

  // --- Databricks ---------------------------------------------------------------------------

  const secure = api.connections.secureCode;

  const startDatabricks = useCallback(() => {
    if (db.busy || dbFlow) return;
    const gen = ++dbGen.current;
    setDb({ ...IDLE, busy: "start" });
    void secure.start().then((result) => {
      if (gen !== dbGen.current) return;
      if (!result.ok) {
        setDb({ ...IDLE, error: secureCodeProblem(result.error) });
        return;
      }
      const f = result.value;
      setDb({
        ...IDLE,
        flow: {
          flow_id: f.flowId,
          user_code: f.userCode,
          verification_uri: f.verificationUri,
          expires_at: isoIn(f.expiresIn ?? SECURE_CODE_TTL),
          step: "enter_confirmation",
          error: null,
        },
      });
      setAnnouncement(`Databricks code ${spellCode(f.userCode)}. Copy it, then open Databricks.`);
    });
  }, [secure, db.busy, dbFlow]);

  const confirmDatabricks = useCallback(
    (code: string) => {
      if (!dbFlow || db.busy) return;
      if (!code.trim()) {
        // Nothing is sent and no try is used
        setDb((s) => ({ ...s, error: EMPTY_CODE }));
        return;
      }
      const flowId = dbFlow.flow_id;
      const gen = ++dbGen.current;
      setDb((s) => ({ ...s, flow: dbFlow, busy: "confirm", error: null }));
      void secure.confirm(flowId, code).then((result) => {
        if (gen !== dbGen.current) return;
        if (!result.ok) {
          if (result.error.restart) return endFlow("databricks", flowId, secureCodeProblem(result.error));
          setDb((s) => ({ ...s, busy: null, error: secureCodeProblem(result.error) }));
          return;
        }
        dismiss(flowId);
        const until = result.value.state === "signed_in" ? result.value.renewsUntil : null;
        const expiresAt = until === null ? null : new Date(until * 1000).toISOString();
        setDb({ ...IDLE, revealed: { expiresAt } });
        setAnnouncement(
          until === null
            ? "Signed in."
            : `Signed in. Runs keep going until ${formatRenewsUntil(until, new Date())}.`
        );
        void reread(() => setDb((s) => ({ ...s, revealed: null })));
      });
    },
    [secure, dbFlow, db.busy, dismiss, endFlow, reread]
  );

  const cancelDatabricks = useCallback(() => {
    if (dbFlow) dismiss(dbFlow.flow_id);
    dbGen.current += 1;
    setDb(IDLE);
  }, [dismiss, dbFlow]);

  const signOutDatabricks = useCallback(() => {
    if (db.busy) return;
    const gen = ++dbGen.current;
    setDb({ ...IDLE, busy: "sign_out" });
    void secure.signOut().then((result) => {
      if (gen !== dbGen.current) return;
      if (!result.ok) {
        setDb({ ...IDLE, error: result.error.message });
        return;
      }
      void reread(() => setDb((s) => (s.busy === "sign_out" ? IDLE : s)));
    });
  }, [secure, db.busy, reread]);

  // --- Expiry: a code ends at its expires_at, even when nothing else moves -------------------

  const dbExpiry = dbFlow ? `${dbFlow.flow_id}@${dbFlow.expires_at}` : null;
  const ghExpiry = ghFlow ? `${ghFlow.flow_id}@${ghFlow.expires_at}` : null;
  useEffect(() => {
    if (!dbExpiry || paused) return;
    const [flowId, at] = dbExpiry.split("@");
    const timer = window.setTimeout(() => endFlow("databricks", flowId, EXPIRED_NOTE), Date.parse(at) - Date.now());
    return () => window.clearTimeout(timer);
  }, [dbExpiry, paused, endFlow]);
  useEffect(() => {
    if (!ghExpiry || paused) return;
    const [flowId, at] = ghExpiry.split("@");
    const timer = window.setTimeout(() => endFlow("github", flowId, EXPIRED_NOTE), Date.parse(at) - Date.now());
    return () => window.clearTimeout(timer);
  }, [ghExpiry, paused, endFlow]);

  // --- What the owner sees ------------------------------------------------------------------

  const withError = (flow: DeviceFlowView | null, error: string | null) => error ?? flow?.error ?? null;
  const databricks: DatabricksSide | null = view && {
    background: db.revealed
      ? { state: "on", expires_at: db.revealed.expiresAt, unavailable_reason: null }
      : view.databricks.background,
    flow: dbFlow,
    busy: db.busy,
    error: withError(dbFlow, db.error),
    restart: db.restart,
  };
  const github: GitHubSide | null = view && {
    state: gh.revealed
      ? "connected"
      : ghFlow
        ? "pending"
        : view.github.state === "pending"
          ? "disconnected"
          : view.github.state,
    login: gh.revealed ? gh.revealed.login : view.github.login,
    flow: ghFlow,
    busy: gh.busy,
    error: withError(ghFlow, gh.error),
    restart: gh.restart,
  };

  return {
    databricks,
    github,
    announcement,
    startDatabricks,
    confirmDatabricks,
    cancelDatabricks,
    signOutDatabricks,
    startGitHub,
    cancelGitHub,
    disconnectGitHub,
  };
}
