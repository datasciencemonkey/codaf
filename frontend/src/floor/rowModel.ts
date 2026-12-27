import type { ApprovalView, RunView } from "../api/types";
import type { Receipt } from "../state/useApprovals";
import { TITLES, verbWord } from "./approvalText";
import { bubbleOf, chatWord } from "./chatModel";
import { beltOf, type BeltModel } from "./conveyorModel";
import { runMark } from "./runState";
import { ordinal, repoLabel, trackOf, type GitHubState } from "./runsModel";
import type { MarkKind } from "./StateMark";

/**
 * One row anatomy for every list of runs (#293): Needs you, Working, Shipped, Stopped, the
 * receipts, the repo lanes and the Archive. A row has seven slots, always in this order:
 *
 *   number · status glyph · owner/repo · what · state or track · links · time · actions
 *
 * Each source fills the same slots; a section differs only in which ones it fills and in its
 * density (`open`: state, links and actions take a second line; `line`: the whole row is one).
 * On screen the time closes the head line, so every row's time is in one column, and the
 * actions close the second line (in `line` density they stand just before the time).
 * Pure: `Row.tsx` draws exactly what this returns.
 */

export type RowGlyph =
  /** A run that is really working: the conveyor. */
  | { kind: "belt"; belt: BeltModel }
  /** Every other run: its state mark, with its word for the accessibility tree. */
  | { kind: "mark"; mark: MarkKind; word: string }
  /** A decision the owner made: a check, or a cross for Denied. */
  | { kind: "decision"; denied: boolean };

/**
 * `places`: Sandbox, Omni session and trace. `output`: the pull request, evidence and verdict.
 * `verdict`: the evidence pack's verdict alone (a stopped run has no pull request to show).
 * `chat`: the worker chat's (#316): its Omni link, its PRs, when it last pushed, why a push waits.
 */
export type RowLinks = "places" | "output" | "verdict" | "chat";

/**
 * `sign_in`, `connect_github` and `resume` lift a Gate hold (#302); the rest act on the run.
 * `message` opens Message the worker (#317); `close` ends an open chat (#316).
 */
export type RowAction = "sign_in" | "connect_github" | "resume" | "message" | "cancel" | "close" | "retry" | "restore" | "delete";

/**
 * What lifts the hold on a queued run (`RunView.held_reason`, #302), when the owner can: signing
 * in again, connecting GitHub (not where this install has no GitHub to connect), resuming runs.
 * Every other check waits on something the owner cannot press.
 */
export function holdAction(run: Partial<Pick<RunView, "held_reason">>, github?: GitHubState | null): Extract<RowAction, "sign_in" | "connect_github" | "resume"> | null {
  switch (run.held_reason?.check) {
    case "auth_runway":
      return "sign_in";
    case "connect_github":
      return github === "not_set_up" ? null : "connect_github";
    case "paused":
      return "resume";
    default:
      return null;
  }
}

export interface RowModel {
  density: "open" | "line";
  /** The bay number; null when the row has no run yet. */
  seq: number | null;
  glyph: RowGlyph;
  /** `owner/name`; null inside a repo lane, or when there is none. */
  repo: string | null;
  /** What the run checks, what is asked, or what was decided. */
  what: string;
  /** `what` is text an agent could have written: drawn as text nodes, hidden characters shown. */
  agentWritten: boolean;
  /** The station track, the state in words, or nothing where the section already says it. */
  state: { kind: "track" } | { kind: "word"; word: string } | null;
  links: RowLinks[];
  /** When, relative ("2m ago") or as a wall-clock time ("14:02"), with a leading word if any. */
  time: { at: string | null; label: string | null; as: "relative" | "clock" };
  actions: RowAction[];
}

export type RunSection = "working" | "shipped" | "stopped" | "archived";

type RowRun = Pick<
  RunView,
  | "seq" | "repo" | "intent" | "title" | "state" | "stage" | "queue_position" | "event_count" | "last_event_at" | "ended_at"
  | "attempt" | "needs_you" | "agent" | "can_cancel" | "can_retry" | "archived_at" | "chain_run_ids"
> &
  Partial<Pick<RunView, "held_reason" | "chat" | "pr">>;

