import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../api/context";
import { parseFrame, type ServerFrame } from "../api/runTerminal";
import { afterClose, type TerminalPhase } from "../floor/terminalModel";
import type { TerminalScreen } from "../floor/terminalScreen";

/**
 * Open terminal's socket for one run (#349; design 2026-12-23 "Edge cases", must-have 9; the
 * relay is #348's). It watches the run's worker pane, view-only, and sends nothing. The browser
 * token's expiry (4401) reconnects at once and silently; a starting worker (4425) is tried again
 * until it is up; a restart (1012), a drop or a socket silent for a minute (the relay pings every
 * 25 s) reconnects with backoff and then says so; a tab hidden for 15 minutes stops until it is
 * back. An Omni socket that loses its sign-in or Omni (4403, 4502) reconnects once, so the relay
 * can take the direct path (owner decision 1). Every other close is the relay's refusal, said once.
 * The budgets refill only once a socket has proven itself (a ping, or 30 s up), so a relay that
 * opens and closes at once never loops.
 */

export type Opened = Extract<ServerFrame, { type: "open" }>;

const SIGNED_OUT = 4403;
const UNREACHABLE = 4502;

/** Waits before each reconnect after a drop; after the last one the panel offers Try again. */
const BACKOFF_MS = [1000, 2000, 4000, 8000, 15_000, 30_000];
/** Waits while the worker starts (a Sandbox and its Omni session take a minute or two). */
const STARTING_MS = [2000, 3000, 5000, 10_000, 15_000];
const STARTING_TRIES = 40;
/** No frame for this long means the socket is dead (`terminal_ping` comes every 25 s). */
export const SILENT_MS = 60_000;
/** Up this long (or pinged once), a socket refills the reconnect budgets. */
const HEALTHY_MS = 30_000;
/** A hidden tab keeps streaming this long (design "Lifecycle": close after 15 min hidden). */
export const HIDDEN_LIMIT_MS = 15 * 60_000;
/** What is kept for a screen that has not loaded yet. */
const BUFFER_CAP = 1 << 20;
/** The pane's size: Omnigent's pane stays 80x24 while no client resizes it (#348 gate 2). */
export const PANE = { cols: 80, rows: 24 } as const;

/** The pane's bytes since the last attach, for a screen that loads after they arrived. */
class Feed {
  private screen: TerminalScreen | null = null;
  private chunks: Uint8Array[] = [];
  private bytes = 0;

  attach(screen: TerminalScreen): () => void {
    this.screen = screen;
    screen.reset();
    screen.resize(PANE.cols, PANE.rows);
    for (const chunk of this.chunks) screen.write(chunk);
    this.chunks = [];
    this.bytes = 0;
    return () => {
      if (this.screen === screen) this.screen = null;
    };
  }

  reset() {
    this.chunks = [];
    this.bytes = 0;
    this.screen?.reset();
  }

  write(chunk: Uint8Array) {
    if (this.screen) return this.screen.write(chunk);
    this.chunks.push(chunk);
    this.bytes += chunk.length;
    while (this.bytes > BUFFER_CAP && this.chunks.length > 1) this.bytes -= this.chunks.shift()!.length;
  }
}

export interface RunTerminal {
  phase: TerminalPhase;
  /** The last attach (`terminal_open`): whether the Sandbox is shared, when the socket closes. */
  opened: Opened | null;
  /** The relay's own words for a close this build doesn't name; null otherwise. */
  reason: string | null;
  /** Put a screen under the stream: it gets what arrived since the last attach, then the rest. */
  attach(screen: TerminalScreen): () => void;
  /** Try again, or watch again after a pause. */
  retry(): void;
}

