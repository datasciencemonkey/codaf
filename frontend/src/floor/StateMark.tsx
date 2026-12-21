/**
 * A run's state as a shape plus a word (Floorplan spec §2.3): colour is never the only signal.
 * The marks are drawn, one 1.5 px stroke on a 16 px grid, so they match the icon set.
 */
export type MarkKind =
  | "queued"
  | "starting"
  | "working"
  | "publishing"
  | "waiting"
  | "shipped"
  | "stopped"
  | "cancelled";

const BY_STATE: Record<string, { mark: MarkKind; word: string }> = {
  queued: { mark: "queued", word: "Queued" },
  dispatched: { mark: "starting", word: "Starting" },
  running: { mark: "working", word: "Working" },
  publishing: { mark: "publishing", word: "Publishing" },
  awaiting_input: { mark: "waiting", word: "Waiting for you" },
  needs_human: { mark: "waiting", word: "Waiting for you" },
  paused_auth: { mark: "waiting", word: "Waiting for you" },
  in_review: { mark: "shipped", word: "Shipped" },
  done: { mark: "shipped", word: "Shipped" },
  failed: { mark: "stopped", word: "Stopped" },
  cancelled: { mark: "cancelled", word: "Cancelled" },
  closed_unmerged: { mark: "cancelled", word: "Closed" },
};

export function stateMarkOf(state: string): { mark: MarkKind; word: string } {
  return BY_STATE[state] ?? { mark: "queued", word: state.replace(/_/g, " ") };
}

/** A wedge of the 5.25 circle from 12 o'clock, `turns` of a full turn, clockwise. */
function wedge(turns: number): string {
  const a = turns * 2 * Math.PI;
  const x = 8 + 5.25 * Math.sin(a);
  const y = 8 - 5.25 * Math.cos(a);
  return `M8 8 L8 2.75 A5.25 5.25 0 ${turns > 0.5 ? 1 : 0} 1 ${x.toFixed(2)} ${y.toFixed(2)} Z`;
}

/** The mark itself, on the 16 px grid (the station track draws the current station with it). */
export function MarkShape({ mark }: { mark: MarkKind }) {
  switch (mark) {
    case "queued":
      return <circle cx="8" cy="8" r="5.25" />;
    case "starting":
      return (
        <>
          <circle cx="8" cy="8" r="5.25" />
          <path d={wedge(0.25)} className="fp-mark-fill" />
        </>
      );
    case "working":
      return (
        <>
          <circle cx="8" cy="8" r="5.25" />
          <circle cx="8" cy="8" r="2.5" className="fp-mark-fill" />
        </>
      );
    case "publishing":
      return (
        <>
          <circle cx="8" cy="8" r="5.25" />
          <path d={wedge(0.75)} className="fp-mark-fill" />
        </>
      );
    case "waiting":
      return (
        <>
          <circle cx="8" cy="8" r="5.25" />
          <circle cx="8" cy="8" r="2.25" />
          {/* The your-turn ping (§4.2 #8): invisible at rest; the motion pass rings it once */}
          <circle cx="8" cy="8" r="5.25" className="fp-mark-ping" />
        </>
      );
    case "shipped":
      return <rect x="3.5" y="3.5" width="9" height="9" className="fp-mark-fill" />;
    case "stopped":
      return <rect x="5.5" y="3" width="5" height="10" className="fp-mark-fill" />;
    case "cancelled":
      return <rect x="4.25" y="4.25" width="7.5" height="7.5" />;
  }
}

export function StateMark({ mark, word, showWord = true }: { mark: MarkKind; word: string; showWord?: boolean }) {
  return (
    <span className="fp-mark" data-mark={mark}>
      <svg
        className="fp-mark-glyph"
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
      <span className={showWord ? "fp-mark-word" : "fp-visually-hidden"}>{word}</span>
    </span>
  );
}
