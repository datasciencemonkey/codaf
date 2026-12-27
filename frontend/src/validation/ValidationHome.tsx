import { useRef } from "react";
import { CloseIcon } from "../components/Icons";
import { InteractiveGrid } from "../floor/InteractiveGrid";
import type { Notice } from "../state/useSession";
// Home's sheets first: this page is drawn on Home's column, grid and actions
import "../floor/floor.css";
import "../floor/home.styles.css";
import "./validation.styles.css";

/**
 * The validation view's home (#378), `#validations`: what a partner sees first. With no
 * validations it says what PartyFact does and what to have ready. It reads nothing: the list of
 * validations mounts here once its API exists (#368).
 *
 * Lava is one fill, Ask the agent, the one thing a partner can start here today.
 */
export interface ValidationHomeProps {
  /** `/api/me` or the agent could not be read. */
  unreachable: boolean;
  onRetry(): void;
  /** The one notice on screen (an action's outcome). */
  notice: Notice | null;
  onDismissNotice(): void;
  /** Opens the agent's composer. */
  onAskAgent(): void;
}

/** A screen with a play mark, and two boxes joined by a line: drawn like the Floor's marks. */
const RECORDING = "M1.5 2.75h13v8.5h-13zM5.5 13.75h5M6.75 5v4l3-2z";
const DIAGRAM = "M1.5 2.5h5v4h-5zM9.5 9.5h5v4h-5zM4 6.5v5h5.5";

const HAVE_READY = [
  {
    mark: RECORDING,
    name: "A demo recording",
    what: "A screen recording of your product working with Databricks, from sign-in to result.",
  },
  {
    mark: DIAGRAM,
    name: "An architecture diagram",
    what: "One picture of how your product connects to Databricks: each service, how it signs in and where data goes.",
  },
] as const;

export function ValidationHome({ unreachable, onRetry, notice, onDismissNotice, onAskAgent }: ValidationHomeProps) {
  const titleRef = useRef<HTMLHeadingElement | null>(null);
  const heroRef = useRef<HTMLDivElement | null>(null);
  const stripRef = useRef<HTMLElement | null>(null);
  return (
    <>
      <main className="fp-home-main" aria-labelledby="validation-title" data-testid="validation-home">
        <div className="fp-home-hero">
          <div className="fp-home-col" ref={heroRef}>
            <h2 className="fp-home-title" id="validation-title" ref={titleRef}>
              <span>Show your product.</span> <span>Keep the proof.</span>
            </h2>
            <p className="fp-home-lede">
              PartyFact helps you prepare for Databricks partner validation. It gathers the proof that your product works
              with Databricks, and a Databricks partner engineer makes the final decision.
            </p>
            <div className="fp-home-actions">
              <button type="button" className="fp-next-action fp-val-ask" onClick={onAskAgent}>
                Ask the agent
                <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
                  <path d="M3 8h9M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                </svg>
              </button>
            </div>
          </div>
        </div>

        <section className="fp-home-strip" ref={stripRef} aria-labelledby="validation-list">
          <div className="fp-home-col">
            {unreachable && (
              <p className="fp-toast fp-val-toast" data-tone="err" role="alert">
                <span>Can&apos;t reach PartyFact.</span>
                <button type="button" className="fp-text-btn" onClick={onRetry}>
                  Try again
                </button>
              </p>
            )}
            {notice && (
              <p className="fp-toast fp-val-toast" data-tone={notice.tone} role="status">
                <span>{notice.text}</span>
                <button type="button" className="fp-icon-btn" aria-label="Dismiss" onClick={onDismissNotice}>
                  <CloseIcon size={13} />
                </button>
              </p>
            )}
            <div className="fp-val-head">
              <h3 className="fp-label" id="validation-list">
                Validations
              </h3>
              <p className="fp-val-none">No validations yet. Have these two things ready before you start.</p>
            </div>
            <ul className="fp-val-ready">
              {HAVE_READY.map(({ mark, name, what }) => (
                <li className="fp-val-item" key={name}>
                  <svg viewBox="0 0 16 16" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="1.25" aria-hidden="true" focusable="false">
                    <path d={mark} />
                  </svg>
                  <h4 className="fp-val-name">{name}</h4>
                  <p className="fp-val-what">{what}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>
      </main>
      <InteractiveGrid alignRef={titleRef} stopRef={stripRef} frameRef={heroRef} />
    </>
  );
}
