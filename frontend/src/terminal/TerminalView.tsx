import type { FitAddon } from "@xterm/addon-fit";
import type { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { useEffect, useRef, useState } from "react";
import { mintTerminalWsTicket } from "../auth/webauthn";
import { CloseIcon, TerminalIcon } from "../components/Icons";

export interface TerminalTab {
  session_id: string;
  ssh_command?: string | null;
}

type WsState = "idle" | "connecting" | "connected" | "disconnected" | "conflict";

interface Props {
  initialTabs?: TerminalTab[];
  liveWebSocket?: boolean;
  csrfToken?: string;
  devMode?: boolean;
  onCreateSession?: (sshCommand?: string) => void;
  onCloseSession?: (sessionId: string) => void;
}

export function TerminalView({
  initialTabs = [],
  liveWebSocket = false,
  csrfToken = "",
  devMode = true,
  onCreateSession,
  onCloseSession,
}: Props) {
  const [tabs, setTabs] = useState<TerminalTab[]>(initialTabs);
  const [activeId, setActiveId] = useState<string | null>(initialTabs[0]?.session_id ?? null);
  const [output, setOutput] = useState<Record<string, string>>({});
  const [cmdInput, setCmdInput] = useState("");
  const [wsState, setWsState] = useState<WsState>("idle");
  const wsRef = useRef<WebSocket | null>(null);
  const xtermHostRef = useRef<HTMLDivElement | null>(null);
  const xtermRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);

  useEffect(() => {
    setTabs(initialTabs);
    if (initialTabs.length === 0) {
      setActiveId(null);
    } else if (!initialTabs.some((t) => t.session_id === activeId)) {
      setActiveId(initialTabs[initialTabs.length - 1].session_id);
    }
  }, [initialTabs]);

  // Mount real @xterm/xterm emulator lazily when running in a real browser DOM
  useEffect(() => {
    if (!liveWebSocket || !activeId || !xtermHostRef.current) return;
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;

    let cancelled = false;
    let term: Terminal | null = null;
    let observer: ResizeObserver | null = null;
    let dataSub: { dispose: () => void } | null = null;
    const hostEl = xtermHostRef.current;

    void (async () => {
      try {
        const [{ Terminal: XTerm }, { FitAddon: XFit }] = await Promise.all([
          import("@xterm/xterm"),
          import("@xterm/addon-fit"),
        ]);
        if (cancelled || !hostEl) return;
        term = new XTerm({
          cursorBlink: true,
          fontFamily: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
          fontSize: 13,
          lineHeight: 1.4,
          theme: {
            background: "#0B0F17",
            foreground: "#E6EDF3",
            cursor: "#F0523D",
            selectionBackground: "rgba(240, 82, 61, 0.32)",
          },
        });
        const fitAddon = new XFit();
        term.loadAddon(fitAddon);
        term.open(hostEl);
        fitAddon.fit();

        xtermRef.current = term;
        fitRef.current = fitAddon;

        // Flush any buffered output received before xterm chunk finished loading
        const buffered = output[activeId];
        if (buffered) {
          term.write(buffered);
        }

        dataSub = term.onData((data) => {
          if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
            wsRef.current.send(data);
          }
        });

        const sendResize = () => {
          if (!term) return;
          try {
            fitAddon.fit();
            if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
              wsRef.current.send(`\x1b]resize:${term.rows},${term.cols}`);
            }
          } catch {
            // Ignore resize during unmount
          }
        };

        sendResize();
        if (typeof ResizeObserver !== "undefined") {
          observer = new ResizeObserver(sendResize);
          observer.observe(hostEl);
        }
      } catch {
        term?.dispose();
      }
    })();

    return () => {
      cancelled = true;
      observer?.disconnect();
      dataSub?.dispose();
      term?.dispose();
      xtermRef.current = null;
      fitRef.current = null;
    };
  }, [liveWebSocket, activeId]);

  useEffect(() => {
    if (!liveWebSocket || !activeId || typeof WebSocket === "undefined") {
      setWsState("idle");
      return;
    }
    let cancelled = false;
    let ws: WebSocket | null = null;
    setWsState("connecting");

    void (async () => {
      try {
        const ticket =
          !devMode && csrfToken ? await mintTerminalWsTicket(activeId, csrfToken, false) : null;
        if (cancelled) return;
        const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
        const qs = ticket ? `?ws_ticket=${encodeURIComponent(ticket)}` : "";
        ws = new WebSocket(
          `${proto}//${window.location.host}/ws/terminal/${encodeURIComponent(activeId)}${qs}`
        );
        wsRef.current = ws;

        ws.onopen = () => {
          setWsState("connected");
          if (xtermRef.current && fitRef.current) {
            try {
              fitRef.current.fit();
              ws?.send(`\x1b]resize:${xtermRef.current.rows},${xtermRef.current.cols}`);
            } catch {
              // Ignore fit errors in headless/zero-size containers
            }
          }
        };

        ws.onmessage = (ev) => {
          const text = String(ev.data ?? "");
          xtermRef.current?.write(text);
          setOutput((prev) => ({
            ...prev,
            [activeId]: ((prev[activeId] ?? "") + text).slice(-24000),
          }));
        };

        ws.onclose = (ev) => {
          setWsState(ev.code === 4409 ? "conflict" : "disconnected");
        };

        ws.onerror = () => {
          setWsState("disconnected");
        };
      } catch {
        if (!cancelled) setWsState("disconnected");
      }
    })();

    return () => {
      cancelled = true;
      ws?.close();
      wsRef.current = null;
    };
  }, [liveWebSocket, activeId, csrfToken, devMode]);

  const handleNew = () => {
    if (liveWebSocket && onCreateSession) {
      onCreateSession();
      return;
    }
    const id = `term_${tabs.length + 1}`;
    setTabs([...tabs, { session_id: id }]);
    setActiveId(id);
    onCreateSession?.();
  };

  const handleClose = (sid: string) => {
    if (liveWebSocket && onCloseSession) {
      onCloseSession(sid);
      return;
    }
    const remaining = tabs.filter((t) => t.session_id !== sid);
    setTabs(remaining);
    if (activeId === sid) {
      setActiveId(remaining[0]?.session_id ?? null);
    }
    onCloseSession?.(sid);
  };

  const handleSend = () => {
    if (!cmdInput.trim()) return;
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(cmdInput + "\n");
      setCmdInput("");
    }
  };

  const handleSendCtrlC = () => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send("\x03");
    }
  };

  const active = tabs.find((t) => t.session_id === activeId) ?? null;

  const statusLabel =
    wsState === "connected"
      ? "Connected"
      : wsState === "connecting"
        ? "Connecting"
        : wsState === "conflict"
          ? "Attached elsewhere"
          : wsState === "disconnected"
            ? "Disconnected"
            : "Local preview";

  return (
    <section className="codaf-section" aria-label="Browser Terminal">
      <div className="codaf-section-head">
        <h2>Browser Terminal</h2>
        <div className="codaf-input-row">
          {liveWebSocket && active && (
            <button type="button" className="btn-xs" onClick={handleSendCtrlC}>
              Send Ctrl-C
            </button>
          )}
          <button type="button" className="btn-primary" onClick={handleNew}>
            <TerminalIcon size={14} />
            <span>New Terminal Tab</span>
          </button>
        </div>
      </div>

      {tabs.length > 0 && (
        <div role="tablist" className="codaf-tablist" aria-label="Terminal Sessions">
          {tabs.map((t) => (
            <div key={t.session_id} className="codaf-tab-chip">
              <button
                role="tab"
                type="button"
                aria-selected={t.session_id === activeId}
                onClick={() => setActiveId(t.session_id)}
              >
                {t.session_id}
              </button>
              <button
                type="button"
                className="codaf-tab-close"
                aria-label={`Close ${t.session_id}`}
                onClick={() => handleClose(t.session_id)}
              >
                <CloseIcon size={12} />
              </button>
            </div>
          ))}
        </div>
      )}

      {active ? (
        <div className="codaf-console" data-testid="terminal-pane">
          <div className="codaf-console-bar">
            <code>{active.ssh_command ?? `PTY session ${active.session_id}`}</code>
            <span
              className={`codaf-console-status is-${wsState}`}
              data-testid="terminal-ws-status"
            >
              {statusLabel} · Scrubbed PTY env
            </span>
          </div>
          {liveWebSocket && (
            <>
              <div
                ref={xtermHostRef}
                className="codaf-xterm-host"
                data-testid="xterm-canvas-host"
              />
              <pre className="codaf-sr-transcript" data-testid="terminal-output">
                {output[active.session_id] ?? ""}
              </pre>
              <div className="codaf-console-input">
                <input
                  aria-label="Terminal Command"
                  value={cmdInput}
                  onChange={(e) => setCmdInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") handleSend();
                  }}
                  placeholder="Type a shell command or click the terminal above..."
                />
                <button type="button" className="btn-primary" onClick={handleSend}>
                  Run Command
                </button>
              </div>
            </>
          )}
        </div>
      ) : (
        <div className="codaf-empty">
          <strong>No active terminal sessions</strong>
          <p>
            Start a scrubbed browser PTY tab to run interactive Databricks CLIs or SSH directly
            into a running Sandbox.
          </p>
        </div>
      )}
    </section>
  );
}
