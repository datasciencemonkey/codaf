import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../api/context";
import { parseFrame, PONG, type ServerFrame } from "../api/runTerminal";
import { afterClose, type TerminalPhase, type TerminalSource } from "../floor/terminalModel";
import type { TerminalScreen } from "../floor/terminalScreen";

/**
 * Open terminal's socket for one run (#349; design 2026-12-23 "Edge cases", must-have 9). It
 * watches the run's worker pane, view-only, while the run view says there is or soon will be
 * one (a starting worker: the relay attaches as soon as it is up, before the next view read).
 * The OBO token's expiry (4401) reconnects at once and silently, a restart (1012) or a drop
 * reconnects with backoff and then says so, and a tab hidden for 15 minutes stops until it is back.
 */

export type Hello = Extract<ServerFrame, { type: "hello" }>;

/** Waits before each reconnect; after the last one the panel offers Try again. */
const BACKOFF_MS = [1000, 2000, 4000, 8000, 15_000, 30_000];
/** A hidden tab keeps streaming this long (design "Lifecycle": close after 15 min hidden). */
export const HIDDEN_LIMIT_MS = 15 * 60_000;
/** What is kept for a screen that has not loaded yet. */
const BUFFER_CAP = 1 << 20;

/** The pane's bytes since the last seed, for a screen that loads after they arrived. */
class Feed {
  private screen: TerminalScreen | null = null;
  private chunks: Uint8Array[] = [];
  private bytes = 0;
  private size: [number, number] = [80, 24];

  attach(screen: TerminalScreen): () => void {
    this.screen = screen;
    screen.reset();
    screen.resize(...this.size);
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

  resize(cols: number, rows: number) {
    this.size = [cols, rows];
    this.screen?.resize(cols, rows);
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
  /** The last attach: its path, the pane's size, the Sandbox id and whether the Sandbox is shared. */
  hello: Hello | null;
  cols: number;
  rows: number;
  /** Put a screen under the stream: it gets what arrived since the last seed, then the rest. */
  attach(screen: TerminalScreen): () => void;
  /** Try again, or watch again after a pause. */
  retry(): void;
}

export function useRunTerminal(runId: string, source: TerminalSource): RunTerminal {
  const api = useApi();
  const [feed] = useState(() => new Feed());
  const [socketPhase, setSocketPhase] = useState<TerminalPhase>("connecting");
  const [hello, setHello] = useState<Hello | null>(null);
  const [size, setSize] = useState({ cols: 80, rows: 24 });
  const [attempt, setAttempt] = useState(0);
  const [paused, setPaused] = useState(false);
  const failures = useRef(0);
  // A 4401 since the last attach: a second one before the pane is back is a sign-in that ended
  const expired = useRef(false);
  const live = (source === "ready" || source === "waiting") && !paused;

  useEffect(() => {
    if (!live) return;
    const socket = api.runTerminal.open(runId);
    if (!socket) {
      setSocketPhase("lost");
      return;
    }
    let done = false;
    let timer: number | undefined;
    const sized = (cols: number, rows: number) => {
      feed.resize(cols, rows);
      setSize({ cols, rows });
    };
    socket.onmessage = (ev) => {
      const frame = parseFrame(ev.data);
      switch (frame?.type) {
        case "data":
          return feed.write(frame.bytes);
        case "hello":
          failures.current = 0;
          expired.current = false;
          feed.reset();
          sized(frame.cols, frame.rows);
          setHello(frame);
          return setSocketPhase("watching");
        case "resize":
          return sized(frame.cols, frame.rows);
        case "reseed":
          return feed.reset();
        case "status":
          return setSocketPhase(frame.status === "starting" ? "waiting" : frame.status);
        case "ping":
          if (socket.readyState === 1) socket.send(PONG);
          return;
      }
    };
    socket.onclose = (ev) => {
      if (done) return;
      done = true;
      const next = afterClose(ev.code);
      if (next.retry === "now") {
        if (expired.current) return setSocketPhase("signedOut");
        expired.current = true;
        return setAttempt((n) => n + 1);
      }
      if (next.retry === "later") {
        failures.current += 1;
        if (failures.current > BACKOFF_MS.length) return setSocketPhase("lost");
        setSocketPhase(next.phase ?? "reconnecting");
        timer = window.setTimeout(() => setAttempt((n) => n + 1), BACKOFF_MS[failures.current - 1]);
        return;
      }
      setSocketPhase(next.phase ?? "lost");
    };
    return () => {
      done = true;
      window.clearTimeout(timer);
      socket.onmessage = null;
      socket.onclose = null;
      if (socket.readyState < 2) socket.close(1000);
    };
  }, [api, runId, live, attempt, feed]);

  // Stream only while it is seen: a tab hidden for 15 minutes stops, and starts again on return
  useEffect(() => {
    if (source !== "ready" && source !== "waiting") return;
    let timer: number | undefined;
    const onChange = () => {
      window.clearTimeout(timer);
      if (document.visibilityState === "hidden") {
        timer = window.setTimeout(() => {
          setPaused(true);
          setSocketPhase("paused");
        }, HIDDEN_LIMIT_MS);
        return;
      }
      failures.current = 0;
      expired.current = false;
      setPaused(false);
      setSocketPhase((p) => (p === "paused" ? "connecting" : p));
    };
    document.addEventListener("visibilitychange", onChange);
    return () => {
      document.removeEventListener("visibilitychange", onChange);
      window.clearTimeout(timer);
    };
  }, [source]);

  const retry = useCallback(() => {
    failures.current = 0;
    expired.current = false;
    setPaused(false);
    setSocketPhase("connecting");
    setAttempt((n) => n + 1);
  }, []);

  const attach = useCallback((screen: TerminalScreen) => feed.attach(screen), [feed]);

  // While the view says the worker is starting, the socket's own word wins once it has one
  const phase: TerminalPhase =
    source === "ready" ? socketPhase : source === "waiting" ? (socketPhase === "connecting" ? "waiting" : socketPhase) : source === "gone" ? "gone" : "closed";
  return { phase, hello, cols: size.cols, rows: size.rows, attach, retry };
}
