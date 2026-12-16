export type StarterMode = "ask_genie" | "plan_coding";

/** One-tap first prompts for an empty Chat, per mode. Keep each one short and concrete. */
export const STARTER_PROMPTS: Record<StarterMode, readonly string[]> = {
  ask_genie: [
    "Summarize my recent Genie One workspace activity",
    "What tables or dashboards are trending this week?",
    "What's on my calendar today?",
    "Check open items across my Databricks spaces",
  ],
  plan_coding: [
    "Add health & readiness metrics to the FastAPI backend",
    "Write regression tests for an edge case in this repo",
    "Audit API routes for missing input validation and error handling",
  ],
};

const MODE_NAMES: Record<StarterMode, string> = {
  ask_genie: "Ask Genie",
  plan_coding: "Plan Coding",
};

interface Props {
  mode: StarterMode;
  onSelectPrompt: (prompt: string) => void;
}

/** Starter chips for the empty Chat; the caller decides whether a tap sends or fills. */
export function ChatStarterChips({ mode, onSelectPrompt }: Props) {
  return (
    <div className="codaf-starter" data-testid="chat-starters" data-mode={mode}>
      <span className="codaf-starter-label">Try one</span>
      <ul className="codaf-starter-list" aria-label={`${MODE_NAMES[mode]} starter prompts`}>
        {STARTER_PROMPTS[mode].map((prompt) => (
          <li key={prompt}>
            <button type="button" className="codaf-starter-chip" onClick={() => onSelectPrompt(prompt)}>
              {prompt}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