/** A run's row, as its section draws it. */
export function runRow(
  run: RowRun,
  section: RunSection,
  {
    now,
    showRepo = true,
    github,
    unreachable = false,
    attempts = run.chain_run_ids?.length ?? 1,
  }: {
    now: number;
    showRepo?: boolean;
    /** `ConnectionsView.github.state`: whether a run held for GitHub can offer Connect. */
    github?: GitHubState | null;
    /** PartyFact can't be reached: the view is the last good read, so no belt moves on it. */
    unreachable?: boolean;
    /** How many attempts the row stands for, when the list knows better than the run's own chain. */
    attempts?: number;
  }
): RowModel {
  const working = section === "working" ? beltOf(run, now) : null;
  // The Floor cannot know a run still works on a view it could not re-read
  const belt = working && unreachable ? { ...working, moving: false } : working;
  const track = trackOf(run, now);
  // An archived run waits for nothing: the Floor's "Waiting for you" is a stop there
  const mark = section === "archived" && run.state === "needs_human" ? ({ mark: "stopped", word: "Stopped" } as const) : runMark(run);
  const base = {
    seq: run.seq,
    glyph: belt ? ({ kind: "belt", belt } as const) : ({ kind: "mark", ...mark } as const),
    repo: showRepo ? repoLabel(run.repo) : null,
    what: run.title ?? run.intent,
    agentWritten: true,
  };
  const lift = section === "working" ? holdAction(run, github) : null;
  const chat = { state: run.state, pr: run.pr ?? null, chat: run.chat ?? null };
  const message = section !== "archived" && bubbleOf(chat) ? (["message"] as const) : [];
  const actions: RowAction[] = [...(lift ? [lift] : []), ...message, ...(run.can_cancel ? (["cancel"] as const) : []), ...(run.can_retry ? (["retry"] as const) : [])];
  const open = section === "archived" ? null : chatWord(chat);
  if (open) {
    // An open chat (#316): its own words, wherever it is listed. The glyph says what the run
    // left (a ring for no changes), or the working mark while the worker writes a reply (never
    // the conveyor: the run itself is not working)
    const glyph = run.chat?.worker_busy
      ? ({ mark: "working", word: "Worker replying" } as const)
      : run.pr
        ? ({ mark: "shipped", word: "Shipped" } as const)
        : ({ mark: "queued", word: "No changes" } as const);
    return {
      ...base,
      glyph: { kind: "mark", ...glyph },
      density: "open",
      state: { kind: "word", word: open },
      links: ["chat"],
      time: { at: run.last_event_at ?? run.ended_at, label: null, as: "relative" },
      actions: [...message, ...(run.chat?.state === "open" ? (["close"] as const) : [])],
    };
  }
  // A closed chat keeps its read-only transcript among the run's links
  const transcript = run.chat?.state === "closed" ? (["chat"] as const) : [];
  switch (section) {
    case "working":
      return {
        ...base,
        density: "open",
        state: { kind: "track" },
        links: ["places"],
        time: { at: run.last_event_at, label: null, as: "relative" },
        actions,
      };
    case "shipped":
      // The section is the word and the pull request says the rest; a later attempt says which
      return {
        ...base,
        density: "line",
        state: run.attempt >= 2 ? { kind: "word", word: `${ordinal(run.attempt)} try` } : null,
        links: ["output", ...transcript],
        time: { at: run.ended_at ?? run.last_event_at, label: null, as: "relative" },
        actions: [],
      };
    case "stopped":
      return {
        ...base,
        density: "line",
        state: { kind: "word", word: track.caption },
        links: ["verdict"],
        time: { at: run.ended_at ?? run.last_event_at, label: null, as: "relative" },
        actions,
      };
    case "archived":
      return {
        ...base,
        density: "open",
        state: { kind: "word", word: attempts > 1 ? `${mark.word} · ${attempts} attempts` : mark.word },
        links: ["output"],
        time: { at: run.archived_at ?? null, label: "Archived", as: "relative" },
        actions: ["restore", "delete"],
      };
  }
}

const WAITING = { kind: "mark", mark: "waiting", word: "Waiting for you" } as const;

/** A decision that waits for the owner: the head of its card in Needs you. */
export function askRow(approval: Pick<ApprovalView, "kind" | "seq" | "repo" | "created_at">): RowModel {
  return {
    density: "open",
    seq: approval.seq,
    glyph: WAITING,
    repo: approval.repo ? repoLabel(approval.repo) : null,
    what: TITLES[approval.kind],
    agentWritten: false,
    state: null,
    links: [],
    time: { at: approval.created_at, label: null, as: "relative" },
    actions: [],
  };
}

/** A run that stopped and can be tried again: the head of its card in Needs you. */
export function stoppedAskRow(run: Pick<RunView, "seq" | "repo" | "ended_at" | "last_event_at">): RowModel {
  return {
    density: "open",
    seq: run.seq,
    glyph: WAITING,
    repo: repoLabel(run.repo),
    what: "Run stopped",
    agentWritten: false,
    state: null,
    links: [],
    time: { at: run.ended_at ?? run.last_event_at, label: null, as: "relative" },
    actions: [],
  };
}

/** A decision the owner made: one line where its card was. */
export function receiptRow(receipt: Receipt): RowModel {
  return {
    density: "line",
    seq: receipt.seq,
    glyph: { kind: "decision", denied: receipt.verb === "denied" },
    repo: null,
    what: receipt.subject,
    agentWritten: receipt.agentWritten,
    state: { kind: "word", word: verbWord(receipt.verb) },
    links: [],
    time: { at: new Date(receipt.at).toISOString(), label: null, as: "clock" },
    actions: [],
  };
}
