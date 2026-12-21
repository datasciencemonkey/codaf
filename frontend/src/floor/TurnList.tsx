import { Fragment, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { A2UISurface, type A2UIComponentNode, type A2UIEnvelope } from "../a2ui/A2UISurface";
import { envelopeOf } from "../api/conversation";
import type { RunView, TurnView } from "../api/types";
import { formatElapsed } from "./agentPanelModel";
import { bayNumber } from "./floorModel";
import "./turn.styles.css";

/**
 * The conversation in the agent panel (Floorplan spec §2.5): the owner's words and the agent's
 * replies, oldest at the top. A reply is drawn by `A2UISurface`; the approvals it raised are
 * native cards from `renderApproval` (D6: never A2UI actions), and the runs it started are
 * chips that focus their bay.
 *
 * In flight: the step label and a mono elapsed timer until the first chunk, then a caret at the
 * end of the reply while it streams. Each new chunk fades in (CSS, none under reduced motion).
 *
 * One long conversation: only the newest `cap` turns are mounted. "Show earlier messages" (or
 * scrolling to the top) mounts the older ones already loaded, then asks for the next page. A new
 * message from the owner trims the window back to the newest `cap`.
 */
export interface TurnListProps {
  turns: TurnView[];
  /** Epoch ms, for the elapsed timer. */
  now: number;
  workspaceHost: string;
  /** For the run chips' bay numbers. */
  runs: RunView[];
  hasOlder: boolean;
  loadingOlder: boolean;
  onLoadOlder(): void;
  onFocusRun(runId: string): void;
  onRetry(turnId: string): void;
  onAction(envelope: A2UIEnvelope, action: string, payload: Record<string, unknown>): void;
  /** A reply's control named an action the catalog doesn't allow (a retired one, #269). */
  onUnavailable?(action: string): void;
  /** The native card for an approval a turn raised. */
  renderApproval(approvalId: string): ReactNode;
  /** The most turns mounted at once (more only while the owner reads back). */
  cap?: number;
  /** An earlier conversation (#303): nothing to try again, the panel has the current one. */
  readOnly?: boolean;
}

export const MOUNTED_TURNS = 120;
/** Older turns mounted per "Show earlier messages". */
const REVEAL_STEP = 50;
/** Within this many px of an edge counts as at it. */
const EDGE_PX = 48;

const dayOf = (iso: string) => new Date(iso).toDateString();

function dayLabel(iso: string, now: number): string {
  const day = new Date(iso);
  const today = new Date(now);
  if (day.toDateString() === today.toDateString()) return "Today";
  if (day.toDateString() === new Date(now - 86_400_000).toDateString()) return "Yesterday";
  return day.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

/**
 * The reply without a card title that only repeats the owner's words (the main agent titles its
 * card with the prompt), so the conversation says each thing once.
 */
function withoutEcho(envelope: A2UIEnvelope, echo: string | null): A2UIEnvelope {
  const [root, ...rest] = envelope.message.updateComponents?.components ?? [];
  const title = root?.component === "Card" ? root.props?.title : undefined;
  if (!echo || typeof title !== "string" || title.trim() !== echo.trim()) return envelope;
  const { title: _echo, ...props } = root.props ?? {};
  const components = [{ ...root, props }, ...rest];
  return { ...envelope, message: { ...envelope.message, updateComponents: { ...envelope.message.updateComponents!, components } } };
}

/**
 * PartyFact's own line before a Genie One answer (`agentbricks/prompt.py` `GENIE_PREAMBLE`,
 * #272): the backend, not the model, puts it first in the turn's progress cards and its final
 * card. Genie's own card, which stands in for the reply between the two, does not carry it.
 */
export const GENIE_PREAMBLE = "I'm going to gather context from Genie before I answer your question.";

/** The first block of words in a card, depth first: where PartyFact puts its own line. */
function firstWords(nodes: readonly A2UIComponentNode[], depth = 0): string | null {
  if (depth > 12) return null;
  for (const n of nodes) {
    if ((n.component === "Markdown" || n.component === "Text") && typeof n.props?.text === "string") return n.props.text;
    const inner = firstWords(n.children ?? [], depth + 1);
    if (inner !== null) return inner;
  }
  return null;
}

function AgentGlyph() {
  return (
    <svg className="fp-turn-glyph" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
      <circle cx="8" cy="8" r="5.25" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <circle cx="8" cy="8" r="2" fill="currentColor" />
    </svg>
  );
}

function AgentTurn({
  turn,
  echo,
  now,
  last,
  props,
}: {
  turn: TurnView;
  /** The owner's words this turn answers. */
  echo: string | null;
  now: number;
  last: boolean;
  props: TurnListProps;
}) {
  const served = envelopeOf(turn.surface);
  const envelope = served ? withoutEcho(served, echo) : null;
  const streaming = turn.status === "streaming";
  const started = Date.parse(turn.started_at ?? turn.created_at);
  // Once the turn has said it is asking Genie One, the line stays in the turn (#269), above a
  // card that doesn't say it (Genie's own), and once only when the card does (the final one)
  // (only from a card's leading block, never from words inside a reply)
  const saysGenie =
    envelope !== null && (firstWords(envelope.message.updateComponents?.components ?? []) ?? "").startsWith(GENIE_PREAMBLE);
  const [askedGenie, setAskedGenie] = useState(false);
  useEffect(() => {
    if (saysGenie) setAskedGenie(true);
  }, [saysGenie]);
  const keepGenieLine = askedGenie && !saysGenie && envelope !== null;
  return (
    <li className="fp-turn" data-kind="agent" data-status={turn.status}>
      <AgentGlyph />
      <div className="fp-turn-body">
        {keepGenieLine && <p className="fp-turn-lead">{GENIE_PREAMBLE}</p>}
        {envelope ? (
          <div className="fp-turn-surface" data-streaming={streaming || undefined}>
            <A2UISurface
              envelope={envelope}
              workspaceHost={props.workspaceHost}
              onAction={(action, payload) => props.onAction(served!, action, payload)}
              onUnavailable={props.onUnavailable}
            />
            {streaming && <span className="fp-caret" aria-hidden="true" />}
          </div>
        ) : streaming ? (
          <p className="fp-turn-wait" role="status">
            <span className="fp-visually-hidden">The agent is working. </span>
            <span>{turn.activity ?? "Thinking"}</span>
            <span className="fp-data" aria-hidden="true">
              {" · "}
              {formatElapsed(now - started)}
            </span>
          </p>
        ) : turn.surface !== null ? (
          <p className="fp-turn-error">This reply couldn't be shown.</p>
        ) : null}
        {turn.status === "error" && (
          <div className="fp-turn-error" role="alert">
            <span>{turn.error ?? "Couldn't finish that reply. Try again."}</span>
            {last && !props.readOnly && (
              <button type="button" className="fp-text-btn" onClick={() => props.onRetry(turn.turn_id)}>
                Try again
              </button>
            )}
          </div>
        )}
        {turn.approval_ids.length > 0 && (
          <div className="fp-turn-approvals">
            {turn.approval_ids.map((id) => (
              <Fragment key={id}>{props.renderApproval(id)}</Fragment>
            ))}
          </div>
        )}
        {turn.run_ids.length > 0 && (
          <p className="fp-turn-runs">
            {turn.run_ids.map((id) => {
              const run = props.runs.find((r) => r.run_id === id);
              const bay = bayNumber(run?.seq);
              // Started from this turn but held for the secure-code sign-in (#272): it can't start yet
              const signIn = run?.state === "queued" && run.needs_you?.reason === "sign_in";
              return (
                <Fragment key={id}>
                  <button type="button" className="fp-run-chip" onClick={() => props.onFocusRun(id)}>
                    {bay ? `Run ${bay}` : "Run"}
                    <span aria-hidden="true"> ↗</span>
                  </button>
                  {signIn && <span className="fp-turn-run-note">Sign in to start</span>}
                </Fragment>
              );
            })}
          </p>
        )}
      </div>
    </li>
  );
}

export function TurnList(props: TurnListProps) {
  const { turns, now, hasOlder, loadingOlder, onLoadOlder, cap = MOUNTED_TURNS } = props;
  const scroller = useRef<HTMLDivElement | null>(null);
  // Older turns mounted above the newest `cap`, while the owner reads back
  const [revealed, setRevealed] = useState(0);
  const askedOlder = useRef<number | null>(null);
  const start = Math.max(0, turns.length - cap - revealed);
  const mounted = turns.slice(start);

  // The owner sent a new message: back to the newest `cap`
  const lastOwner = [...turns].reverse().find((t) => t.role === "owner")?.turn_id ?? null;
  const seenOwner = useRef(lastOwner);
  if (seenOwner.current !== lastOwner) {
    seenOwner.current = lastOwner;
    if (revealed !== 0) setRevealed(0);
  }

  // A page fetched for "Show earlier messages" is mounted when it lands
  useEffect(() => {
    if (askedOlder.current === null || turns.length <= askedOlder.current) return;
    const added = turns.length - askedOlder.current;
    askedOlder.current = null;
    setRevealed((r) => r + added);
  }, [turns.length]);

  const showEarlier = () => {
    if (start > 0) setRevealed((r) => r + Math.min(REVEAL_STEP, start));
    else if (hasOlder && !loadingOlder) {
      askedOlder.current = turns.length;
      onLoadOlder();
    }
  };

  // Keep the reader where they are: pinned to the newest turn unless they scrolled up, and
  // anchored on the same turn when older ones mount above it
  const firstId = mounted[0]?.turn_id ?? null;
  const layout = useRef({ firstId, height: 0, atBottom: true });
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const prev = layout.current;
    if (prev.firstId !== null && prev.firstId !== firstId && el.scrollHeight > prev.height && !prev.atBottom) {
      el.scrollTop += el.scrollHeight - prev.height;
    } else if (prev.atBottom) {
      el.scrollTop = el.scrollHeight;
    }
    layout.current = { firstId, height: el.scrollHeight, atBottom: prev.atBottom };
  });

  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    layout.current.atBottom = el.scrollHeight - el.scrollTop - el.clientHeight <= EDGE_PX;
    layout.current.height = el.scrollHeight;
    if (el.scrollTop <= EDGE_PX && el.scrollHeight > el.clientHeight && (start > 0 || hasOlder)) showEarlier();
  };

  const lastId = turns.at(-1)?.turn_id;
  return (
    <div className="fp-turns-scroll" ref={scroller} onScroll={onScroll}>
      {(start > 0 || hasOlder) && (
        <button type="button" className="fp-text-btn fp-turns-earlier" disabled={loadingOlder} onClick={showEarlier}>
          {loadingOlder ? "Loading earlier messages…" : "Show earlier messages"}
        </button>
      )}
      <ol className="fp-turns" aria-label="Conversation">
        {mounted.map((turn, i) => {
          const divider = i === 0 || dayOf(mounted[i - 1].created_at) !== dayOf(turn.created_at);
          return (
            <Fragment key={turn.turn_id}>
              {divider && (
                <li className="fp-turn-day" data-kind="day">
                  <span className="fp-label">{dayLabel(turn.created_at, now)}</span>
                </li>
              )}
              {turn.role === "owner" ? (
                <li className="fp-turn" data-kind="owner">
                  <span className="fp-turn-who" aria-hidden="true">
                    you
                  </span>
                  <p className="fp-turn-text">
                    <span className="fp-visually-hidden">You: </span>
                    {turn.text}
                  </p>
                </li>
              ) : (
                <AgentTurn
                  turn={turn}
                  echo={mounted[i - 1]?.role === "owner" ? mounted[i - 1].text : null}
                  now={now}
                  last={turn.turn_id === lastId}
                  props={props}
                />
              )}
            </Fragment>
          );
        })}
      </ol>
    </div>
  );
}
