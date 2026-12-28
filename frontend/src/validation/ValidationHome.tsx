import { useRef, type ReactNode } from "react";
import { CloseIcon } from "../components/Icons";
import { InteractiveGrid } from "../floor/InteractiveGrid";
import { floorHash } from "../floor/floorRoute";
import { useFloorRoute } from "../floor/useFloorRoute";
import type { Notice } from "../state/useSession";
// Home's sheets first: this page is drawn on Home's column, grid and actions
import "../floor/floor.css";
import "../floor/home.styles.css";
import { NewValidation } from "./NewValidation";
import { ReviewedAgainst } from "./ReviewedAgainst";
import { TaskList } from "./TaskList";
import { useValidationList } from "./useValidation";
import { ValidationPage } from "./ValidationPage";
import "./validation.styles.css";
import "./screens.styles.css";

/**
 * The validation view (#378, #379): the list at `#validations`, one validation at
 * `#validations/<id>`, and a new one at `#validations/new`. With no validations the list says what
 * PartyFact does and what to have ready. Lava is one fill on each: its next step.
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
  /** The chat's card for the open validation; null when none is open. Must be stable. */
  onCard(card: ReactNode): void;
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

export function ValidationHome(props: ValidationHomeProps) {
  const route = useFloorRoute();
  const hrefOf = (validation?: string) => floorHash({ ...route, overlay: null, draft: undefined, validation });
  if (route.validation === "new") {
    return (
      <NewValidation
        draft={route.draft}
        listHref={hrefOf()}
        // In place of the form: Back from the new page goes to the list, not to a second start
        onCreated={(id) => route.replace({ ...route, overlay: null, draft: undefined, validation: id })}
      />
    );
  }
  if (route.validation) return <ValidationPage key={route.validation} id={route.validation} href={hrefOf(route.validation)} listHref={hrefOf()} onCard={props.onCard} />;
  return <List {...props} hrefOf={hrefOf} />;
}

function List({ hrefOf, ...props }: ValidationHomeProps & { hrefOf(validation?: string): string }) {
  const { view, error, read } = useValidationList();
  const { unreachable, onRetry, notice, onDismissNotice } = props;
  const newHref = hrefOf("new");
  if (view === null && !error) {
    return (
      <main className="fp-val-page" aria-busy="true" aria-label="Validations" data-testid="validation-home">
        <div className="fp-val-col">
          <p className="fp-val-note">Reading your validations…</p>
        </div>
      </main>
    );
  }
  if (view !== null && view.length === 0) return <FirstVisit {...props} newHref={newHref} />;
  return (
    <main className="fp-val-page" aria-labelledby="validation-title" data-testid="validation-home">
      <div className="fp-val-col">
        {(unreachable || error) && (
          <p className="fp-toast fp-val-toast" data-tone="err" role="alert">
            <span>Can&apos;t reach PartyFact.{view && " This is what we last read."}</span>
            <button type="button" className="fp-text-btn" onClick={() => { onRetry(); read(); }}>Try again</button>
          </p>
        )}
        {notice && <NoticeLine notice={notice} onDismiss={onDismissNotice} />}
        {view === null ? <h2 className="fp-val-name-big" id="validation-title">Your validations</h2> : <TaskList tasks={view} hrefOf={hrefOf} newHref={newHref} />}
      </div>
    </main>
  );
}

function NoticeLine({ notice, onDismiss }: { notice: Notice; onDismiss(): void }) {
  return (
    <p className="fp-toast fp-val-toast" data-tone={notice.tone} role="status">
      <span>{notice.text}</span>
      <button type="button" className="fp-icon-btn" aria-label="Dismiss" onClick={onDismiss}>
        <CloseIcon size={13} />
      </button>
    </p>
  );
}

function FirstVisit({ unreachable, onRetry, notice, onDismissNotice, onAskAgent, newHref }: ValidationHomeProps & { newHref: string }) {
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
            <ReviewedAgainst type={null} />
            <div className="fp-home-actions">
              <a className="fp-val-lava fp-val-ask" href={newHref}>
                Start a validation
                <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
                  <path d="M3 8h9M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                </svg>
              </a>
              <button type="button" className="fp-val-quiet fp-val-ask" onClick={onAskAgent}>
                Ask the agent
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
            {notice && <NoticeLine notice={notice} onDismiss={onDismissNotice} />}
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
