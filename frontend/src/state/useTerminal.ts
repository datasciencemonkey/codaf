import { useCallback, useEffect, useMemo, useState } from "react";
import type { TerminalTab, UgTerminalStatus } from "../api/types";
import { derivePhase, statusPollMs, type UgPhase } from "../terminal/readiness";
import type { LiveSlice, Session } from "./useSession";

/**
 * The Browser Terminal's wiring (off by default). The Floor never mounts the terminal (spec
 * §3.4, D2); this is the workstation's wiring, unchanged, so S9 can move it to `TerminalHost`.
 */
export interface TerminalState {
  tabs: TerminalTab[];
  maxSessions: number;
  ugStatus: UgTerminalStatus | null;
  ugSettingUp: boolean;
  /** Null until the first status read: unknown, never a guess. */
  phase: UgPhase | null;
  /** The app runs with the terminal turned off (#128). */
  off: boolean;
  refreshSessions(): Promise<void>;
  createSession(sshCommand?: string): Promise<TerminalTab | void>;
  closeSession(sessionId: string): Promise<void>;
  setupUg(): Promise<void>;
  slice: LiveSlice;
}

export function useTerminal(session: Session): TerminalState {
  const { api, live, csrfToken, notify } = session;
  const [tabs, setTabs] = useState<TerminalTab[]>([]);
  const [maxSessions, setMaxSessions] = useState(2);
  const [ugStatus, setUgStatus] = useState<UgTerminalStatus | null>(null);
  const [ugSettingUp, setUgSettingUp] = useState(false);

  const applySessions = useCallback((data: { sessions: TerminalTab[]; maxSessions: number | null }) => {
    setTabs(data.sessions);
    if (data.maxSessions !== null) setMaxSessions(data.maxSessions);
  }, []);

  const slice = useMemo<LiveSlice>(
    () => ({
      async load() {
        const [sessions, ug] = await Promise.allSettled([api.terminal.sessions(), api.terminal.ugStatus()]);
        return () => {
          if (sessions.status === "fulfilled" && sessions.value.data) applySessions(sessions.value.data);
          if (ug.status === "fulfilled" && ug.value.data) setUgStatus(ug.value.data);
        };
      },
    }),
    [api, applySessions]
  );

  const refreshSessions = useCallback(async () => {
    try {
      const [sessions, ug] = await Promise.all([api.terminal.sessions(), api.terminal.ugStatus()]);
      if (sessions.data) applySessions(sessions.data);
      if (ug.data) setUgStatus(ug.data);
    } catch {
      // Ignore transient terminal refresh errors
    }
  }, [api, applySessions]);

  // #120: follow background coding-agent provisioning without a manual refresh (3 s), and
  // waiting for the owner's session gently (15 s). #126: re-read every 60 s while Ready, so a
  // lapsed bearer never keeps reading Ready. Off / idle / error: no requests.
  const phase = ugStatus ? derivePhase(ugStatus, ugSettingUp) : null;
  // Unknown (the first read failed): keep trying gently rather than going quiet forever
  const pollMs = phase === null && !ugSettingUp ? 15000 : statusPollMs(phase ?? "provisioning");
  useEffect(() => {
    if (!live || !pollMs) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void (async () => {
        try {
          const read = await api.terminal.ugStatus();
          if (read.data && !cancelled) setUgStatus(read.data);
        } catch {
          // Transient; the next tick retries
        }
      })();
    }, pollMs);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [live, pollMs, api]);

  const createSession = useCallback(
    async (sshCommand?: string): Promise<TerminalTab | void> => {
      if (!live || !csrfToken) return;
      const reply = await api.terminal.createSession(sshCommand ?? null, csrfToken);
      if (!reply.ok) {
        notify(reply.error, "err");
        return;
      }
      const created = reply.data as TerminalTab;
      notify("Started PTY session");
      setTabs((prev) =>
        prev.some((t) => t.session_id === created.session_id) ? prev : [...prev, created]
      );
      void refreshSessions();
      return created;
    },
    [live, csrfToken, api, notify, refreshSessions]
  );

  const setupUg = useCallback(async () => {
    if (!live || !csrfToken) return;
    setUgSettingUp(true);
    try {
      const reply = await api.terminal.setupUg(csrfToken);
      if (reply.ok && reply.data) {
        setUgStatus(reply.data);
        if (reply.data.phase === "ready") {
          notify("Coding agents ready — type claude or codex in a terminal tab.");
        }
      } else if (!reply.ok) {
        // The bar shows the short, friendly error from the status endpoint (no stderr dump)
        try {
          const read = await api.terminal.ugStatus();
          if (read.data) setUgStatus(read.data);
        } catch {
          // Keep the previous status
        }
      }
    } finally {
      setUgSettingUp(false);
    }
  }, [live, csrfToken, api, notify]);

  const closeSession = useCallback(
    async (sessionId: string) => {
      if (!live || !csrfToken) return;
      setTabs((prev) => prev.filter((t) => t.session_id !== sessionId));
      const reply = await api.terminal.closeSession(sessionId, csrfToken);
      if (reply.ok) notify(`Closed terminal ${sessionId}`);
      else if (reply.status !== 404) notify(reply.error, "err");
      await refreshSessions();
    },
    [live, csrfToken, api, notify, refreshSessions]
  );

  return {
    tabs,
    maxSessions,
    ugStatus,
    ugSettingUp,
    phase,
    off: phase === "disabled",
    refreshSessions,
    createSession,
    closeSession,
    setupUg,
    slice,
  };
}
