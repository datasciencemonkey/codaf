import { useEffect, useRef, useState } from "react";
import type { EarlierConversationView, RunView } from "../api/types";
import type { DecisionAction } from "../state/approvalDecisions";
import type { ApprovalsState } from "../state/useApprovals";
import type { EarlierConversationsState } from "../state/useEarlierConversations";
import { withoutRuns } from "./agentPanelModel";
import { TurnApproval } from "./TurnApproval";
import { TurnList } from "./TurnList";
import "./earlier.styles.css";

/** What the Agent sheet's conversation parts need from the Floor (FloorShell passes it). */
export interface ConversationsContext {
  earlier: EarlierConversationsState;
  /** For the run chips' bay numbers. */
  runs: RunView[];
  /** The Floor's approvals: an earlier turn's card or receipt resolves through them. */
  approvals: ApprovalsState;
  allowedHosts: readonly string[];
  workspaceHost: string;
  /** Show a run on the Floor (the sheet closes). */
  onFocusRun(runId: string): void;
  /** False in the validation view (#378): turns show no run chip and no decision card. */
  developer?: boolean;
}

export const READ_ONLY = "Earlier conversations are read-only. Ask the agent in the panel.";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });

function when(c: EarlierConversationView): string {
  const from = day(c.started_at);
  const to = day(c.ended_at);
  return from === to ? from : `${from} – ${to}`;
}

const messages = (n: number) => (n === 1 ? "1 message" : `${n} messages`);

/**
 * Earlier conversations (#303): the ones New conversation replaced, newest first, each with
 * the owner's first message, its dates and how many messages it has. Opening one shows its turns
 * read-only (no composer, no "Try again", no card actions); its approvals and run chips still
 * work through the Floor's own state. There is no switching back: the panel always has the
 * current conversation.
 */
export function EarlierConversations({ context }: { context: ConversationsContext }) {
  const { earlier } = context;
  const { load, opened, close } = earlier;
  const openers = useRef(new Map<string, HTMLButtonElement>());
  const lastOpened = useRef<string | null>(null);

  useEffect(() => {
    void load();
  }, [load]);
  // The sheet always opens on the list: a conversation left open when it closed is not kept
  useEffect(() => close, [close]);

  // Back from a conversation: focus returns to the row that opened it
  useEffect(() => {
    if (opened || !lastOpened.current) return;
    openers.current.get(lastOpened.current)?.focus();
    lastOpened.current = null;
  }, [opened]);

  // Focus moves to the conversation only when its row opened it
  if (opened) return <EarlierOpened context={context} focusOnOpen={lastOpened.current === opened.conversationId} />;

  const { list, listError } = earlier;
  if (!list) {
    return listError ? (
      <p className="fp-sheet-error" role="alert">
        {listError}{" "}
        <button type="button" className="fp-text-btn" onClick={() => void load()}>
          Try again
        </button>
      </p>
    ) : (
      <p className="fp-muted">Loading…</p>
    );
  }
  if (list.conversations.length === 0) {
    return <p className="fp-muted">None yet. When you start a new conversation, this one is kept here.</p>;
  }
  const more = list.total - list.conversations.length;
  return (
    <>
      <ul className="fp-earlier-list">
        {list.conversations.map((c) => (
          <li key={c.conversation_id}>
            <button
              type="button"
              className="fp-earlier-item"
              ref={(el) => {
                if (el) openers.current.set(c.conversation_id, el);
                else openers.current.delete(c.conversation_id);
              }}
              onClick={() => {
                lastOpened.current = c.conversation_id;
                void earlier.open(c.conversation_id);
              }}
            >
              <span className="fp-earlier-title">{c.title ?? "No first message"}</span>
              <span className="fp-earlier-meta fp-data">
                {when(c)} · {messages(c.turn_count)}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {more > 0 && <p className="fp-muted">The newest {list.conversations.length} of {list.total}.</p>}
    </>
  );
}

function EarlierOpened({ context, focusOnOpen }: { context: ConversationsContext; focusOnOpen: boolean }) {
  const { earlier, approvals, allowedHosts, runs, workspaceHost, onFocusRun } = context;
  const opened = earlier.opened!;
  const summary = earlier.list?.conversations.find((c) => c.conversation_id === opened.conversationId) ?? null;
  const head = useRef<HTMLHeadingElement>(null);
  const [said, setSaid] = useState<string | null>(null);
  const focusFirst = useRef(focusOnOpen);
  useEffect(() => {
    if (focusFirst.current) head.current?.focus();
  }, []);

  const { decide } = approvals;
  const { reloadOpened } = earlier;
  const decideHere = async (action: DecisionAction) => {
    const result = await decide(action);
    // Only if the owner is still reading this one (`reloadOpened` checks)
    void reloadOpened(opened.conversationId);
    return result;
  };

  return (
    <div className="fp-earlier-open">
      <button type="button" className="fp-text-btn fp-earlier-back" onClick={earlier.close}>
        <span aria-hidden="true">← </span>Earlier conversations
      </button>
      <h4 className="fp-earlier-open-title" tabIndex={-1} ref={head}>
        {summary?.title ?? "Earlier conversation"}
      </h4>
      <p className="fp-muted">
        Read-only{summary ? ` · ${when(summary)} · ${messages(summary.turn_count)}` : ""}
      </p>
      <p className="fp-sheet-said" role="status">
        {said ?? opened.olderError}
      </p>
      {opened.error ? (
        <p className="fp-sheet-error" role="alert">
          {opened.error}{" "}
          <button type="button" className="fp-text-btn" onClick={() => void earlier.open(opened.conversationId)}>
            Try again
          </button>
        </p>
      ) : !opened.view ? (
        <p className="fp-muted">Loading…</p>
      ) : (
        <div className="fp-earlier-turns">
          <TurnList
            turns={context.developer === false ? opened.view.turns.map(withoutRuns) : opened.view.turns}
            now={Date.now()}
            workspaceHost={workspaceHost}
            runs={runs}
            readOnly
            hasOlder={opened.view.older_cursor !== null}
            loadingOlder={opened.loadingOlder}
            onLoadOlder={() => void earlier.loadOlder()}
            onFocusRun={onFocusRun}
            onRetry={() => {}}
            onAction={() => setSaid(READ_ONLY)}
            onUnavailable={() => setSaid(READ_ONLY)}
            renderApproval={(id) => (
              <TurnApproval id={id} approvals={approvals} allowedHosts={allowedHosts} onDecide={decideHere} onOpenRun={onFocusRun} />
            )}
          />
        </div>
      )}
    </div>
  );
}
