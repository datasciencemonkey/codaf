import { useState } from "react";

export interface TerminalTab {
  session_id: string;
  ssh_command?: string | null;
}

interface Props {
  initialTabs?: TerminalTab[];
  onCreateSession?: (sshCommand?: string) => void;
}

export function TerminalView({ initialTabs = [], onCreateSession }: Props) {
  const [tabs, setTabs] = useState<TerminalTab[]>(initialTabs);
  const [activeId, setActiveId] = useState<string | null>(initialTabs[0]?.session_id ?? null);

  const handleNew = () => {
    const id = `term_${tabs.length + 1}`;
    const next = [...tabs, { session_id: id }];
    setTabs(next);
    setActiveId(id);
    onCreateSession?.();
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
        </div>
      )}
    </section>
  );
}
