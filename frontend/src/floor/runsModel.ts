import type { ConnectionsView, RepoSummary, RunStage, RunState, RunView } from "../api/types";
import { stateMarkOf, type MarkKind } from "./StateMark";

/**
 * The runs surface as pure data (Floorplan spec §2.3, #209): where a run is on its five
 * stations and what that says in words, the repo chips and lanes (D1), and the one sentence a
 * live region says when a run ships or stops. No DOM, no clock of its own: `now` is passed in.
 */

export const STATIONS = ["Queued", "Sandbox", "Working", "Publishing", "Shipped"] as const;

const STAGE_INDEX: Record<RunStage, number> = { queued: 0, sandbox: 1, working: 2, publishing: 3, shipped: 4 };

/** No event for this long on a working run, and the station goes hollow (spec §4.2 #5). */
export const QUIET_MS = 60_000;

const WAITING: ReadonlySet<RunState> = new Set<RunState>(["awaiting_input", "needs_human", "paused_auth"]);

export interface TrackModel {
  /** The furthest station reached, 0 (Queued) to 4 (Shipped). */
  reached: number;
  /** How the reached station is drawn: the run's own state mark. */
  mark: MarkKind;
  /** The words beside the track. */
  caption: string;
  /** The track as one sentence, for the picture's accessible name. */
  label: string;
  /** A working run with no event for a minute. */
  quiet: boolean;
}

/** "1st", "2nd", "3rd", "4th", "11th", "21st", … */
export function ordinal(n: number): string {
  const tens = n % 100;
  if (tens >= 11 && tens <= 13) return `${n}th`;
  return `${n}${{ 1: "st", 2: "nd", 3: "rd" }[n % 10] ?? "th"}`;
}

/** "45s", "12m", "3h 12m", "2d 3h": how long, in the fewest words. */
export function shortDuration(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return m % 60 ? `${h}h ${m % 60}m` : `${h}h`;
  const d = Math.floor(h / 24);
  return h % 24 ? `${d}d ${h % 24}h` : `${d}d`;
}

