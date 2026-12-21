import { useRef, useState } from "react";
import { AgentText } from "./ApprovalCard";
import { HoldButton } from "./HoldButton";
import { OutLink, safeUrl } from "./RunLinks";
import { BayNumber } from "./RunBay";
import { formatRelativeTime } from "./runText";
import { bayLabel } from "./runsModel";
import { Section } from "./Section";
import { StateMark, stateMarkOf } from "./StateMark";
import { useArchive, type ArchiveChain } from "./useArchive";
import type { Session } from "../state/useSession";
import "./archive.styles.css";

/**
 * The Archive page (`#floor/archive`, #266), in place of the runs: every archived attempt
 * chain, newest first, one row each, with Restore and Delete. Delete cannot be undone, so it
 * first says what it removes and what stays, then asks for the hold (two presses from a
 * keyboard or with reduced motion). Older pages load on "Show older". Every refusal is the
 * backend's own words, on the row it is about.
 */

/** An archived run waits for nothing: the Floor's "Waiting for you" is a stop here. */
const archivedMark = (state: string) =>
  state === "needs_human" ? ({ mark: "stopped", word: "Stopped" } as const) : stateMarkOf(state);

export const DELETE_COPY =
  "Deletes this run and its history from PartyFact. The pull request on GitHub and the Omni transcript stay.";

export function ArchivePage({
  session,
  now,
  allowedHosts,
  onBack,
}: {
  session: Session;
  now: number;
  allowedHosts: readonly string[];
  onBack: () => void;
}) {
  const archive = useArchive(session);
  const [deleting, setDeleting] = useState<string | null>(null);
  const head = useRef<HTMLDivElement | null>(null);
  // A row that leaves takes focus with it: give it to the section heading instead
  const keepFocus = () => head.current?.querySelector<HTMLElement>(".fp-section-head")?.focus({ preventScroll: true });

  return (
    <div className="fp-archive" ref={head}>
      <p className="fp-archive-back">
        <button type="button" className="fp-text-btn" onClick={onBack}>
          Back to the Floor
        </button>
      </p>
      <Section id="archive" label="Archive" count={archive.total}>
        {archive.error ? (
          <p className="fp-empty" role="alert">
            {`${archive.error} `}
            <button type="button" className="fp-text-btn" onClick={archive.reload}>
              Try again
            </button>
          </p>
        ) : archive.loading ? (
          <p className="fp-empty">Loading the archive…</p>
        ) : archive.chains.length === 0 ? (
          <p className="fp-empty">Nothing is archived. Finished runs you archive wait here.</p>
        ) : (
          <ul className="fp-rows">
            {archive.chains.map((chain) => (
              <ArchiveRow
                key={chain.run.run_id}
                chain={chain}
                now={now}
                allowedHosts={allowedHosts}
                busy={archive.busyRunId === chain.run.run_id}
                deleting={deleting === chain.run.run_id}
                problem={archive.problem?.runId === chain.run.run_id ? archive.problem.text : null}
                onDelete={(open) => setDeleting(open ? chain.run.run_id : null)}
                onRestore={() => {
                  keepFocus();
                  archive.restore(chain.run);
                }}
                onConfirmDelete={() => {
                  keepFocus();
                  archive.remove(chain.run);
                }}
              />
            ))}
          </ul>
        )}
        {archive.hasMore && (
          <p className="fp-archive-more">
            <button type="button" className="fp-text-btn fp-list-more" disabled={archive.loadingMore} onClick={archive.more}>
              {archive.loadingMore ? "Loading…" : "Show older"}
            </button>
            {archive.moreFailed && <span role="alert">Couldn't load older runs. Try again.</span>}
          </p>
        )}
      </Section>
    </div>
  );
}

function ArchiveRow({
  chain,
  now,
  allowedHosts,
  busy,
  deleting,
  problem,
  onDelete,
  onRestore,
  onConfirmDelete,
}: {
  chain: ArchiveChain;
  now: number;
  allowedHosts: readonly string[];
  busy: boolean;
  deleting: boolean;
  problem: string | null;
  onDelete(open: boolean): void;
  onRestore(): void;
  onConfirmDelete(): void;
}) {
  const { run, attempts } = chain;
  const n = bayLabel(run.seq);
  const { mark, word } = archivedMark(run.state);
  const pr = run.pr ? safeUrl(run.pr.url, allowedHosts) : null;
  const archived = formatRelativeTime(run.archived_at, now);
  return (
    <li className="fp-row fp-archive-row" aria-label={`Run ${n}`} data-run-id={run.run_id} data-state={run.state}>
      <BayNumber seq={run.seq} />
      <StateMark mark={mark} word={word} />
      <span className="fp-archive-what">
        <span className="fp-run-repo">{run.repo}</span>
        <span className="fp-run-sep">{" · "}</span>
        <AgentText text={run.title ?? run.intent} />
      </span>
      {archived && run.archived_at ? (
        <time className="fp-run-when" dateTime={run.archived_at}>
          {archived}
        </time>
      ) : (
        <span className="fp-run-when">—</span>
      )}
      <span className="fp-archive-meta">
        {attempts > 1 && <span>{`${attempts} attempts`}</span>}
        {run.pr && (pr ? <OutLink href={pr}>{`PR #${run.pr.number}`}</OutLink> : <span>{`PR #${run.pr.number}`}</span>)}
      </span>
      <span className="fp-archive-actions">
        <button type="button" className="fp-run-action" aria-label={`Restore run ${n}`} disabled={busy} onClick={onRestore}>
          Restore
        </button>
        <button
          type="button"
          className="fp-run-action"
          aria-label={`Delete run ${n}`}
          aria-expanded={deleting}
          disabled={busy}
          onClick={() => onDelete(!deleting)}
        >
          Delete
        </button>
      </span>
      {problem && (
        <p className="fp-archive-problem" role="alert">
          {problem}
        </p>
      )}
      {deleting && (
        <div className="fp-archive-confirm">
          <p className="fp-archive-copy">{DELETE_COPY}</p>
          <span className="fp-archive-confirm-actions">
            <HoldButton
              label="Hold to delete"
              stepLabel="Delete"
              confirmLabel="Confirm delete"
              busyLabel="Deleting…"
              busy={busy}
              onConfirm={onConfirmDelete}
            />
            <button type="button" className="fp-text-btn" onClick={() => onDelete(false)}>
              Keep it
            </button>
          </span>
        </div>
      )}
    </li>
  );
}
