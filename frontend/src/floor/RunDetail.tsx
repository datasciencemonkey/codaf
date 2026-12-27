import type { ReactNode, Ref } from "react";
import type { RunView } from "../api/types";
import { trackInfo } from "./tracks";
import { LiveCell } from "../cell/LiveCell";
import { judgeScore, parseEvidence, type EvidencePackData } from "../runs/evidence";
import { AgentText } from "./AgentText";
import { updatesOf } from "./chatModel";
import { chatLive } from "./runState";
import { ChatFacts, ChatLink } from "./OpenChat";
import { guardrailsHashFor } from "./floorRoute";
import { RunFeed } from "./RunFeed";
import { OmniWatch, OutLink, PrState, RunLinks, safeUrl } from "./RunLinks";
import { AGENT_LABEL, bayLabel, earlierCaption, guardrailWords } from "./runsModel";
import { formatRelativeTime } from "./runText";
import { RunTerminalSlot } from "./RunTerminal";
import { StationTrack } from "./StationTrack";
import { UpdateSummaries } from "./UpdateSummaries";
import { useRunEvents } from "./useRunEvents";
import { WorkerBubble, type MessageHandler } from "./WorkerBubble";
import "./runs.styles.css";

/**
 * A focused bay (Floorplan spec §2.3 Sketch C): what kind of run it is, the live Cell (S8,
 * `cell/LiveCell`), all five stations named, the live activity, what it
 * produced (outcome, pull request, evidence pack), what the guardrails did, and its links.
 * An open chat (#312) leads with "Chat in Omni ↗" and the summary of each update (#319), puts
 * "Message the worker" beside the Cell (#317), and says where the chat stands (#316).
 * Everything a run or an agent wrote is a text node; evidence links survive only as this run's
 * own downloads (`parseEvidence`).
 */

function fileSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`;
}

function Evidence({ run, pack }: { run: RunView; pack: EvidencePackData }) {
  const { PASS, WARN, FAIL } = pack.pwaf.summary;
  return (
    <div className="fp-detail-block">
      <span className="fp-label">Evidence</span>
      {pack.status === "failed" ? (
        <p className="fp-detail-text">{`The evidence pack could not be built${pack.reason ? `: ${pack.reason}` : "."}`}</p>
      ) : (
        <p className="fp-detail-facts">
          {pack.pwaf.overall && (
            <span className="fp-verdict" data-verdict={pack.pwaf.overall}>
              {pack.pwaf.overall}
            </span>
          )}
          <span>{`${PASS} pass · ${WARN} warn · ${FAIL} fail`}</span>
          <span>{pack.user_agent.found ? "User-Agent found" : "User-Agent not found"}</span>
          {pack.url_scan.found && <span>{`${pack.url_scan.hits_total} hard-coded workspace URLs`}</span>}
          <span>{pack.build_report === "found" ? "Build report found" : "Build report missing"}</span>
        </p>
      )}
      {(pack.files.length > 0 || pack.zip_url) && (
        <ul className="fp-detail-files">
          {pack.files.map((f) => (
            <li key={f.url}>
              <a className="fp-run-link" href={f.url} download>
                {f.name}
              </a>
              <span className="fp-detail-size">{fileSize(f.size)}</span>
            </li>
          ))}
          {pack.zip_url && (
            <li>
              <a className="fp-run-link" href={pack.zip_url} download aria-label={`Evidence pack for run ${bayLabel(run.seq)} (download)`}>
                Download the pack (.zip)
              </a>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

function Outcome({ run, allowedHosts }: { run: RunView; allowedHosts: readonly string[] }) {
  const pr = run.pr ? safeUrl(run.pr.url, allowedHosts) : null;
  const pack = parseEvidence(run.evidence, run.run_id);
  const { summary, reason } = run.outcome;
  if (!summary && !reason && !run.pr && !pack) return null;
  const waiting = run.needs_you !== null && run.needs_you.reason !== "stopped";
  return (
    <div className="fp-detail-results">
      {reason && (
        <div className="fp-detail-block">
          <span className="fp-label">{waiting ? "What it needs" : "Why it stopped"}</span>
          <p className="fp-detail-text">
            <AgentText text={reason} />
          </p>
        </div>
      )}
      {summary && (
        <div className="fp-detail-block">
          <span className="fp-label">Summary</span>
          <div className="fp-detail-quote">
            <p className="fp-detail-text">
              <AgentText text={summary} />
            </p>
            <span className="fp-detail-tag">Agent-written text</span>
          </div>
        </div>
      )}
      {run.pr && (
        <div className="fp-detail-block">
          <span className="fp-label">Pull request</span>
          <p className="fp-detail-text fp-detail-pr">
            {pr ? <OutLink href={pr}>{`PR #${run.pr.number}`}</OutLink> : `PR #${run.pr.number}`}
            <PrState pr={run.pr} long />
          </p>
        </div>
      )}
      {pack && <Evidence run={run} pack={pack} />}
    </div>
  );
}