/** The local wall-clock time of `iso` as "14:02" (or "14:02:11" with seconds); null if unreadable. */
export function clockTime(iso: string | null | undefined, seconds = false): string | null {
  if (!iso) return null;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  const parts = [at.getHours(), at.getMinutes(), ...(seconds ? [at.getSeconds()] : [])];
  return parts.map((n) => String(n).padStart(2, "0")).join(":");
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** `ConnectionsView.github.state`: whether a run held for GitHub can be helped from here. */
export type GitHubState = ConnectionsView["github"]["state"];

/** What a queued run held for GitHub (#258) tells the owner to do, by the install's GitHub. */
function githubHint(github: GitHubState | null | undefined): string {
  if (github === "not_set_up") return " It isn't set up on this install.";
  if (github === "disconnected" || github === "pending") return " Connect it to start.";
  return "";
}

type TrackInput = Pick<
  RunView,
  "state" | "stage" | "queue_position" | "event_count" | "last_event_at" | "attempt" | "needs_you"
> &
  // #290: the reusable Sandbox a queued run waits for; the Cell's own model leaves it out
  Partial<Pick<RunView, "waiting_for_sandbox">>;

/**
 * A run's mark and word (spec §2.3). A waiting state reads "Waiting for you" only while the
 * server says something waits on the owner (`needs_you`), which is what the Next line counts
 * (#260). Without it, a needs_human run was tried again (the retry route leaves the parent in
 * that state; the new attempt carries on), and an awaiting_input one was answered or fully
 * decided and resumes as a new attempt on the worker's next tick.
 */
export function runMark(run: Pick<RunView, "state" | "needs_you">): { mark: MarkKind; word: string } {
  if (!WAITING.has(run.state) || run.needs_you !== null) return stateMarkOf(run.state);
  return run.state === "needs_human" ? { mark: "stopped", word: "Stopped" } : { mark: "starting", word: "Resuming" };
}

export function trackOf(run: TrackInput, now: number, github?: GitHubState | null): TrackModel {
  const reached = STAGE_INDEX[run.stage] ?? 0;
  const { mark } = runMark(run);
  const sinceEvent = run.last_event_at ? now - Date.parse(run.last_event_at) : NaN;
  const quiet = run.state === "running" && sinceEvent >= QUIET_MS;

  let caption: string;
  if (WAITING.has(run.state) && run.needs_you === null) {
    caption = run.state === "needs_human" ? `Stopped at ${STATIONS[reached]}` : "Resuming";
  } else if (WAITING.has(run.state)) {
    caption = run.needs_you?.reason === "sign_in" ? "Waiting for you · sign in" : "Waiting for you";
  } else if (run.needs_you?.reason === "sign_in" && (run.state === "dispatched" || run.state === "running")) {
    // A live Sandbox run while the sign-in is gone: it keeps going but cannot finish
    caption = `${run.state === "running" ? "Working" : "Starting"} · sign in to finish`;
  } else {
    switch (run.state) {
      case "queued":
        caption = run.queue_position ? `Queued · ${ordinal(run.queue_position)} in line` : "Queued";
        break;
      case "dispatched":
        caption = "Starting";
        break;
      case "running":
        caption = quiet
          ? `Working · quiet ${shortDuration(sinceEvent).split(" ")[0]}`
          : run.event_count > 0
            ? `Working · ${plural(run.event_count, "event")}`
            : "Working";
        break;
      case "publishing":
        caption = "Publishing";
        break;
      case "in_review":
      case "done":
        caption = "Shipped";
        break;
      case "failed":
        caption = `Stopped at ${STATIONS[reached]}`;
        break;
      case "closed_unmerged":
        caption = "Closed without merging";
        break;
      default:
        caption = "Cancelled";
    }
  }
  const tries = run.attempt >= 2 ? ` · ${ordinal(run.attempt)} try` : "";
  if (run.state === "queued" && run.needs_you?.reason === "connect_github") {
    // The worker starts no Sandbox until GitHub is connected: every run ends in a pull request
    caption = `Waiting for GitHub${tries}.${githubHint(github)}`;
  } else if (run.state === "queued" && run.needs_you?.reason === "sign_in") {
    // Gate #6 holds it: the secure-code sign-in is gone, or ends before the run's wall clock
    // would (#272, #278). Signing in again (the Next line, Connections) lets it start
    caption = `Sign in again so this run can finish${tries}`;
  } else if (run.state === "queued" && run.waiting_for_sandbox) {
    // The owner's reusable Sandbox takes one run at a time (#290): another run is in it
    caption = `Waiting for Sandbox ${run.waiting_for_sandbox}${tries}`;
  } else {
    caption += tries;
  }
  return { reached, mark, caption, label: `Station ${reached + 1} of 5: ${STATIONS[reached]}`, quiet };
}

/**
 * What an attempt a newer one carried on from says in its bay's "Earlier tries" (#293). The
 * worker ends an answered run as `done` and one whose requests were all decided as `cancelled`,
 * then continues each as the next attempt (`resume_answered_runs`, `_resume_one`): neither
 * shipped, and the owner cancelled neither, so the state's own word would be untrue here.
 */
export function earlierCaption(run: TrackInput & Pick<RunView, "pr">, now: number): string {
  const resumed = run.pr === null && (run.state === "done" || run.state === "cancelled" || run.state === "awaiting_input" || run.state === "paused_auth");
  return resumed ? "Resumed as the next try" : trackOf({ ...run, attempt: 1 }, now).caption;
}

/**
 * What the guardrails did, in the product's words (§6.6): "1 command blocked", "2 pieces of
 * content blocked", "1 piece of content flagged, not blocked". Empty when nothing fired.
 */
export function guardrailWords(g: RunView["guardrails"]): string[] {
  const pieces = (n: number) => (n === 1 ? "1 piece" : `${n} pieces`);
  return [
    ...(g.hook_denials_total > 0 ? [`${plural(g.hook_denials_total, "command")} blocked`] : []),
    ...(g.judge_blocked_total > 0 ? [`${pieces(g.judge_blocked_total)} of content blocked`] : []),
    ...(g.judge_flagged_total > 0 ? [`${pieces(g.judge_flagged_total)} of content flagged, not blocked`] : []),
  ];
}

export const AGENT_LABEL: Record<RunView["agent"], string> = { claude: "Claude Code", codex: "Codex" };

/* ---------------------------------------------------------------- repos (D1) */

const REPO_URL = /^(?:https?:\/\/[^/\s]+\/|git@[^:\s]+:)([^/\s?#]+)\/([^/\s?#]+?)(?:\.git)?\/?$/i;

/**
 * A repo as the owner reads it: `owner/name`. The contract says `RunView.repo` is that, but a
 * run asked for by URL kept the URL live (2026-12-21), so a GitHub URL or SSH address is named
 * by its last two parts. Display only: filters, keys and lanes keep the repo as the server sent it.
 */
export function repoLabel(repo: string): string {
  const m = REPO_URL.exec(repo.trim());
  return m ? `${m[1]}/${m[2]}` : repo;
}

/**
 * A repo's chip and lane counts as the sections draw them (#260). `needs_you` is the repo's
 * entries in Needs you (its pending cards and its stopped runs), `working` its bays under
 * Working, `shipped` the server's total. The server's own counts put every run with a
 * `needs_you` under needs you, so a run held for GitHub, or one waiting on a sign-in, was
 * counted as needing the owner while its bay sat under Working.
 */
export interface RepoCounts extends RepoSummary {
  /** Its runs not shipped or stopped yet: the chip's number. */
  unfinished: number;
}

/** Chip and lane order (§2.3): needs-you count, then working count, then the latest activity. */
export function orderRepos(repos: readonly RepoCounts[]): RepoCounts[] {
  const last = (r: RepoSummary) => Date.parse(r.last_event_at ?? "") || 0;
  return [...repos].sort((a, b) => b.needs_you - a.needs_you || b.working - a.working || last(b) - last(a));
}

export interface RepoChips {
  visible: RepoCounts[];
  /** Folded into the "+N more" menu. */
  overflow: RepoCounts[];
}

/**
 * The filter chips, in the contract's order (needs you, then working, then latest activity).
 * After `max` the rest fold away; a selected repo that would fold takes the last place instead.
 */
export function repoChips(repos: readonly RepoCounts[], selected: string | null, max = 5): RepoChips {
  const visible = repos.slice(0, max);
  if (selected && !visible.some((r) => r.repo === selected)) {
    const pick = repos.find((r) => r.repo === selected);
    if (pick) visible.splice(max - 1, 1, pick);
  }
  const shown = new Set(visible.map((r) => r.repo));
  return { visible, overflow: repos.filter((r) => !shown.has(r.repo)) };
}

export interface RunGroups {
  working: RunView[];
  shipped: RunView[];
  stopped: RunView[];
}

export interface Lane extends RunGroups {
  repo: RepoCounts;
  /** Nothing needs the owner and nothing is working: the lane opens folded to its header. */
  startsCollapsed: boolean;
}

/** One lane per repo, in chip order. A run whose repo has no summary still gets a lane. */
export function lanesOf(repos: readonly RepoCounts[], groups: RunGroups): Lane[] {
  const summaries = [...repos];
  const known = new Set(repos.map((r) => r.repo));
  for (const run of [...groups.working, ...groups.shipped, ...groups.stopped]) {
    if (known.has(run.repo)) continue;
    known.add(run.repo);
    const working = groups.working.filter((r) => r.repo === run.repo).length;
    summaries.push({
      repo: run.repo,
      repo_url: run.repo_url,
      needs_you: 0,
      working,
      unfinished: working,
      shipped: groups.shipped.filter((r) => r.repo === run.repo).length,
      last_event_at: run.last_event_at,
    });
  }
  return summaries.map((repo) => {
    const mine = (list: RunView[]) => list.filter((r) => r.repo === repo.repo);
    const working = mine(groups.working);
    return {
      repo,
      working,
      shipped: mine(groups.shipped),
      stopped: mine(groups.stopped),
      startsCollapsed: repo.needs_you === 0 && working.length === 0,
    };
  });
}

/* ---------------------------------------------------------------- announcements */

/** Two or more digits, mono (spec §2.3). */
export const bayLabel = (seq: number) => String(seq).padStart(2, "0");

const sandboxUrl = (r: RunView) => (r.sandbox?.state === "running" ? r.sandbox.url : null);
const omniUrl = (r: RunView) => (r.omni_session?.state === "live" ? r.omni_session.url : null);

/**
 * What the polite live region says for each change the Floor animates (§4.2): a run added (#2),
 * shipped (#12), stopped (#13) or cancelled (#14), a run that turned to the owner (#8), a Sandbox
 * or Omni session link that became real (#6). `previous` is the run in the last read, or null
 * for a run first seen in this one (the first read itself says nothing). One sentence per run.
 */
export function announcement(previous: RunView | null, run: RunView): string | null {
  const name = `Run ${bayLabel(run.seq)}`;
  if (previous === null) return `${name} added for ${repoLabel(run.repo)}.`;
  if (previous.state !== run.state) {
    if ((run.state === "in_review" || run.state === "done") && run.pr) {
      return `${name} shipped: pull request #${run.pr.number} opened for ${repoLabel(run.repo)}.`;
    }
    if (run.state === "failed") return `${name} stopped.`;
    if (run.state === "cancelled") return `${name} was cancelled.`;
  }
  if (!previous.needs_you && run.needs_you && run.needs_you.reason !== "stopped") {
    return `${name} is waiting for ${run.needs_you.reason === "connect_github" ? "GitHub" : "you"}.`;
  }
  if (!sandboxUrl(previous) && sandboxUrl(run)) return `${name}: its Sandbox is ready.`;
  if (!omniUrl(previous) && omniUrl(run)) return `${name}: its Omni session is live.`;
  return null;
}
