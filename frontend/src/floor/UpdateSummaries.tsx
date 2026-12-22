import type { UpdateMatter, UpdateSummary } from "../api/types";
import { AgentText } from "./AgentText";
import { clockTime } from "./runsModel";
import { formatRelativeTime } from "./runText";
import "./chat.styles.css";

/**
 * What each update to the PR did (#319; design 2026-12-22 goal 7), at the top of the run's
 * console: one card per update, the newest on top and open, the older ones folded to a line.
 *
 *   Done     what the worker says it did          (the worker's summary.json: untrusted)
 *   You      what it says the owner must do
 *   Matters  what the app found in the bundle it pushed, never the worker's word
 *
 * An update with nothing in Matters says "Nothing risky."
 */

const MATTER_WORD: Record<UpdateMatter["kind"], string> = {
  dependency: "Dependency",
  migration: "Migration",
  ci: "CI",
  deletion: "Deletion",
  blocked_command: "Blocked command",
};

function Matters({ matters }: { matters: UpdateMatter[] }) {
  if (matters.length === 0) return <span className="fp-summary-calm">Nothing risky.</span>;
  return (
    <ul className="fp-summary-matters">
      {matters.map((m, i) => (
        <li key={i} data-kind={m.kind}>
          <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
            <path d="M8 2.5 14 13H2Z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
            <path d="M8 6.5v3M8 11v.5" stroke="currentColor" strokeWidth="1.5" />
          </svg>
          <span className="fp-visually-hidden">{`${MATTER_WORD[m.kind]}: `}</span>
          {/* App-written, but file and package names in it come from the repository */}
          <AgentText text={m.text} />
        </li>
      ))}
    </ul>
  );
}

function Update({ update }: { update: UpdateSummary }) {
  return (
    <dl className="fp-summary-rows">
      <dt>Done</dt>
      <dd>
        <span className="fp-summary-quote">{update.done ? <AgentText text={update.done} /> : <span className="fp-summary-calm">Not said.</span>}</span>
      </dd>
      <dt>You</dt>
      <dd>
        <span className="fp-summary-quote">{update.you ? <AgentText text={update.you} /> : <span className="fp-summary-calm">Nothing.</span>}</span>
      </dd>
      <dt>Matters</dt>
      <dd>
        <Matters matters={update.matters} />
      </dd>
    </dl>
  );
}

const when = (at: string, now: number) => [clockTime(at), formatRelativeTime(at, now)].filter(Boolean).join(" · ");

export function UpdateSummaries({ updates, now }: { updates: readonly UpdateSummary[]; now: number }) {
  if (updates.length === 0) return null;
  const [newest, ...older] = updates;
  return (
    <section className="fp-summary" aria-label="What each update did">
      <div className="fp-summary-card" data-newest="">
        <p className="fp-summary-head">
          <span className="fp-label">{older.length ? "Latest update" : "Update"}</span>
          <time dateTime={newest.at}>{when(newest.at, now)}</time>
        </p>
        <Update update={newest} />
        <span className="fp-detail-tag">Done and You are agent-written text</span>
      </div>
      {older.map((u, i) => (
        <details key={`${u.at}:${i}`} className="fp-summary-card fp-summary-older">
          <summary className="fp-summary-head">
            <svg className="fp-chevron" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
              <path d="M3.5 2.5 6 5 3.5 7.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
            </svg>
            <span className="fp-label">Update</span>
            <time dateTime={u.at}>{when(u.at, now)}</time>
            {/* What it did, folded to a line: still the worker's words, behind the rule */}
            <span className="fp-summary-gist">{u.done ? <AgentText text={u.done} /> : <span className="fp-summary-calm">Not said.</span>}</span>
          </summary>
          <Update update={u} />
          <span className="fp-detail-tag">Done and You are agent-written text</span>
        </details>
      ))}
    </section>
  );
}
