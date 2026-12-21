import { formatRelativeTime } from "../components/RunsPanel";
import type { RunView } from "../api/types";
import { bayNumber, type WaitingItem } from "./floorModel";
import { StateMark, stateMarkOf } from "./StateMark";

/**
 * The S0 rows of the Floor: one hairline row per run or waiting item on one shared grid
 * (bay, mark and word, repo, what, when), in plain text nodes. The run surface (S1: `RunBay`,
 * station track, links) and the approval cards (S4) replace them.
 */

const EMPTY = "—";

/** A link only to a host the contract allows (`ConnectionsView.allowed_link_hosts`). */
function OutLink({ href, children, allowedHosts }: { href: string; children: string; allowedHosts: readonly string[] }) {
  let allowed = false;
  try {
    const url = new URL(href);
    allowed = url.protocol === "https:" && allowedHosts.includes(url.hostname);
  } catch {
    allowed = false;
  }
  if (!allowed) return <span className="fp-row-link">{children}</span>;
  return (
    <a className="fp-row-link" href={href} target="_blank" rel="noopener noreferrer">
      {children}
      <svg className="fp-out" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
        <path d="M3 7 7 3M3.5 3H7v3.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
      </svg>
    </a>
  );
}

function When({ at, now }: { at: string | null | undefined; now: number }) {
  const text = formatRelativeTime(at, now);
  return text ? (
    <time className="fp-row-when" dateTime={at ?? undefined}>
      {text}
    </time>
  ) : (
    <span className="fp-row-when">{EMPTY}</span>
  );
}

export function RunRow({ run, now, allowedHosts }: { run: RunView; now: number; allowedHosts: readonly string[] }) {
  const { mark, word } = stateMarkOf(run.state);
  const verdict = run.evidence?.pwaf.overall ?? null;
  return (
    <li className="fp-row" data-run-id={run.run_id} data-state={run.state} data-agent={run.agent}>
      <span className="fp-bay">{bayNumber(run.seq)}</span>
      <StateMark mark={mark} word={word} />
      <span className="fp-row-repo">{run.repo}</span>
      <span className="fp-row-what">
        {/* On a phone the word leads the second line, beside what the run is (§2.3) */}
        <span className="fp-phone-word" aria-hidden="true">
          {`${word} · `}
        </span>
        {run.pr ? (
          <>
            <OutLink href={run.pr.url} allowedHosts={allowedHosts}>{`PR #${run.pr.number}`}</OutLink>
            {verdict && (
              <span className="fp-verdict" data-verdict={verdict}>
                {verdict}
              </span>
            )}
          </>
        ) : (
          <span className="fp-row-text">{run.title ?? run.intent}</span>
        )}
      </span>
      <When at={run.last_event_at} now={now} />
    </li>
  );
}

export function WaitingRow({ waiting, now }: { waiting: WaitingItem; now: number }) {
  return (
    <li className="fp-row fp-row-turn" data-key={waiting.key}>
      <span className="fp-bay">{waiting.bay ?? EMPTY}</span>
      {/* The section already says it; the word stays for screen readers */}
      <StateMark mark="waiting" word="Waiting for you" showWord={false} />
      <span className="fp-row-repo">{waiting.repo ?? EMPTY}</span>
      <span className="fp-row-what">
        <span className="fp-row-title">{waiting.title}</span>
      </span>
      <When at={waiting.at} now={now} />
      {/* Shown whole: the owner decides on exactly this text (a command, a question) */}
      {waiting.detail && (
        <span className="fp-row-detail">
          <span className={waiting.code ? "fp-row-quote fp-code" : "fp-row-quote"}>{waiting.detail}</span>
          {waiting.agentText && (
            <>
              {" "}
              <span className="fp-agent-text">Agent-written</span>
            </>
          )}
        </span>
      )}
    </li>
  );
}
