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

export interface UgTerminalStatus {
  installed: boolean;
  ug_path?: string | null;
  ug_version?: string | null;
  configured: boolean;
  workspace_host?: string;
  model_location?: string;
  default_claude_model?: string;
  default_codex_model?: string;
  bearer_ready?: boolean;
  installing?: boolean;
  last_error?: string | null;
}

type WsState = "idle" | "connecting" | "connected" | "disconnected" | "closed" | "conflict";

interface Props {
  initialTabs?: TerminalTab[];
  maxSessions?: number;
  liveWebSocket?: boolean;
  csrfToken?: string;
  devMode?: boolean;
  wsTicketRequired?: boolean;
  ugStatus?: UgTerminalStatus | null;
  ugSettingUp?: boolean;
  touchIdSuffix?: string;
  onSetupUg?: () => Promise<void> | void;
  onCreateSession?: (sshCommand?: string) => Promise<TerminalTab | void> | TerminalTab | void;
  onCloseSession?: (sessionId: string) => Promise<void> | void;
}

export function TerminalView({
  initialTabs = [],
  maxSessions = 2,
  liveWebSocket = false,
  csrfToken = "",
  devMode = true,
  wsTicketRequired,
  ugStatus = null,
  ugSettingUp = false,
  touchIdSuffix = "",
  onSetupUg,
  onCreateSession,
  onCloseSession,
}: Props) {
  const requiresWsTicket = wsTicketRequired ?? !devMode;
  const [tabs, setTabs] = useState<TerminalTab[]>(initialTabs);
  const [activeId, setActiveId] = useState<string | null>(initialTabs[0]?.session_id ?? null);
  const [output, setOutput] = useState<Record<string, string>>({});
  const [cmdInput, setCmdInput] = useState("");
  const [wsState, setWsState] = useState<WsState>("idle");
  const [creating, setCreating] = useState(false);
  const pendingCommandRef = useRef<string | null>(null);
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
    const ac = new AbortController();
    let ws: WebSocket | null = null;
    setWsState("connecting");

    void (async () => {
      try {
        const ticket =
          requiresWsTicket && csrfToken
            ? await mintTerminalWsTicket(activeId, csrfToken, false, ac.signal)
            : null;
        if (cancelled || ac.signal.aborted) return;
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
          if (pendingCommandRef.current) {
            const queued = pendingCommandRef.current;
            pendingCommandRef.current = null;
            ws?.send(queued + "\n");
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
          if (ev.code === 4409) {
            setWsState("conflict");
          } else if (ev.code === 4410) {
            setWsState("closed");
          } else {
            setWsState("disconnected");
          }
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
      ac.abort();
      ws?.close();
      wsRef.current = null;
    };
  }, [liveWebSocket, activeId, csrfToken, requiresWsTicket]);

  const atCapacity = tabs.length >= maxSessions;

  const handleNew = async () => {
    if (atCapacity || creating) return;
    if (liveWebSocket && onCreateSession) {
      setCreating(true);
      try {
        const created = await onCreateSession();
        if (created && typeof created === "object" && "session_id" in created) {
          setTabs((prev) =>
            prev.some((t) => t.session_id === created.session_id) ? prev : [...prev, created]
          );
          setActiveId(created.session_id);
        }
      } finally {
        setCreating(false);
      }
      return;
    }
    const id = `term_${tabs.length + 1}`;
    setTabs([...tabs, { session_id: id }]);
    setActiveId(id);
    void onCreateSession?.();
  };

  const handleClose = (sid: string) => {
    // Optimistically remove chip and switch active tab cleanly (A2)
    const remaining = tabs.filter((t) => t.session_id !== sid);
    setTabs(remaining);
    if (activeId === sid) {
      wsRef.current?.close();
      wsRef.current = null;
      setWsState(remaining.length > 0 ? "connecting" : "idle");
      setActiveId(remaining[0]?.session_id ?? null);
    }
    void onCloseSession?.(sid);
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

  const handleLaunchAgentCommand = async (command: string) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(command + "\n");
      return;
    }
    if (!active && !atCapacity) {
      pendingCommandRef.current = command;
      await handleNew();
      return;
    }
    setCmdInput(command);
  };

  const active = tabs.find((t) => t.session_id === activeId) ?? null;
  const ugInstalled = Boolean(ugStatus?.installed);
  const ugReady = Boolean(ugStatus?.installed && ugStatus?.configured);
  const ugBusy = ugSettingUp || Boolean(ugStatus?.installing);
  const modelLocation = ugStatus?.model_location || "system.ai";
  const claudeModel = ugStatus?.default_claude_model || "system.ai.claude-opus-5-5";
  const codexModel = ugStatus?.default_codex_model || "system.ai.gpt-5-5";

  const statusLabel =
    wsState === "connected"
      ? "Connected"
      : wsState === "connecting"
        ? "Connecting"
        : wsState === "conflict"
          ? "Attached elsewhere"
          : wsState === "closed"
            ? "Closed"
            : wsState === "disconnected"
              ? "Disconnected"
              : "Local preview";

  return (
    <section className="codaf-section" aria-label="Browser Terminal">
      <div className="codaf-section-head">
        <h2>Browser Terminal</h2>
        <div className="codaf-input-row">
          <span className="codaf-pill codaf-tabular" data-testid="terminal-capacity-pill">
            {tabs.length} / {maxSessions} terminals
          </span>
          {liveWebSocket && active && (
            <button type="button" onClick={handleSendCtrlC}>
              Send Ctrl-C
            </button>
          )}
          <button
            type="button"
            className="btn-primary"
            disabled={atCapacity || creating}
            title={atCapacity ? `Max ${maxSessions} terminals reached` : "Start a new scrubbed PTY tab"}
            onClick={() => void handleNew()}
          >
            <TerminalIcon size={14} />
            <span>{atCapacity ? `Max ${maxSessions} terminals` : "New Terminal Tab"}</span>
          </button>
        </div>
      </div>

      {(ugStatus || onSetupUg) && (
        <div className="codaf-ug-bar" data-testid="terminal-ug-bar">
          <div className="codaf-ug-bar-head">
            <div className="codaf-ug-bar-meta">
              <span
                className={`codaf-pill ${ugReady ? "is-ok" : "is-warn"}`}
                data-testid="terminal-ug-status-pill"
              >
                {ugBusy
                  ? "Installing ug…"
                  : ugReady
                    ? `ug ${ugStatus?.ug_version ?? "ready"} · ${modelLocation}`
                    : ugInstalled
                      ? `ug installed · wire ${modelLocation}`
                      : "ug CLI not installed"}
              </span>
              <span className="codaf-ug-models">
                Hosted models: <code>{claudeModel}</code> · <code>{codexModel}</code>
              </span>
            </div>
            {onSetupUg && (
              <button
                type="button"
                disabled={ugBusy}
                data-testid="terminal-ug-setup-btn"
                onClick={() => void onSetupUg()}
              >
                {ugBusy
                  ? "Configuring…"
                  : ugReady
                    ? `Re-wire ${modelLocation}${touchIdSuffix}`
                    : `Install & Wire ug (${modelLocation})${touchIdSuffix}`}
              </button>
            )}
          </div>
          {ugStatus?.last_error && (
            <p className="codaf-ug-error" role="status">
              {ugStatus.last_error}
            </p>
          )}
          <div className="codaf-ug-launchers" aria-label="Coding Agent Quick Launchers">
            <button
              type="button"
              disabled={!ugInstalled || (atCapacity && !active)}
              onClick={() => void handleLaunchAgentCommand("ug status")}
            >
              ug status
            </button>
            <button
              type="button"
              disabled={!ugInstalled || (atCapacity && !active)}
              onClick={() =>
                void handleLaunchAgentCommand(`ug claude --model ${claudeModel}`)
              }
            >
              ug claude ({claudeModel.replace(/^system\.ai\./, "")})
            </button>
            <button
              type="button"
              disabled={!ugInstalled || (atCapacity && !active)}
              onClick={() => void handleLaunchAgentCommand("ug codex")}
            >
              ug codex ({codexModel.replace(/^system\.ai\./, "")})
            </button>
          </div>
        </div>
      )}

      {tabs.length > 0 && (
        <div role="tablist" className="codaf-tablist" aria-label="Terminal Sessions">
          {tabs.map((t, idx) => {
            const label =
              t.session_id.startsWith("term_") && t.session_id.length > 8
                ? `Terminal ${idx + 1}`
                : t.session_id;
            return (
              <div
                key={t.session_id}
                className={`codaf-tab-chip ${t.session_id === activeId ? "is-selected" : ""}`}
              >
                <button
                  role="tab"
                  type="button"
                  title={t.session_id}
                  aria-selected={t.session_id === activeId}
                  onClick={() => setActiveId(t.session_id)}
                >
                  {label}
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
            );
          })}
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
