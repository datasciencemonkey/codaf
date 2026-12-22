import { RESTARTED_MESSAGE } from "../api/http";
import { useRestarted } from "../state/useRestarted";
import "./restart.styles.css";

/**
 * The page's one way out after a PartyFact restart it could not recover from (#336). Every write
 * retries once with a fresh token first (`api/http.ts`); this shows only when that was refused
 * too. It sits under the top bar on the Floor and Home, pushing the page down rather than
 * covering it, and above any sheet; every failed write says the same words where it failed. It never names the CSRF header. It does not take focus, so typing is not
 * interrupted, and it is early in the tab order.
 */
export function RestartNotice({ reload = () => window.location.reload() }: { reload?: () => void }) {
  if (!useRestarted()) return null;
  return (
    <div className="fp-restart" role="alert">
      <p className="fp-restart-text">{RESTARTED_MESSAGE}</p>
      <button type="button" className="fp-restart-reload" onClick={reload}>
        Reload
      </button>
    </div>
  );
}
