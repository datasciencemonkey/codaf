import type { PreferenceView } from "../api/types";
import { AgentText } from "./ApprovalCard";
import { ConfirmButton } from "./ConfirmButton";
import { ORIGIN_LABEL, PREFERENCE_STATUS } from "./agentSheetText";

/** Which repos a preference applies to (`PreferenceView.scope`, #233). */
function scopeWords(p: PreferenceView): string {
  if (p.scope === "one_repo") return p.scope_repo ?? "A repo no longer known";
  if (p.scope === "all_repos") return "All repos";
  return p.scope_repo ?? "All repos"; // a backend before #233
}

/**
 * The same key for the same repos: using one replaces the other (`- [scope] pref_key: value`).
 * The server matches the factory, which the view does not carry; a one-repo preference whose repo
 * is no longer known is never said to match.
 */
const sameSlot = (a: PreferenceView, b: PreferenceView) =>
  a.pref_key !== null &&
  a.pref_key === b.pref_key &&
  a.scope === b.scope &&
  a.scope_repo === b.scope_repo &&
  !(a.scope === "one_repo" && a.scope_repo === null);

/**
 * "What I've learned" (spec §2.7): each preference is the text the agent is told, the key it is
 * told it under, where it came from, and Remove; a suggestion adds "Use this", and says when it
 * would replace one in use. The text came from a conversation, so it is shown as plain text with
 * hidden characters revealed, exactly as it would reach the agent.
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
        const replaces = p.status === "suggested" && preferences.some((o) => o.status === "active" && o !== p && sameSlot(o, p));
        return (
          <li className="fp-pref" data-status={p.status} key={p.preference_id}>
            <p className="fp-pref-text" id={`floor-pref-${p.preference_id}`}>
              <AgentText text={p.text} />
            </p>
            <p className="fp-pref-meta">
              {p.pref_key && (
                <>
                  <span className="fp-pref-key">
                    <AgentText text={p.pref_key} />
                  </span>
                  {" · "}
                </>
              )}
              {ORIGIN_LABEL[p.origin]} · {scopeWords(p)} · <span className="fp-pref-status">{PREFERENCE_STATUS[p.status]}</span>
            </p>
            {replaces && p.pref_key && (
              <p className="fp-pref-replaces">
                Using this replaces the one in use for <AgentText text={p.pref_key} />.
              </p>
            )}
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
