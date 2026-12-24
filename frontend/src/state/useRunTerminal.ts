import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../api/context";
import type { Socket } from "../api/http";
import { INPUT_FRAME_MAX, inputFrame, isTerminalAnswer, parseFrame, toRelay, type ServerFrame, type TerminalControl } from "../api/runTerminal";
import { afterClose, CONTROL_COPY, controlSaid, type ControlSaid, type TerminalPhase } from "../floor/terminalModel";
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
 *
 * Take control (#350, #362's protocol): the socket's newest `terminal_control` is its control
 * state. `takeControl` asks the CSRF-checked POST for a ticket for this socket and sends it as
 * the socket's first frame; in control, what the owner types goes as binary frames, one per
 * xterm `onData`, and Hand back, the Ctrl-C confirm and Discard as JSON control frames. Every
 * mode change clears the screen for the fresh seed that follows. Nothing is ever resized. A
 * socket that drops in control reconnects view-only, and says control ended.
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
  /** The socket's Take control state (its newest `terminal_control`); null before it is in. */
  control: TerminalControl | null;
  /** What just happened to control, to say once beside the screen; null: nothing. */
  said: ControlSaid | null;
  /** A ticket is being asked for, or its grant is awaited. */
  taking: boolean;
  /** A `!` line went through in this grant (owner decision 2: the warning shows). */
  unguarded: boolean;
  takeControl(csrf: string): Promise<void>;
  handBack(): void;
  /** The Ctrl-C guard's answer. */
  answerInterrupt(send: boolean): void;
  discardHeld(): void;
  /** What the owner typed (one xterm `onData`): sent only in control. */
  type(data: string): void;
  dismissSaid(): void;
}

const warn = (text: string): ControlSaid => ({ text, tone: "warn" });

/** A grant (or refusal) not heard this long after the ticket went: past the ticket's own 30 s. */
export const TAKE_TIMEOUT_MS = 35_000;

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
  const [control, setControl] = useState<TerminalControl | null>(null);
  const [said, setSaid] = useState<ControlSaid | null>(null);
  const [taking, setTaking] = useState(false);
  const [unguarded, setUnguarded] = useState(false);
  // The open socket and its newest control state, for the actions
  const live = useRef<{ socket: Socket; control: TerminalControl | null } | null>(null);
  const takeTimer = useRef<number | undefined>(undefined);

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
    const here = { socket, control: null as TerminalControl | null };
    live.current = here;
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
      // The next socket opens in view: control ended with this one, back or for good
      if (here.control?.mode === "control") {
        const back = afterClose(code).retry !== "no" || code === SIGNED_OUT || code === UNREACHABLE;
        setSaid(warn(back ? CONTROL_COPY.connectionLost : CONTROL_COPY.controlEnded));
      }
      window.clearTimeout(takeTimer.current);
      here.control = null;
      setControl(null);
      setTaking(false);
      setUnguarded(false);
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
        case "control": {
          const was = here.control;
          const now = frame.control;
          // A fresh seed of the pane follows every mode change
          if (was && was.mode !== now.mode) feed.reset();
          here.control = now;
          setControl(now);
          const words = controlSaid(was, now);
          if (words) setSaid(words);
          else if (now.reason === "granted") setSaid(null);
          if (now.reason === "granted" || now.reason === "refused" || now.mode === "control") {
            window.clearTimeout(takeTimer.current);
            setTaking(false);
          }
          if (now.mode === "view") setUnguarded(false);
          else if (now.reason === "unguarded_command") setUnguarded(true);
          return;
        }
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
      if (live.current === here) live.current = null;
      window.clearTimeout(takeTimer.current);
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

  /** A control frame on the open socket, only in the state it belongs to. */
  const send = useCallback((data: string | Uint8Array, when: (c: TerminalControl) => boolean) => {
    const cur = live.current;
    if (cur?.control && cur.socket.readyState === 1 && when(cur.control)) cur.socket.send(data);
  }, []);

  const takeControl = useCallback(
    async (csrf: string) => {
      const cur = live.current;
      const c = cur?.control;
      if (!cur || !c || c.mode !== "view" || !c.canTakeControl) return;
      setTaking(true);
      setSaid(null);
      const failed = (text: string) => {
        setSaid(warn(text));
        setTaking(false);
      };
      try {
        const reply = await api.runTerminal.takeControl(runId, c.socketId, csrf);
        if (!reply.ok) return failed(reply.error);
        if (!reply.data) return failed("Take control didn't get a ticket. Try again.");
        // The ticket is for that socket only: one that reconnected meanwhile needs its own
        if (live.current !== cur || cur.socket.readyState !== 1) return failed("The terminal reconnected before control was given. Take control again.");
        cur.socket.send(toRelay.takeControl(reply.data.ticket));
        // The relay always answers; a socket that went quiet on it says so, never "Taking…" forever
        window.clearTimeout(takeTimer.current);
        takeTimer.current = window.setTimeout(() => {
          if (live.current === cur && cur.control?.mode !== "control") failed("Take control didn't answer. Try again.");
        }, TAKE_TIMEOUT_MS);
      } catch {
        failed("PartyFact couldn't be reached to take control. Try again.");
      }
    },
    [api, runId]
  );

  const handBack = useCallback(() => send(toRelay.handBack(), (c) => c.mode === "control"), [send]);
  const answerInterrupt = useCallback((yes: boolean) => send(toRelay.interrupt(yes), (c) => c.pendingConfirm === "interrupt"), [send]);
  const discardHeld = useCallback(() => send(toRelay.discardHeld(), (c) => c.heldBytes > 0), [send]);
  const type = useCallback(
    (data: string) => {
      // xterm's own answers never reach the pane (nor keep the lease alive)
      if (isTerminalAnswer(data)) return;
      const frame = inputFrame(data);
      // One paste is one frame; past the relay's cap it would end the socket, and control with it
      if (frame.byteLength > INPUT_FRAME_MAX) {
        if (live.current?.control?.mode === "control") setSaid(warn(CONTROL_COPY.tooBig));
        return;
      }
      send(frame, (c) => c.mode === "control");
    },
    [send]
  );
  const dismissSaid = useCallback(() => setSaid(null), []);

  return {
    phase,
    opened,
    reason,
    attach,
    retry,
    control,
    said,
    taking,
    unguarded,
    takeControl,
    handBack,
    answerInterrupt,
    discardHeld,
    type,
    dismissSaid,
  };
}
