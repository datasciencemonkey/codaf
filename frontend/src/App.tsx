import { useState } from "react";
import { A2UISurface, type A2UIEnvelope } from "./a2ui/A2UISurface";
import { AttentionQueue, type AttentionItem } from "./components/AttentionQueue";
import { PreferencesPanel, type PreferenceItem } from "./components/PreferencesPanel";
import { TerminalView } from "./terminal/TerminalView";

type TabId = "attention" | "workspace" | "factories" | "terminal" | "preferences";
type PromptMode = "ask_genie" | "plan_coding";

export interface AppProps {
  initialAttention?: AttentionItem[];
  initialPreferences?: PreferenceItem[];
  authState?: string;
  githubLogin?: string | null;
  workspaceHost?: string;
}

export function App({
  initialAttention = [],
  initialPreferences = [],
  authState = "RUNNING",
  githubLogin = null,
  workspaceHost = "localhost",
}: AppProps) {
  const [tab, setTab] = useState<TabId>("attention");
  const [mode, setMode] = useState<PromptMode>("ask_genie");
  const [prompt, setPrompt] = useState("");
  const [paused, setPaused] = useState(false);
  const [surface, setSurface] = useState<A2UIEnvelope | null>(null);

  const handleSubmitPrompt = () => {
    if (!prompt.trim()) return;
    setSurface({
      envelope_seq: (surface?.envelope_seq ?? 0) + 1,
      surface_id: "surf_local",
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: "surf_local",
          components: [
            {
              id: "root",
              component: "Card",
              props: { title: mode === "ask_genie" ? "Genie One Answer" : "Coding Ticket Draft" },
              children: [
                { id: "m1", component: "Badge", props: { label: mode } },
                { id: "t1", component: "Text", props: { text: prompt.trim() } },
              ],
            },
          ],
        },
      },
    });
  };

  return (
    <main>
      <header>
        <h1>CoDAF — CoDA Factory</h1>
        <p>Control Plane Shell (Marketplace-safe default)</p>
        <div data-testid="status-bar">
          <span>Auth: {authState}</span>
          <span> · GitHub: {githubLogin ?? "Sign in required (in-memory)"}</span>
          <span> · Worker: {paused ? "PAUSED" : "ACTIVE"}</span>
          <button type="button" onClick={() => setPaused((p) => !p)}>
            {paused ? "Resume Worker" : "Pause Worker"}
          </button>
        </div>
        <nav aria-label="Control Plane Views">
          <button type="button" onClick={() => setTab("attention")}>
            Attention Queue
          </button>
          <button type="button" onClick={() => setTab("workspace")}>
            A2UI Workspace
          </button>
          <button type="button" onClick={() => setTab("factories")}>
            Factories &amp; Runs
          </button>
          <button type="button" onClick={() => setTab("terminal")}>
            Browser Terminal
          </button>
          <button type="button" onClick={() => setTab("preferences")}>
            Preferences
          </button>
        </nav>
      </header>

      {tab === "attention" && <AttentionQueue items={initialAttention} />}

      {tab === "workspace" && (
        <section aria-label="A2UI Dynamic Workspace">
          <h2>A2UI Dynamic Workspace</h2>
          <div role="radiogroup" aria-label="Explicit Mode Switch">
            <button
              type="button"
              aria-pressed={mode === "ask_genie"}
              onClick={() => setMode("ask_genie")}
            >
              Ask Genie (Non-Code)
            </button>
            <button
              type="button"
              aria-pressed={mode === "plan_coding"}
              onClick={() => setMode("plan_coding")}
            >
              Plan Coding Task
            </button>
          </div>
          <div>
            <input
              aria-label="Unified CoDAF Prompt"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Ask Genie One or plan coding tickets..."
            />
            <button type="button" onClick={handleSubmitPrompt}>
              Submit
            </button>
          </div>
          {surface && <A2UISurface envelope={surface} workspaceHost={workspaceHost} />}
        </section>
      )}

      {tab === "factories" && (
        <section aria-label="Factories and Live Runs">
          <h2>Factories &amp; Live Runs</h2>
          <p>Connect your Lakebase instance to manage factories and stream live run transcripts.</p>
        </section>
      )}

      {tab === "terminal" && <TerminalView />}

      {tab === "preferences" && <PreferencesPanel preferences={initialPreferences} />}
    </main>
  );
}
