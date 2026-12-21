import type { PreferenceView } from "../api/types";
import { AgentText } from "./ApprovalCard";
import { ConfirmButton } from "./ConfirmButton";
import { ORIGIN_LABEL, PREFERENCE_STATUS } from "./agentSheetText";

/**
 * "What I've learned" (spec §2.7): each preference is the text the agent is told, where it came
 * from, and Remove; a suggestion adds "Use this". The text came from a conversation, so it is
 * shown as plain text with hidden characters revealed, exactly as it would reach the agent.
 */
export function LearnedList({
  preferences,
  busy,
  errors,
  onUse,
  onRemove,
}: {
  preferences: readonly PreferenceView[];
  /** The preference a write is in flight for. */
  busy: string | null;
  /** The last failed write's words, by preference id. */
  errors: Readonly<Record<string, string>>;
  onUse(preference: PreferenceView): void;
  onRemove(preference: PreferenceView): void;
}) {
  if (preferences.length === 0) return <p className="fp-muted">Nothing learned yet.</p>;
  return (
    <ul className="fp-learned">
      {preferences.map((p) => {
        const inFlight = busy === p.preference_id;
        return (
          <li className="fp-pref" data-status={p.status} key={p.preference_id}>
            <p className="fp-pref-text" id={`floor-pref-${p.preference_id}`}>
              <AgentText text={p.text} />
            </p>
            <p className="fp-pref-meta">
              {ORIGIN_LABEL[p.origin]} · {p.scope_repo ?? "All repos"} · <span className="fp-pref-status">{PREFERENCE_STATUS[p.status]}</span>
            </p>
            {p.origin_text && (
              <details className="fp-pref-origin">
                <summary>Where this came from</summary>
                <p>
                  <AgentText text={p.origin_text} />
                </p>
              </details>
            )}
            <div className="fp-pref-actions">
              {p.status === "suggested" && (
                <button type="button" className="fp-pref-use" disabled={inFlight} onClick={() => onUse(p)}>
                  Use this
                </button>
              )}
              <ConfirmButton
                label="Remove"
                note="The agent won't be told this again."
                describedBy={`floor-pref-${p.preference_id}`}
                busy={inFlight}
                onConfirm={() => onRemove(p)}
              >
                Remove
              </ConfirmButton>
            </div>
            {errors[p.preference_id] && (
              <p className="fp-sheet-error" role="alert">
                {errors[p.preference_id]}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}
