import { RESTARTED_MESSAGE } from "../api/http";
import { useRestarted } from "../state/useRestarted";
import "./restart.styles.css";

/**
 * The page's one way out after a PartyFact restart it could not recover from (#336). Every write
 * retries once with a fresh token first (`api/http.ts`); this shows only when that was refused
 * too, or when no fresh token could be read, and goes once a write is accepted again. It sits
 * under the top bar on the Floor and Home, pushing the page down rather than covering it, and
 * under any sheet or popover (they are modal; closing one shows it again). It never names the CSRF header. It does not take focus, so typing is not
 * interrupted, and it is early in the tab order.
 */
export function RestartNotice({ reload = () => window.location.reload() }: { reload?: () => void }) {
  if (!useRestarted()) return null;
  return (
    <div className="fp-restart">
      {/* The alert is the sentence alone: a control inside it would be read out as part of it */}
      <p className="fp-restart-text" role="alert">
        {RESTARTED_MESSAGE}
      </p>
      <button type="button" className="fp-restart-reload" onClick={reload}>
        Reload
      </button>
    </div>
  );
}
