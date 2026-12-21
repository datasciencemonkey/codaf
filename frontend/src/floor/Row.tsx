import type { HTMLAttributes, ReactNode, Ref } from "react";
import type { RunView } from "../api/types";
import { AgentText } from "./AgentText";
import { clock } from "./approvalText";
import { Conveyor } from "./Conveyor";
import { bayNumber } from "./floorModel";
import type { RowModel } from "./rowModel";
import { formatRelativeTime } from "./runText";
import { StateMark } from "./StateMark";
import "./row.styles.css";

/**
 * The one row every list of runs is made of (#293): Needs you's cards and receipts, the Working
 * bays, the Shipped and Stopped ledger, the repo lanes and the Archive. `RowFrame` lays the
 * seven slots of `rowModel` on one grid, so the number, the glyph, the title and the time each
 * stand in one column down the whole Floor:
 *
 *   number | glyph | owner/repo · what                      | time
 *                  | state or track · links ........ actions
 *                  | body (a card's ask, a focused bay's detail)
 *
 * `line` density folds the second line into the first (the ledger and the receipts). A section
 * adds its emphasis with its own class (a card's frame, a bay's focus); the anatomy stays here.
 */

export interface RowFrameProps extends Omit<HTMLAttributes<HTMLElement>, "children"> {
  /** A list item, or an article for a card (which sits inside its own item). */
  as?: "li" | "article";
  ref?: Ref<HTMLElement>;
  density: RowModel["density"];
  number: ReactNode;
  glyph: ReactNode;
  /** `owner/repo · what`: a button that opens the run, a card's heading, or plain text. */
  what: ReactNode;
  when: ReactNode;
  state?: ReactNode;
  links?: ReactNode;
  actions?: ReactNode;
  /** Under the title: a card's ask and its controls, a focused bay's detail. */
  body?: ReactNode;
  /** Anything else the row owns that takes no slot (the ship's sweep). */
  children?: ReactNode;
}

export function RowFrame({ as: Tag = "li", ref, density, className, number, glyph, what, when, state, links, actions, body, children, ...rest }: RowFrameProps) {
  const meta = Boolean(state || links || actions);
  return (
    <Tag ref={ref as Ref<HTMLLIElement>} className={className ? `fp-row ${className}` : "fp-row"} data-density={density} {...rest}>
      <span className="fp-row-num">{number}</span>
      <span className="fp-row-glyph">{glyph}</span>
      <div className="fp-row-what">{what}</div>
      {meta && (
        <div className="fp-row-meta">
          {state && <span className="fp-row-state">{state}</span>}
          {links && <span className="fp-row-links">{links}</span>}
          {actions && <span className="fp-row-acts">{actions}</span>}
        </div>
      )}
      <span className="fp-row-when">{when}</span>
      {body && <div className="fp-row-body">{body}</div>}
      {children}
    </Tag>
  );
}

/** The bay number, mono; "Run" is there for a screen reader. A dash when there is no run yet. */
export function RowNumber({ seq }: { seq: number | null }) {
  const n = bayNumber(seq);
  return n ? (
    <span className="fp-bay">
      <span className="fp-visually-hidden">Run </span>
      {n}
    </span>
  ) : (
    <span className="fp-bay" aria-hidden="true">
      —
    </span>
  );
}

/** The status glyph: the conveyor, a state mark, or the check or cross of a decision made. */
export function RowGlyph({
  glyph,
  agent,
  size,
  seq,
}: {
  glyph: RowModel["glyph"];
  agent?: RunView["agent"];
  size?: "row" | "bay";
  /** The bay number: it sets the conveyor's phase, so belts in a list do not move in step. */
  seq?: number | null;
}) {
  switch (glyph.kind) {
    case "belt":
      // Decoration: a working row's track says the same in words
      return <Conveyor belt={glyph.belt} agent={agent ?? "claude"} size={size} offset={seq ?? 0} />;
    case "mark":
      return <StateMark mark={glyph.mark} word={glyph.word} showWord={false} />;
    case "decision":
      return (
        <svg className="fp-row-decision" data-denied={glyph.denied || undefined} viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
          {glyph.denied ? <path d="M4.5 4.5 11.5 11.5M11.5 4.5 4.5 11.5" /> : <path d="M3.5 8.5 6.5 11.5 12.5 4.5" />}
        </svg>
      );
  }
}

/** `owner/repo · what`. The repo is left out inside a lane; agent-writable text is text nodes. */
export function RowWhat({ row, title }: { row: Pick<RowModel, "repo" | "what" | "agentWritten">; title?: string }) {
  return (
    <>
      {row.repo && (
        <span className="fp-run-repo" title={title}>
          {row.repo}
        </span>
      )}
      {row.repo && <span className="fp-run-sep">{" · "}</span>}
      <span className="fp-run-what">{row.agentWritten ? <AgentText text={row.what} /> : row.what}</span>
    </>
  );
}

/** When: "2m ago", "Archived 2h ago" or a wall-clock "14:02". A dash when it is not known. */
export function RowTime({ time, now }: { time: RowModel["time"]; now: number }) {
  if (!time.at) return <span className="fp-run-when">—</span>;
  const text = time.as === "clock" ? clock(Date.parse(time.at)) : formatRelativeTime(time.at, now);
  if (!text) return <span className="fp-run-when">—</span>;
  return (
    <time className="fp-run-when" dateTime={time.at}>
      {time.label ? `${time.label} ${text}` : text}
    </time>
  );
}
