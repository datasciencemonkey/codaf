import { useRef } from "react";
import { CloseIcon } from "../components/Icons";
import type { Notice } from "../state/useSession";
import type { ConnectionsSummary } from "./connectionsText";
import { homeConnections, type HomeCounts } from "./homeModel";
import { InteractiveGrid } from "./InteractiveGrid";
import type { NextAction, NextLine } from "./nextLine";
import { MarkShape, type MarkKind } from "./StateMark";
// The Floor's sheet first: Home builds on its button reset and its tokens
import "./floor.css";
import "./home.styles.css";

/**
 * Home (#271): the cover sheet of the Floorplan's drawing set. The plan's grid wakes under the
 * pointer; one line says what PartyFact does; a title strip at the foot carries what the Floor
 * reads right now (the Next line, the three counts, both sign-ins). The bare URL opens it (#301),
 * and so do the brand and ⌘K.
 *
 * It reads nothing itself: FloorShell hands it the Floor's own Next line, counts and
 * connections, so Home and the Floor can never disagree. Lava is one fill, Open the Floor; while
 * the first-run walkthrough's stage is up it reads Start the walkthrough (the stage is the Floor).
 * FloorShell also owns the stage it draws in (`.fp-stage.fp-home`), one element for both pages,
 * so the agent panel's dim and inert carry across a switch; the grid fills that stage.
 */
export interface HomeProps {
  line: NextLine;
  counts: HomeCounts;
  connections: ConnectionsSummary;
  /** The one notice on screen (an action's outcome), shown under the Next line as on the Floor. */
  notice: Notice | null;
  /** The Floor's hash, keeping the filter, the grouping and a development fake. */
  floorHref: string;
  /** The first-run walkthrough's stage is on the Floor (no owner message yet): the link names it. */
  walkthrough: boolean;
  /** The Next line's own action, done in place (sign in, connect, try again, resume). */
  onAction(kind: NextAction): void;
  onDismissNotice(): void;
  onOpenConnections(): void;
  /** Opens the agent's composer. */
  onAskAgent(): void;
}

const COUNTS: { key: "needsYou" | "working" | "shipped"; label: string; mark: MarkKind }[] = [
  { key: "needsYou", label: "Needs you", mark: "waiting" },
  { key: "working", label: "Working", mark: "working" },
  { key: "shipped", label: "Shipped", mark: "shipped" },
];

function Figure({ value, state }: { value: number | null; state: HomeCounts["state"] }) {
  if (value !== null) return <>{value}</>;
  return (
    <>
      <span aria-hidden="true">—</span>
      <span className="fp-visually-hidden">{state === "checking" ? "Checking" : "Unknown"}</span>
    </>
  );
}

