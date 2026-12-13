import { useEffect, useRef, useState } from "react";

export interface TerminalTab {
  session_id: string;
  ssh_command?: string | null;
}

interface Props {
  initialTabs?: TerminalTab[];
  liveWebSocket?: boolean;
  onCreateSession?: (sshCommand?: string) => void;
}

export function TerminalView({
  initialTabs = [],
  liveWebSocket = false,
  onCreateSession,
}: Props) {
  const [tabs, setTabs] = useState<TerminalTab[]>(initialTabs);
  const [activeId, setActiveId] = useState<string | null>(initialTabs[0]?.session_id ?? null);
  const [output, setOutput] = useState<Record<string, string>>({});
  const [cmdInput, setCmdInput] = useState("");
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    setTabs(initialTabs);
    if (initialTabs.length > 0 && !initialTabs.some((t) => t.session_id === activeId)) {
      setActiveId(initialTabs[initialTabs.length - 1].session_id);
    }
  }, [initialTabs]);

  useEffect(() => {
    if (!liveWebSocket || !activeId || typeof WebSocket === "undefined") return;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/terminal/${encodeURIComponent(activeId)}`);
    wsRef.current = ws;
    ws.onmessage = (ev) => {
      setOutput((prev) => ({
        ...prev,
        [activeId]: (prev[activeId] ?? "") + String(ev.data ?? ""),
      }));
    };
    return () => {
      ws.close();
      wsRef.current = null;
    };
  }, [liveWebSocket, activeId]);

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

  const handleSend = () => {
    if (!cmdInput.trim()) return;
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(cmdInput + "\n");
      setCmdInput("");
    }
  };

  const active = tabs.find((t) => t.session_id === activeId) ?? null;

  return (
    <section aria-label="Browser Terminal">
      <div>
        <h2>Browser Terminal</h2>
        <button type="button" onClick={handleNew}>
          New Terminal Tab
        </button>
      </div>
      <div role="tablist">
        {tabs.map((t) => (
          <button
            key={t.session_id}
            role="tab"
            type="button"
            aria-selected={t.session_id === activeId}
            onClick={() => setActiveId(t.session_id)}
          >
            {t.session_id}
          </button>
        ))}
      </div>
      {active && (
        <div data-testid="terminal-pane">
          <code>{active.ssh_command ?? `Connected to ${active.session_id}`}</code>
          {liveWebSocket && (
            <div>
              <pre data-testid="terminal-output">{output[active.session_id] ?? ""}</pre>
              <input
                aria-label="Terminal Command"
                value={cmdInput}
                onChange={(e) => setCmdInput(e.target.value)}
                placeholder="Type a shell command..."
              />
              <button type="button" onClick={handleSend}>
                Run Command
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
