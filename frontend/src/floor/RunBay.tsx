import { useEffect, useId, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import type { RunView } from "../api/types";
import { formatRelativeTime } from "./runText";
import { CloseIcon } from "../components/Icons";
import { ArchiveAction, DetailActions } from "./ArchiveAction";
import { chatLive } from "./chatModel";
import { ChatLinks, CloseChat, type CloseChatHandler } from "./OpenChat";
import { RowFrame, RowGlyph, RowNumber, RowTime, RowWhat } from "./Row";
import { holdAction, runRow, type RowModel } from "./rowModel";
import { RunDetail } from "./RunDetail";
import { parseEvidence } from "../runs/evidence";
import { OutputLinks, RunLinks, Verdict } from "./RunLinks";
import { bayLabel, runMark, shortDuration, type GitHubState } from "./runsModel";
import { StationTrack } from "./StationTrack";
import { BubbleToggle, WorkerBubble, type MessageHandler } from "./WorkerBubble";
import "./runs.styles.css";

/**
 * A run on the Floor (Floorplan spec §2.3), on the one row every list shares (#293, `Row.tsx`).
 * Working, it is a bay: its number, its status glyph (the conveyor while it really works), the
 * repo and what it checks, when it last did something; under that its live station track, its
 * Sandbox and Omni session, and one action (Cancel while working, Try again once stopped).
 * Shipped or stopped, it is one line of the ledger: its pull request, evidence and verdict, or
 * where it stopped. Focused (`#floor/run/<id>`, click or Enter) it expands in place into
 * `RunDetail`; on a phone that is a full-screen sheet. Every agent-writable string is a text node.
 */

export interface BayHandlers {
  /** Focus this run (its id) or close it (null). */
  onFocus(runId: string | null): void;
  onCancel?(run: RunView): void;
  onRetry?(run: RunView): void;
  /** Lift a Gate hold (#302): sign in again, connect GitHub or resume runs, as the Next line does. */
  onLift?(kind: HoldLift): void;
  /** Archive the run with its attempt chain (#266); offered only when `can_archive`. */
  onArchive?(run: RunView): void;
  /** Close the run's open chat (#316). */
  onCloseChat?: CloseChatHandler;
  /** Message the run's worker (#317). */
  onMessage?: MessageHandler;
  /** A write for this run is in flight. */
  busy?: boolean;
}

export interface BayProps extends BayHandlers {
  run: RunView;
  now: number;
  allowedHosts: readonly string[];
  focused: boolean;
  /** Left out inside a repo lane, so what the run checks gets the room. */
  showRepo: boolean;
  /** The install's GitHub (`ConnectionsView.github.state`): whether a run held for it can offer Connect. */
  github?: GitHubState | null;
  /** The attempts this run retried or resumed, newest first: drawn inside its open bay (#293). */
  earlier?: readonly RunView[];
  /** PartyFact can't be reached: the conveyor holds, since the Floor cannot know (#293). */
  unreachable?: boolean;
}

/** The repo and what the run checks: the button that opens and closes the bay. */
export function BayOpen({
  run,
  row,
  focused,
  detailId,
  onFocus,
}: Pick<BayProps, "run" | "focused" | "onFocus"> & { row: Pick<RowModel, "repo" | "what" | "agentWritten">; detailId: string }) {
  return (
    <button
      type="button"
      className="fp-run-open"
      aria-expanded={focused}
      aria-controls={focused ? detailId : undefined}
      onClick={() => onFocus(focused ? null : run.run_id)}
    >
      <RowWhat row={row} title={run.repo} />
    </button>
  );
}

/** Focused: the state in a word, how long it has been at it, and the close button. */
export function BayStatus({ run, now, onFocus }: Pick<BayProps, "run" | "now" | "onFocus">) {
  // An open chat says what the run left (#316); "Chat in Omni" under the title says it is open
  const word = chatLive(run) ? (run.pr ? "Shipped" : "No changes") : runMark(run).word;
  const ended = run.ended_at ? formatRelativeTime(run.ended_at, now) : null;
  const since = Date.parse(run.started_at ?? run.created_at);
  const how = ended ?? (Number.isNaN(since) ? null : shortDuration(now - since));
  return (
    <span className="fp-run-when fp-run-when-focused">
      <span className="fp-run-status">{how ? `${word} · ${how}` : word}</span>
      <button type="button" className="fp-icon-btn" aria-label={`Close run ${bayLabel(run.seq)}`} onClick={() => onFocus(null)}>
        <CloseIcon size={14} />
      </button>
    </span>
  );
}

/** A pointer anywhere on the row opens it; controls, links and the open detail keep their own clicks. */
export function rowClick(runId: string, focused: boolean, onFocus: (id: string | null) => void) {
  return (e: MouseEvent<HTMLElement>) => {
    const target = e.target as Element;
    if (target.closest("a, button, input, select, textarea, summary, .fp-detail, .fp-bubble")) return;
    onFocus(focused ? null : runId);
  };
}

/**
 * Focus follows the bay: opening it moves focus into the detail and scrolls it into view;
 * closing it puts focus back on its open button, but only if focus was inside the bay (so
 * opening another bay never has this one steal focus back).
 */
export function useBayFocus(focused: boolean) {
  const rowRef = useRef<HTMLLIElement | null>(null);
  const detailRef = useRef<HTMLDivElement | null>(null);
  const was = useRef(false);
  useEffect(() => {
    const row = rowRef.current;
    if (focused) {
      row?.scrollIntoView?.({ block: "nearest" });
      detailRef.current?.focus({ preventScroll: true });
    } else if (was.current && row && (row.contains(document.activeElement) || document.activeElement === document.body)) {
      row.querySelector<HTMLButtonElement>(".fp-run-open")?.focus();
    }
    was.current = focused;
  }, [focused]);
  return { rowRef, detailRef };
}

export type HoldLift = NonNullable<ReturnType<typeof holdAction>>;

const LIFT_LABEL: Record<HoldLift, string> = { sign_in: "Sign in", connect_github: "Connect GitHub", resume: "Resume" };

/**
 * What lifts a queued run's hold (#302): the same sign-in, GitHub connection or resume as the
 * Next line's, on the bay that waits for it. Outlined in ink: Lava stays the Next line's.
 */
function LiftAction({ run, github, onLift }: Pick<BayProps, "run" | "github" | "onLift">): ReactNode {
  const lift = holdAction(run, github);
  if (!lift || !onLift) return null;
  return (
    <button type="button" className="fp-run-action" data-lift={lift} aria-label={`${LIFT_LABEL[lift]}: run ${bayLabel(run.seq)}`} onClick={() => onLift(lift)}>
      {LIFT_LABEL[lift]}
    </button>
  );
}

export function BayAction({ run, github, onLift, onCancel, onRetry, busy }: Pick<BayProps, "run" | "github" | "onLift" | "onCancel" | "onRetry" | "busy">): ReactNode {
  const n = bayLabel(run.seq);
  if (run.can_cancel && onCancel) {
    return (
      <>
        <LiftAction run={run} github={github} onLift={onLift} />
        <button type="button" className="fp-run-action" aria-label={`Cancel run ${n}`} disabled={busy} onClick={() => onCancel(run)}>
          Cancel
        </button>
      </>
    );
  }
  if (run.can_retry && onRetry) {
    return (
      <button type="button" className="fp-run-action" aria-label={`Try again: run ${n}`} disabled={busy} onClick={() => onRetry(run)}>
        Try again
      </button>
    );
  }
  return null;
}

/** The sections a run's row is drawn in on the Floor; each fills the same slots (`rowModel`). */
export type FloorSection = "working" | "shipped" | "stopped";

const FLIP_KIND: Record<FloorSection, string> = { working: "bay", shipped: "shipped", stopped: "stopped" };

export function RunRow({ section, run, now, allowedHosts, focused, showRepo, github, earlier, unreachable, onFocus, onLift, onCancel, onRetry, onArchive, onCloseChat, onMessage, busy }: BayProps & { section: FloorSection }) {
  const detailId = useId();
  const bubbleId = useId();
  const { rowRef, detailRef } = useBayFocus(focused);
  const [messaging, setMessaging] = useState(false);
  const field = useRef<HTMLTextAreaElement | null>(null);
  const row = runRow(run, section, { now, showRepo, github, unreachable });
  const canMessage = row.actions.includes("message") && Boolean(onMessage);
  const bubbleOpen = messaging && canMessage && !focused;
  useEffect(() => {
    if (bubbleOpen) field.current?.focus();
  }, [bubbleOpen]);
  const action = <BayAction run={run} github={github} onLift={onLift} onCancel={onCancel} onRetry={onRetry} busy={busy} />;
  const close = row.actions.includes("close") ? <CloseChat run={run} onClose={onCloseChat} busy={busy} /> : null;
  const offersAction = row.actions.some((a) => (a === "cancel" && onCancel) || (a === "retry" && onRetry) || (a === "close" && onCloseChat)) || canMessage;
  // Escape in the bubble folds it and gives focus back to the toggle
  const onBubbleKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    setMessaging(false);
    rowRef.current?.querySelector<HTMLButtonElement>(".fp-bubble-toggle")?.focus();
  };
  const links = focused
    ? []
    : [
        row.links.includes("places") && <RunLinks key="places" sandbox={run.sandbox} omniSession={run.omni_session} traceUrl={run.trace_url} allowedHosts={allowedHosts} />,
        row.links.includes("output") && <OutputLinks key="output" run={run} allowedHosts={allowedHosts} />,
        row.links.includes("verdict") && parseEvidence(run.evidence, run.run_id)?.status === "built" && <Verdict key="verdict" run={run} />,
        row.links.includes("chat") && <ChatLinks key="chat" run={run} allowedHosts={allowedHosts} />,
      ].filter(Boolean);
  return (
    <RowFrame
      ref={rowRef}
      className={section === "working" ? "fp-run fp-run-bay" : "fp-run"}
      // Focused, every row opens the same way: its head, then its detail
      density={focused ? "open" : row.density}
      data-run-id={run.run_id}
      data-flip={`run:${run.run_id}`}
      data-flip-kind={FLIP_KIND[section]}
      data-needs={section === "working" ? run.needs_you?.reason : undefined}
      data-state={run.state}
      data-agent={run.agent}
      data-focused={focused || undefined}
      data-chat={run.chat && run.chat.state !== "none" ? run.chat.state : undefined}
      onClick={rowClick(run.run_id, focused, onFocus)}
      number={<RowNumber seq={row.seq} />}
      glyph={<RowGlyph glyph={row.glyph} agent={run.agent} size={focused ? "bay" : "row"} seq={row.seq} />}
      what={<BayOpen run={run} row={row} focused={focused} detailId={detailId} onFocus={onFocus} />}
      when={focused ? <BayStatus run={run} now={now} onFocus={onFocus} /> : <RowTime time={row.time} now={now} />}
      state={
        focused || !row.state ? null : row.state.kind === "track" ? (
          <StationTrack run={run} now={now} />
        ) : (
          <span className="fp-row-word">{row.state.word}</span>
        )
      }
      links={links.length ? links : null}
      actions={
        !focused && offersAction ? (
          <>
            {canMessage && <BubbleToggle run={run} open={bubbleOpen} controls={bubbleId} onToggle={() => setMessaging((m) => !m)} />}
            {action}
            {close}
          </>
        ) : null
      }
      body={
        focused ? (
          <RunDetail
            id={detailId}
            ref={detailRef}
            run={run}
            now={now}
            allowedHosts={allowedHosts}
            earlier={earlier}
            onOpenRun={onFocus}
            onMessage={onMessage}
            onRetry={run.can_retry && onRetry ? () => onRetry(run) : undefined}
            action={
              // An open bay's actions, side by side: Cancel or Try again, Close (#316) and Archive (#266)
              <DetailActions>
                {action}
                {close}
                <ArchiveAction run={run} onArchive={onArchive} busy={busy} />
              </DetailActions>
            }
          />
        ) : bubbleOpen ? (
          <div className="fp-row-bubble" onKeyDown={onBubbleKey}>
            <WorkerBubble run={run} allowedHosts={allowedHosts} onSend={onMessage} id={bubbleId} fieldRef={field} />
          </div>
        ) : null
      }
    >
      {/* The ship's one Lava hairline (§4.2 #12): invisible at rest, swept once when the run lands */}
      {section === "shipped" && <span className="fp-ship-sweep" aria-hidden="true" />}
    </RowFrame>
  );
}

/** A run under Working: a bay. */
export function RunBay(props: BayProps) {
  return <RunRow {...props} section="working" />;
}
