import { isAllowedOpenUrl } from "../a2ui/A2UISurface";
import { formatRelativeTime } from "../components/RunsPanel";
import type { FloorRun, WaitingItem } from "./floorModel";
import { StateMark, stateMarkOf } from "./StateMark";

/**
 * The S0 rows of the Floor: one hairline row per run or waiting item, in plain text nodes.
 * The run surface (S1: `RunBay`, station track, links) and the approval cards (S4) replace them.
 */

function OutLink({ href, children, workspaceHost }: { href: string; children: string; workspaceHost: string }) {
  if (!isAllowedOpenUrl(href, workspaceHost)) return <span className="fp-row-link">{children}</span>;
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
    <span className="fp-row-when" />
  );
}

export function RunRow({
  floorRun,
  now,
  workspaceHost,
}: {
  floorRun: FloorRun;
  now: number;
  workspaceHost: string;
}) {
  const { run, bay, repo, agent, verdict } = floorRun;
  const { mark, word } = stateMarkOf(run.state);
  const pr = run.pr_url?.match(/\/pull\/(\d+)/)?.[1];
  return (
    <li className="fp-row" data-run-id={run.run_id} data-state={run.state} data-agent={agent ?? undefined}>
      <span className="fp-bay">{bay}</span>
      <StateMark mark={mark} word={word} />
      <span className="fp-row-repo">{repo ?? "—"}</span>
      {run.pr_url && pr ? (
        <span className="fp-row-what">
          <OutLink href={run.pr_url} workspaceHost={workspaceHost}>{`PR #${pr}`}</OutLink>
          {verdict && (
            <span className="fp-verdict" data-verdict={verdict}>
              {verdict}
            </span>
          )}
        </span>
      ) : (
        <span className="fp-row-what">{run.title ?? run.summary ?? ""}</span>
      )}
      <When at={run.last_event_at} now={now} />
    </li>
  );
}

export function WaitingRow({ waiting, now }: { waiting: WaitingItem; now: number }) {
  return (
    <li className="fp-row fp-row-turn" data-kind={waiting.item.kind}>
      <span className="fp-bay">{waiting.bay ?? ""}</span>
      <span className="fp-row-lead">
        <StateMark mark="waiting" word="Waiting for you" showWord={false} />
        <span className="fp-row-title">{waiting.title}</span>
      </span>
      <span className="fp-row-repo">{waiting.repo ?? ""}</span>
      <When at={waiting.at} now={now} />
      {waiting.detail && (
        <span className="fp-row-detail">
          <span className={waiting.detail.startsWith("$ ") ? "fp-row-quote fp-code" : "fp-row-quote"}>
            {waiting.detail}
          </span>
          {waiting.source && (
            <span className="fp-tag">{waiting.source === "agent" ? "Agent-written text" : "Issue text"}</span>
          )}
        </span>
      )}
    </li>
  );
}
