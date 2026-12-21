import { useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { formatRelativeTime } from "./runText";
import type { ApprovalView, RunView } from "../api/types";
import { isShowableCommand, type Decision, type DecisionAction } from "../state/approvalDecisions";
import {
  TITLES,
  agentName,
  allowedHref,
  cardAnchorId,
  notAllowedText,
  revealHidden,
  textSize,
} from "./approvalText";
import { bayNumber } from "./floorModel";
import { repoLabel } from "./runsModel";
import { guardrailsHashFor } from "./floorRoute";
import { HoldButton } from "./HoldButton";
import { StateMark } from "./StateMark";

/**
 * The native approval card (Floorplan spec §2.8, invariant 8 / D6, #212): one component for every
 * `ApprovalView.kind`, plus the stopped-run card. It renders only the actions the view lists
 * (and only those a write route exists for), and hands `onDecide` the very view it rendered, so
 * a decision binds to what was on screen (`state/approvalDecisions.ts`).
 *
 * Every agent-written string is a React text node, never HTML, Markdown or a link, and sits in
 * one block under one "Agent-written text" tag. Characters that could hide or reorder text are
 * shown as their code points.
 */

type OnDecide = (action: DecisionAction) => Promise<Decision>;

/** Agent-written text as text nodes, with hidden characters made visible. */
export function AgentText({ text, strict = false }: { text: string; strict?: boolean }) {
  return (
    <>
      {revealHidden(text, { strict }).map((part, i) =>
        part.hidden ? (
          <span key={i} className="fp-hidden-char" title="A character that would not show">
            {part.text}
          </span>
        ) : (
          part.text
        )
      )}
    </>
  );
}

function AgentBlock({ children }: { children: ReactNode }) {
  return (
    <div className="fp-card-agent">
      {children}
      <span className="fp-agent-tag">Agent-written text</span>
    </div>
  );
}

function CardHead({
  titleId,
  title,
  seq,
  repo,
  at,
  now,
  runId,
  onOpenRun,
}: {
  titleId: string;
  title: string;
  seq: number | null;
  repo: string | null;
  at: string | null;
  now: number;
  runId: string | null;
  onOpenRun?: (runId: string) => void;
}) {
  const bay = bayNumber(seq);
  const when = formatRelativeTime(at, now);
  return (
    <header className="fp-card-head">
      {bay && runId && onOpenRun ? (
        <button type="button" className="fp-card-bay" aria-label={`Open run ${bay}`} onClick={() => onOpenRun(runId)}>
          {bay}
        </button>
      ) : (
        <span className="fp-card-bay" aria-hidden={bay ? undefined : true}>
          {bay ?? "—"}
        </span>
      )}
      <StateMark mark="waiting" word="Waiting for you" showWord={false} />
      <h3 className="fp-card-title" id={titleId}>
        {title}
      </h3>
      {repo && <span className="fp-card-repo">{repoLabel(repo)}</span>}
      {when && at && (
        <time className="fp-card-when" dateTime={at}>
          {when}
        </time>
      )}
    </header>
  );
}

/** Busy, error and the decision call every card shares. */
function useDecision(onDecide: OnDecide) {
  const [busy, setBusy] = useState<DecisionAction["type"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // A ref, not `busy`: a hold's timer runs the closure of the render it started in
  const inFlight = useRef(false);
  const run = async (action: DecisionAction) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(action.type);
    setError(null);
    try {
      const result = await onDecide(action);
      // On success the card is replaced by its receipt; on failure it stays, saying why
      if (!result.ok) setError(result.error);
    } catch {
      setError("Couldn't reach PartyFact. Try again.");
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  };
  return { busy, error, run };
}

function CardError({ error }: { error: string | null }) {
  return error ? (
    <p className="fp-card-error" role="alert">
      {error}
    </p>
  ) : null;
}

function ProposalBody({ approval, allowedHosts }: { approval: ApprovalView; allowedHosts: readonly string[] }) {
  const runs = approval.proposal?.runs ?? [];
  const unknown = approval.proposal?.unknown_issues ?? [];
  return (
    <>
      <AgentBlock>
        {approval.agent_text && (
          <p className="fp-card-why">
            <AgentText text={approval.agent_text} />
          </p>
        )}
        <ul className="fp-card-runs">
          {runs.map((r) => {
            const issue = allowedHref(r.issue_url, allowedHosts);
            return (
              <li key={r.issue_number} className="fp-card-run">
                <span className="fp-card-run-what">
                  <AgentText text={r.title ?? r.intent} />
                </span>
                <span className="fp-card-meta">
                  {repoLabel(r.repo)} · {agentName(r.agent)} ·{" "}
                  {issue ? (
                    <a className="fp-link" href={issue} target="_blank" rel="noopener noreferrer">
                      #{r.issue_number} ↗
                    </a>
                  ) : (
                    `#${r.issue_number}`
                  )}
                  {" · "}
                  {/* The paths the approval binds to: shown with any hidden character revealed */}
                  {r.paths.length ? <AgentText text={r.paths.join(", ")} /> : "any path"}
                  {r.depends_on.length > 0 && ` · after ${r.depends_on.map((d) => `#${d}`).join(", ")}`}
                  {` · about $${r.est_usd.toFixed(2)}`}
                </span>
              </li>
            );
          })}
        </ul>
      </AgentBlock>
      {unknown.length > 0 && (
        <p className="fp-card-never">
          {`${unknown.length === 1 ? "Issue" : "Issues"} ${unknown.map((n) => `#${n}`).join(", ")} no longer ${
            unknown.length === 1 ? "exists" : "exist"
          }, so this can only be denied.`}
        </p>
      )}
    </>
  );
}

function CommandBody({ approval }: { approval: ApprovalView }) {
  const call = approval.command!;
  const showable = isShowableCommand(call.command);
  return (
    <>
      <AgentBlock>
        <div className="fp-card-cmd">
          <span className="fp-card-prompt" aria-hidden="true">
            $
          </span>
          {/* Exactly the hashed text, nothing added: the prompt is drawn beside it */}
          <pre className="fp-card-pre">{showable ? call.command : <AgentText text={call.command} strict />}</pre>
        </div>
        {approval.agent_text && (
          <p className="fp-card-why">
            Why: <AgentText text={approval.agent_text} />
          </p>
        )}
      </AgentBlock>
      <p className="fp-card-meta">
        {`${call.tool} · ${textSize(call.command)} · sha256 ${call.command_sha256.slice(0, 12)}`}
      </p>
      {!call.approvable ? (
        <p className="fp-card-never">{notAllowedText(call.not_approvable_reason)}</p>
      ) : (
        !showable && (
          <p className="fp-card-never">
            This command can't be allowed: it has characters that can't be shown exactly.
          </p>
        )
      )}
    </>
  );
}

function ToolWriteBody({ approval }: { approval: ApprovalView }) {
  const write = approval.tool_write!;
  return (
    <>
      <p className="fp-card-meta">
        <AgentText text={write.tool_name} />
        {write.mcp_service && (
          <>
            {" · "}
            <AgentText text={write.mcp_service} />
          </>
        )}
      </p>
      <AgentBlock>
        <pre className="fp-card-pre">
          <AgentText text={write.arguments_preview} />
        </pre>
      </AgentBlock>
      {!write.mcp_service && (
        <p className="fp-card-never">This change was asked for before tools were checked, so it can only be denied.</p>
      )}
    </>
  );
}

function FlagBody({ approval }: { approval: ApprovalView }) {
  const flag = approval.flag!;
  const score = flag.probability === null ? "" : ` (score ${flag.probability.toFixed(2)})`;
  return (
    <p className="fp-card-text">
      {flag.source ? (
        <>
          {"Content from "}
          <AgentText text={flag.source} />
        </>
      ) : (
        "Content"
      )}
      {` was ${flag.blocked ? "blocked" : "flagged but let through"}${score}. `}
      {approval.run_id && (
        <a className="fp-link" href={guardrailsHashFor(approval.run_id)}>
          What the guardrails catch
        </a>
      )}
    </p>
  );
}

/** Deny, with an optional note for a command; the allow control the view asks for. */
function Decisions({
  approval,
  busy,
  run,
}: {
  approval: ApprovalView;
  busy: DecisionAction["type"] | null;
  run: (action: DecisionAction) => Promise<void>;
}) {
  const [note, setNote] = useState("");
  const can = new Set(approval.actions);
  const deny = can.has("deny");
  let allow: ReactNode = null;
  // Flagged content asks for no decision, only that the owner has looked: Dismiss, bound to the
  // results the card shows (a newer read re-renders the card first)
  if (can.has("dismiss") && approval.kind === "flagged_content" && typeof approval.flag?.results_event_id === "number") {
    allow = (
      <button type="button" className="fp-card-secondary" disabled={busy !== null} onClick={() => void run({ type: "dismiss", approval })}>
        {busy === "dismiss" ? "Dismissing…" : "Dismiss"}
      </button>
    );
  }
  if (can.has("approve")) {
    const approve = () => void run({ type: "approve", approval });
    if (approval.kind === "run_proposal" && (approval.proposal?.runs.length ?? 0) > 0) {
      const n = approval.proposal!.runs.length;
      allow = (
        <button type="button" className="fp-card-primary" disabled={busy !== null} onClick={approve}>
          {busy === "approve" ? "Approving…" : n === 1 ? "Approve run" : `Approve ${n} runs`}
        </button>
      );
    } else if (approval.kind === "command" && approval.command?.approvable && isShowableCommand(approval.command.command)) {
      allow = approval.requires_hold ? (
        <HoldButton
          // A new text is a new button: a hold or an armed step never carries over
          key={approval.command.command_sha256}
          label="Hold to allow"
          stepLabel="Allow"
          confirmLabel="Confirm allow"
          busyLabel="Allowing…"
          busy={busy === "approve"}
          disabled={busy !== null && busy !== "approve"}
          onConfirm={approve}
        />
      ) : (
        <button type="button" className="fp-card-primary" disabled={busy !== null} onClick={approve}>
          {busy === "approve" ? "Allowing…" : "Allow"}
        </button>
      );
    } else if (approval.kind === "tool_write" && approval.tool_write?.mcp_service) {
      allow = (
        <button type="button" className="fp-card-primary" disabled={busy !== null} onClick={approve}>
          {busy === "approve" ? "Allowing…" : "Allow"}
        </button>
      );
    }
  }
  if (!deny && !allow) return null;
  return (
    <div className="fp-card-actions">
      {deny && approval.kind === "command" && (
        <input
          className="fp-card-input"
          aria-label="Note for the agent (optional)"
          placeholder="Note for the agent (optional)"
          maxLength={2000}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
      )}
      <span className="fp-card-buttons">
        {deny && (
          <button
            type="button"
            className="fp-card-secondary"
            disabled={busy !== null}
            onClick={() =>
              void run(approval.kind === "command" ? { type: "deny", approval, note } : { type: "deny", approval })
            }
          >
            {busy === "deny" ? "Denying…" : "Deny"}
          </button>
        )}
        {allow}
      </span>
    </div>
  );
}

function AnswerForm({
  approval,
  busy,
  run,
}: {
  approval: ApprovalView;
  busy: DecisionAction["type"] | null;
  run: (action: DecisionAction) => Promise<void>;
}) {
  const [answer, setAnswer] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (answer.trim()) void run({ type: "answer", approval, text: answer });
  };
  return (
    <form className="fp-card-actions" onSubmit={submit}>
      <input
        className="fp-card-input"
        aria-label="Your answer"
        placeholder="Type your answer…"
        maxLength={8000}
        value={answer}
        onChange={(e) => setAnswer(e.target.value)}
      />
      <span className="fp-card-buttons">
        <button type="submit" className="fp-card-primary" disabled={busy !== null || !answer.trim()}>
          {busy === "answer" ? "Sending…" : "Send"}
        </button>
      </span>
    </form>
  );
}

export interface ApprovalCardProps {
  approval: ApprovalView;
  now: number;
  /** Hosts a link may open (`ConnectionsView.allowed_link_hosts`). */
  allowedHosts: readonly string[];
  onDecide: OnDecide;
  onOpenRun?: (runId: string) => void;
  /** It just arrived: the one "your turn" ping (§4.2 #8). */
  fresh?: boolean;
  /**
   * Carry the jump-target id (`cardAnchorId`). Off for the agent panel's copy under a turn, so
   * the id stays unique and a bay's "Waiting for you" link lands in Needs you.
   */
  anchor?: boolean;
}

export function ApprovalCard({ approval, now, allowedHosts, onDecide, onOpenRun, fresh = false, anchor = true }: ApprovalCardProps) {
  const titleId = useId();
  const { busy, error, run } = useDecision(onDecide);
  let body: ReactNode = null;
  switch (approval.kind) {
    case "run_proposal":
      body = <ProposalBody approval={approval} allowedHosts={allowedHosts} />;
      break;
    case "command":
      body = approval.command && <CommandBody approval={approval} />;
      break;
    case "tool_write":
      body = approval.tool_write && <ToolWriteBody approval={approval} />;
      break;
    case "question":
      body = (
        <AgentBlock>
          <p className="fp-card-question">
            <AgentText text={approval.question?.text ?? ""} />
          </p>
        </AgentBlock>
      );
      break;
    case "flagged_content":
      body = approval.flag && <FlagBody approval={approval} />;
      break;
  }
  return (
    <article
      className="fp-card"
      id={anchor ? cardAnchorId(approval.approval_id) : undefined}
      data-kind={approval.kind}
      data-fresh={fresh || undefined}
      aria-labelledby={titleId}
      tabIndex={-1}
    >
      <CardHead
        titleId={titleId}
        title={TITLES[approval.kind]}
        seq={approval.seq}
        repo={approval.repo}
        at={approval.created_at}
        now={now}
        runId={approval.run_id}
        onOpenRun={onOpenRun}
      />
      <div className="fp-card-body">{body}</div>
      <CardError error={error} />
      {approval.kind === "question" && approval.actions.includes("answer") ? (
        <AnswerForm approval={approval} busy={busy} run={run} />
      ) : (
        <Decisions approval={approval} busy={busy} run={run} />
      )}
    </article>
  );
}

/** A run that stopped and can be tried again (§2.8: not an ApprovalView; `RunView.needs_you`). */
export function StoppedRunCard({
  run: stopped,
  now,
  onDecide,
  onOpenRun,
}: {
  run: RunView;
  now: number;
  onDecide: OnDecide;
  onOpenRun?: (runId: string) => void;
}) {
  const titleId = useId();
  const { busy, error, run } = useDecision(onDecide);
  const why = stopped.outcome.summary ?? stopped.outcome.reason;
  return (
    <article
      className="fp-card"
      id={cardAnchorId(`stopped:${stopped.run_id}`)}
      data-kind="stopped"
      aria-labelledby={titleId}
      tabIndex={-1}
    >
      <CardHead
        titleId={titleId}
        title="Run stopped"
        seq={stopped.seq}
        repo={stopped.repo}
        at={stopped.ended_at ?? stopped.last_event_at}
        now={now}
        runId={stopped.run_id}
        onOpenRun={onOpenRun}
      />
      <div className="fp-card-body">
        <AgentBlock>
          <p className="fp-card-question">
            <AgentText text={stopped.title ?? stopped.intent} />
          </p>
          {why && (
            <p className="fp-card-why">
              Why it stopped: <AgentText text={why} />
            </p>
          )}
        </AgentBlock>
      </div>
      <CardError error={error} />
      {stopped.can_retry && (
        <div className="fp-card-actions">
          <span className="fp-card-buttons">
            <button
              type="button"
              className="fp-card-primary"
              disabled={busy !== null}
              onClick={() => void run({ type: "retry", run: stopped })}
            >
              {busy === "retry" ? "Starting…" : "Try again"}
            </button>
          </span>
        </div>
      )}
    </article>
  );
}