export function useRunTerminal(runId: string, enabled = true): RunTerminal {
  const api = useApi();
  const [feed] = useState(() => new Feed());
  const [phase, setPhase] = useState<TerminalPhase>("connecting");
  const [opened, setOpened] = useState<Opened | null>(null);
  const [reason, setReason] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [paused, setPaused] = useState(false);
  const failures = useRef(0);
  const starts = useRef(0);
  // A 4401 not yet followed by a healthy socket: a second one is a sign-in that ended
  const expired = useRef(false);
  // An Omni socket already reconnected once for the direct path, and not yet healthy since
  const triedDirect = useRef(false);

  useEffect(() => {
    if (paused || !enabled) return;
    const socket = api.runTerminal.open(runId);
    if (!socket) {
      setPhase("error");
      return;
    }
    let done = false;
    let timer: number | undefined;
    let silent: number | undefined;
    let healthy: number | undefined;
    let said: string | null = null;
    let source: Opened["source"] | null = null;
    const proven = () => {
      window.clearTimeout(healthy);
      failures.current = 0;
      starts.current = 0;
      expired.current = false;
      triedDirect.current = false;
    };

    const closed = (code: number) => {
      if (done) return;
      done = true;
      window.clearTimeout(silent);
      window.clearTimeout(healthy);
      // The Omni socket lost its sign-in or Omni: once, the relay may take the direct path
      if ((code === SIGNED_OUT || code === UNREACHABLE) && source === "omni_attach" && !triedDirect.current) {
        triedDirect.current = true;
        return setAttempt((a) => a + 1);
      }
      // Expired, then refused at the upgrade (a browser sees 1006): the sign-in itself has ended
      if (expired.current && source === null && code === 1006) return setPhase("expired");
      const next = afterClose(code);
      setReason(next.phase === "error" ? said : null);
      const later = (delays: readonly number[], n: number) => {
        timer = window.setTimeout(() => setAttempt((a) => a + 1), delays[Math.min(n, delays.length) - 1]);
      };
      switch (next.retry) {
        case "now":
          if (expired.current) return setPhase("expired");
          expired.current = true;
          return setAttempt((a) => a + 1);
        case "starting":
          starts.current += 1;
          if (starts.current > STARTING_TRIES) return setPhase("slowStart");
          setPhase("waiting");
          return later(STARTING_MS, starts.current);
        case "later":
          failures.current += 1;
          if (failures.current > BACKOFF_MS.length) return setPhase("error");
          setPhase(next.phase ?? "reconnecting");
          return later(BACKOFF_MS, failures.current);
        default:
          setPhase(next.phase ?? "error");
      }
    };
    // A socket the relay stopped pinging is dead even when the browser hasn't noticed
    const heard = () => {
      window.clearTimeout(silent);
      silent = window.setTimeout(() => {
        socket.onclose = null;
        socket.close(4000, "silent");
        closed(1006);
      }, SILENT_MS);
    };
    heard();

    socket.onmessage = (ev) => {
      heard();
      const frame = parseFrame(ev.data);
      switch (frame?.type) {
        case "data":
          return feed.write(frame.bytes);
        case "open":
          source = frame.source;
          healthy = window.setTimeout(proven, HEALTHY_MS);
          feed.reset();
          setOpened(frame);
          setReason(null);
          return setPhase("watching");
        case "state":
          source = frame.source;
          return setOpened((o) => (o ? { ...o, source: frame.source, sharedSandbox: frame.sharedSandbox } : o));
        case "ping":
          return proven();
        case "closed":
          said = frame.kind === null ? frame.reason || null : null;
          return;
      }
    };
    socket.onclose = (ev) => closed(ev.code);
    return () => {
      done = true;
      window.clearTimeout(timer);
      window.clearTimeout(silent);
      window.clearTimeout(healthy);
      socket.onmessage = null;
      socket.onclose = null;
      if (socket.readyState < 2) socket.close(1000);
    };
  }, [api, runId, paused, enabled, attempt, feed]);

  // Stream only while it is seen: a tab hidden for 15 minutes stops, and starts again on return
  useEffect(() => {
    let timer: number | undefined;
    const onChange = () => {
      window.clearTimeout(timer);
      if (document.visibilityState === "hidden") {
        timer = window.setTimeout(() => {
          setPaused(true);
          setPhase("paused");
        }, HIDDEN_LIMIT_MS);
        return;
      }
      failures.current = 0;
      expired.current = false;
      setPaused(false);
      setPhase((p) => (p === "paused" ? "connecting" : p));
    };
    document.addEventListener("visibilitychange", onChange);
    return () => {
      document.removeEventListener("visibilitychange", onChange);
      window.clearTimeout(timer);
    };
  }, []);

  const retry = useCallback(() => {
    failures.current = 0;
    starts.current = 0;
    expired.current = false;
    triedDirect.current = false;
    setPaused(false);
    setPhase("connecting");
    setAttempt((a) => a + 1);
  }, []);

  const attach = useCallback((screen: TerminalScreen) => feed.attach(screen), [feed]);
  return { phase, opened, reason, attach, retry };
}