export function Home({
  line,
  counts,
  connections,
  notice,
  floorHref,
  walkthrough,
  onAction,
  onDismissNotice,
  onOpenConnections,
  onAskAgent,
}: HomeProps) {
  const titleRef = useRef<HTMLHeadingElement | null>(null);
  const heroRef = useRef<HTMLDivElement | null>(null);
  const stripRef = useRef<HTMLElement | null>(null);
  const words = homeConnections(connections);
  // Lava is Open the Floor's alone: the Next line's own action is a quiet word here, and its
  // "Review" is the Floor itself
  const action = line.action && line.action.kind !== "review" ? line.action : null;
  // A line with no button of its own (the walkthrough's "Connect …" step) still offers the
  // sign-in it names: the Connections popover, where both are done
  const connect = line.action === null ? connections.need : null;

  return (
    <>
      <main className="fp-home-main" aria-labelledby="fp-home-title" data-testid="home">
        <div className="fp-home-hero">
          <div className="fp-home-col" ref={heroRef}>
            <h2 className="fp-home-title" id="fp-home-title" ref={titleRef}>
              <span>Say what to validate.</span> <span>Get a pull request.</span>
            </h2>
            <p className="fp-home-lede">
              PartyFact is your partner validation factory. The agent drafts each run from your words; every run you
              approve works in its own Databricks Sandbox and comes back as a pull request.
            </p>
            <div className="fp-home-actions">
              <a className="fp-home-open" href={floorHref}>
                {walkthrough ? "Start the walkthrough" : "Open the Floor"}
                <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
                  <path d="M3 8h9M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                </svg>
              </a>
              <button type="button" className="fp-home-ask" onClick={onAskAgent}>
                Tell the agent what to validate
                <kbd className="fp-kbd" aria-hidden="true">
                  ⌘J
                </kbd>
              </button>
            </div>
          </div>
        </div>

        <section className="fp-home-strip" ref={stripRef} aria-label="Right now">
          <div className="fp-home-col">
            <div className="fp-home-next" data-testid="home-next">
              <span className="fp-label fp-home-next-label">Next</span>
              <p className="fp-home-next-text" aria-live="polite">
                {line.text}
              </p>
              {action ? (
                <button type="button" className="fp-text-btn fp-home-next-action" onClick={() => onAction(action.kind)}>
                  {action.label}
                </button>
              ) : (
                connect && (
                  <button
                    type="button"
                    className="fp-text-btn fp-home-next-action"
                    aria-haspopup="dialog"
                    onClick={onOpenConnections}
                  >
                    {connect}
                  </button>
                )
              )}
            </div>
            {notice && (
              <p className="fp-toast fp-home-toast" data-tone={notice.tone} role="status">
                <span>{notice.text}</span>
                <button type="button" className="fp-icon-btn" aria-label="Dismiss" onClick={onDismissNotice}>
                  <CloseIcon size={13} />
                </button>
              </p>
            )}
            <dl className="fp-home-counts" data-state={counts.state}>
              {COUNTS.map(({ key, label, mark }) => (
                <div className="fp-home-count" key={key}>
                  <dt className="fp-label fp-home-count-label">
                    <svg
                      className="fp-home-mark"
                      viewBox="0 0 16 16"
                      width="16"
                      height="16"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.5"
                      aria-hidden="true"
                      focusable="false"
                    >
                      <MarkShape mark={mark} />
                    </svg>
                    {label}
                  </dt>
                  <dd className="fp-home-figure">
                    <Figure value={counts[key]} state={counts.state} />
                  </dd>
                </div>
              ))}
              <div className="fp-home-count fp-home-conns">
                <dt className="fp-label fp-home-count-label">Connections</dt>
                <dd className="fp-home-conns-value">
                  <button
                    type="button"
                    className="fp-home-conns-btn"
                    aria-label={`Connections: Databricks ${words.databricks}, GitHub ${words.github}`}
                    aria-haspopup="dialog"
                    onClick={onOpenConnections}
                  >
                    <span className="fp-home-conn">
                      <span className="fp-home-dot" data-state={connections.databricks} aria-hidden="true" />
                      <span className="fp-home-conn-name">Databricks</span>
                      <span className="fp-home-conn-word">{words.databricks}</span>
                    </span>
                    <span className="fp-home-conn">
                      <span className="fp-home-dot" data-state={connections.github} aria-hidden="true" />
                      <span className="fp-home-conn-name">GitHub</span>
                      <span className="fp-home-conn-word">{words.github}</span>
                    </span>
                    {/* The top bar's popover caret: this opens the same Connections */}
                    <svg className="fp-home-conns-caret" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
                      <path d="M2.5 4 5 6.5 7.5 4" fill="none" stroke="currentColor" strokeWidth="1.25" />
                    </svg>
                  </button>
                </dd>
              </div>
            </dl>
          </div>
        </section>
      </main>
      {/* After the content it aligns to (see InteractiveGrid), and drawn under it */}
      <InteractiveGrid alignRef={titleRef} stopRef={stripRef} frameRef={heroRef} />
    </>
  );
}