function Guardrails({ run }: { run: RunView }) {
  const g = run.guardrails;
  const words = guardrailWords(g);
  const more = g.hook_denials.length + g.judge_flags.length > 0;
  return (
    <div className="fp-detail-guard">
      <p className="fp-detail-text">
        {`Guardrails: ${words.length ? words.join(" · ") : "nothing blocked or flagged"} `}
        <a className="fp-link" href={guardrailsHashFor(run.run_id)}>
          What these catch
        </a>
      </p>
      {more && (
        <>
          <ul className="fp-detail-guard-list">
            {g.hook_denials.map((d, i) => (
              <li key={`h${i}`}>
                <span className="fp-detail-guard-word">Command blocked</span>
                <span>
                  <AgentText text={[d.tool, d.layer, d.reason].filter(Boolean).join(" · ")} />
                </span>
                {d.command && (
                  <code className="fp-detail-cmd">
                    {"$ "}
                    <AgentText text={d.command} strict />
                  </code>
                )}
              </li>
            ))}
            {g.judge_flags.map((f, i) => (
              <li key={`j${i}`}>
                <span className="fp-detail-guard-word">{f.blocked ? "Content blocked" : "Flagged, not blocked"}</span>
                <span>{[f.tool, f.probability !== null ? `score ${judgeScore(f.probability)}` : null].filter(Boolean).join(" · ")}</span>
              </li>
            ))}
          </ul>
          <p className="fp-muted">Copied from the run folder: a convenience, not an audit record.</p>
        </>
      )}
    </div>
  );
}

/**
 * The attempts this run retried or resumed (#293, `floorModel.earlier`): an attempt chain is one
 * bay, so the earlier ones are lines inside it, newest first. Each opens its own run.
 */
function Earlier({ runs, now, onOpen }: { runs: readonly RunView[]; now: number; onOpen?: (runId: string) => void }) {
  if (runs.length === 0) return null;
  return (
    <div className="fp-detail-block fp-detail-earlier">
      <span className="fp-label">Earlier tries</span>
      <ul className="fp-detail-attempts">
        {runs.map((r) => {
          const n = bayLabel(r.seq);
          const caption = earlierCaption(r, now);
          const when = formatRelativeTime(r.ended_at ?? r.last_event_at, now);
          return (
            <li key={r.run_id}>
              <button type="button" className="fp-detail-attempt" disabled={!onOpen} onClick={() => onOpen?.(r.run_id)}>
                <span className="fp-bay">
                  <span className="fp-visually-hidden">Open run </span>
                  {n}
                </span>
                <span>{caption}</span>
                {when && <span className="fp-run-when">{when}</span>}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function RunDetail({
  id,
  ref,
  run,
  now,
  allowedHosts,
  action,
  earlier = [],
  onOpenRun,
  onMessage,
  onRetry,
}: {
  id: string;
  ref?: Ref<HTMLDivElement>;
  run: RunView;
  now: number;
  allowedHosts: readonly string[];
  /** Cancel or Try again, when the run offers one. */
  action: ReactNode;
  /** The attempts this one retried or resumed, newest first. */
  earlier?: readonly RunView[];
  onOpenRun?: (runId: string) => void;
  /** Message the worker (#317), on a working run and an open chat. */
  onMessage?: MessageHandler;
  /** Try the run again: Open terminal's Re-run once its Sandbox is gone (#349). */
  onRetry?: () => void;
}) {
  const feed = useRunEvents(run.run_id);
  const updates = updatesOf(run.updates, feed.chat.updates);
  const kind = [trackInfo(run.track)?.label, AGENT_LABEL[run.agent]].filter(Boolean).join(" · ");
  const asked = run.title && run.title !== run.intent ? run.intent : null;
  // The stream replays the run's whole history on open: only events newer than the last read of
  // the run are new, so only those move the track (a replay never ticks)
  const seenUntil = Date.parse(run.last_event_at ?? "") || 0;
  const fresh = feed.events.filter((e) => Date.parse(e.at) > seenUntil).length;
  return (
    <div className="fp-detail" id={id} ref={ref} role="region" aria-label={`Run ${bayLabel(run.seq)}`} tabIndex={-1}>
      {chatLive(run) ? (
        <p className="fp-detail-watch">
          <ChatLink run={run} allowedHosts={allowedHosts} />
        </p>
      ) : (
        <OmniWatch session={run.omni_session} allowedHosts={allowedHosts} />
      )}
      <RunTerminalSlot run={run} allowedHosts={allowedHosts} onRetry={onRetry} />
      <UpdateSummaries updates={updates} now={now} />
      <p className="fp-detail-meta">
        <span className="fp-label">{kind}</span>
        {" · "}
        <span className="fp-detail-id">{run.run_id}</span>
      </p>
      <div className="fp-detail-grid">
        <div className="fp-detail-cell">
          <LiveCell run={run} eventCount={run.event_count + fresh} />
        </div>
        <div className="fp-detail-main">
          <WorkerBubble run={run} allowedHosts={allowedHosts} onSend={onMessage} frames={feed.chat} />
          <StationTrack run={run} now={now} eventCount={run.event_count + fresh} labelled />
          {asked && (
            <p className="fp-detail-text">
              {"What it checks: "}
              <AgentText text={asked} />
            </p>
          )}
          <RunFeed events={feed.events} status={feed.status} />
        </div>
      </div>
      <Outcome run={run} allowedHosts={allowedHosts} />
      <ChatFacts run={run} allowedHosts={allowedHosts} />
      <Earlier runs={earlier} now={now} onOpen={onOpenRun} />
      <Guardrails run={run} />
      <div className="fp-detail-foot">
        <RunLinks sandbox={run.sandbox} omniSession={run.omni_session} traceUrl={run.trace_url} allowedHosts={allowedHosts} detail />
        {action}
      </div>
    </div>
  );
}
