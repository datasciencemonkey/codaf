import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { ConnectionsView } from "../api/types";
import { EventDisplaySvg } from "../home/eventDisplay/EventDisplaySvg";
import { EMPTY_EVENT } from "../home/eventDisplay/model";
import type { ConnectionFlows } from "../state/useConnectionFlows";
import type { ViewState } from "../state/useView";
import { allowedHref } from "./approvalText";
import { databricksCard, githubCard } from "./ConnectionsPopover";
import { DeviceCodeCard } from "./DeviceCodeCard";
import type { Station, StationId } from "./firstRunStep";
import { bayNumber } from "./floorModel";
import { StartComposer } from "./StartComposer";
import type { FirstRunState } from "./useFirstRun";
// The detector's .pf-det-* rules, as the workstation's live event display imports them (#169)
import "../home/home.css";
import "./firstRun.styles.css";

/**
 * The first-run tutorial level (Floorplan spec §2.9, S6 #224). Launch's request beam and
 * detector, made the empty Floor: a partner engineer's first session should make sense in
 * seconds, with no docs.
 *
 * - **The stage** (no owner message yet): the five stations, "What do you want validated?",
 *   both sign-ins inline, the beam running into an empty detector ("Your first run appears
 *   here.") and three example prompts that fill it without sending.
 * - **The strip** (after the first send, which goes to the agent panel): the Floor takes its
 *   normal shape under the track and one line saying what happens next and where.
 *
 * Each station fills only from real state (`firstRunStep.ts`). Nothing loops; a station fills
 * and the track draws on to the next once, when its condition becomes true (§4.2 #21).
 */

export interface FirstRunProps {
  state: FirstRunState;
  connections: ViewState<ConnectionsView>;
  flows: ConnectionFlows;
  now: Date;
  /** The Next line carries no action, so the composer's send is the one next action (Lava). */
  sendIsNext: boolean;
  /** `AgentView.agent.not_ready_reason` while the agent can't take a message; null when it can. */
  notReadyReason: string | null;
  allowedHosts: readonly string[];
  onOpenGuardrails(): void;
  /** Bring Needs you up with its first card focused (the Next line's "Review"). */
  onReview(): void;
}

/** Example prompts: they fill the composer; the "org/repo" part is selected for typing over. */
const EXAMPLES: readonly string[] = [
  "validate org/repo: check the User-Agent",
  "validate org/repo: OAuth instead of PATs",
  "What does Connected ISV need?",
];
const REPO_SLOT = "org/repo";

const STATE_WORD = { done: "done", current: "now", todo: "not yet" } as const;

function Track({ stations, current }: { stations: Station[]; current: StationId | null }) {
  const now = stations.findIndex((s) => s.id === current);
  return (
    <div className="fp-first-trackbox">
    <ol className="fp-first-track" aria-label="Your first run" data-count={stations.length}>
      {stations.map((s, i) => {
        const state = s.done ? "done" : s.id === current ? "current" : "todo";
        return (
          <li
            key={s.id}
            className="fp-first-station"
            data-state={state}
            data-station={s.id}
            data-reached={i > 0 && stations[i - 1].done ? "" : undefined}
            aria-current={state === "current" ? "step" : undefined}
          >
            <span className="fp-first-node" aria-hidden="true" />
            <span className="fp-first-station-n" aria-hidden="true">
              {String(i + 1).padStart(2, "0")}
            </span>
            <span className="fp-first-station-name">{s.label}</span>
            <span className="fp-visually-hidden">{`, ${STATE_WORD[state]}`}</span>
          </li>
        );
      })}
    </ol>
    {/* Phones show five dots; the station that is now gets its name on one line under them */}
    {now >= 0 && (
      <p className="fp-first-now" aria-hidden="true">
        <span className="fp-first-station-n">{String(now + 1).padStart(2, "0")}</span> {stations[now].label}
      </p>
    )}
    </div>
  );
}

/** Both sign-ins, inline: the Connections popover's two cards, sharing its flows. */
function ConnectCards({ view, flows, now }: { view: ConnectionsView; flows: ConnectionFlows; now: Date }) {
  const d = flows.databricks;
  const g = flows.github;
  if (!d || !g) return null;
  const joined = d.background.state === "on" && !d.flow && g.state === "connected" && !g.flow;
  return (
    <div className="fp-conns fp-first-cards" data-joined={joined}>
      <span className="fp-conns-joint" aria-hidden="true" />
      <DeviceCodeCard {...databricksCard(view, d, flows, now)} />
      <DeviceCodeCard {...githubCard(view, g, flows)} />
    </div>
  );
}

function OutArrow() {
  return (
    <svg className="fp-out" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
      <path d="M3 7 7 3M3.5 3H7v3.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
    </svg>
  );
}

/** A link only to an allowed https host; plain text otherwise, never a dead link. */
function SafeLink({ href, hosts, children }: { href: string | null | undefined; hosts: readonly string[]; children: string }) {
  const safe = allowedHref(href, hosts);
  if (!safe) return <span className="fp-data">{children}</span>;
  return (
    <a className="fp-link" href={safe} target="_blank" rel="noopener noreferrer">
      {children}
      <OutArrow />
    </a>
  );
}

/** The strip's one line: what happens next, and where (spec §2.9 "What the screen offers"). */
function Hint({ state, allowedHosts, onReview }: Pick<FirstRunProps, "state" | "allowedHosts" | "onReview">) {
  const step = state.step!;
  const bay = step.run ? `Run ${bayNumber(step.run.seq)}` : "Your run";
  const review = (
    <button type="button" className="fp-text-btn" onClick={onReview}>
      Show me
    </button>
  );
  let text: ReactNode;
  // A run that ended is never "starting" or "working", whatever station it reached
  const ended = step.current !== null && step.current !== "connect" && step.current !== "ask" ? step.ended : null;
  switch (ended ? "ended" : step.current) {
    case "ended":
      text =
        ended === "stopped" ? (
          <>
            {bay} stopped before it opened a pull request. See why, and try it again, in Needs you. {review}
          </>
        ) : (
          `${bay} was cancelled. Ask the agent for another run to collect your first pull request.`
        );
      break;
    case "connect":
      text = "Starting a run needs both sign-ins.";
      break;
    case "ask":
      text = "Your message is with the agent; its reply is in the agent panel.";
      break;
    case "approve":
      text = step.proposal ? (
        <>The agent drafted a run. Nothing starts until you approve it. {review}</>
      ) : step.drafting ? (
        "The agent is drafting a run for you to approve."
      ) : (
        <>
          To start a run, name a repo: <span className="fp-data">validate org/repo: what to check</span>
        </>
      );
      break;
    case "watch":
      text = `${bay} is starting in a fresh Sandbox.`;
      break;
    case "step_in":
      text = (
        <>
          {bay} needs you before it can go on. {review}
        </>
      );
      break;
    case "collect": {
      const omni = step.run?.omni_session?.url ?? null;
      text = allowedHref(omni, allowedHosts) ? (
        <>
          {bay} is working. Open the live session to watch or steer:{" "}
          <SafeLink href={omni} hosts={allowedHosts}>
            Omni session
          </SafeLink>
        </>
      ) : (
        `${bay} is working in its Sandbox. Its pull request lands in Shipped.`
      );
      break;
    }
    default: {
      const pr = step.run?.pr;
      text = (
        <>
          Collected:{" "}
          {pr ? (
            <SafeLink href={pr.url} hosts={allowedHosts}>
              {`PR #${pr.number}`}
            </SafeLink>
          ) : (
            "your pull request"
          )}{" "}
          is in Shipped. That&apos;s the whole loop.{" "}
          <button type="button" className="fp-text-btn" onClick={state.finish}>
            Close the walkthrough
          </button>
        </>
      );
    }
  }
  return <p className="fp-first-hint">{text}</p>;
}

/** "Connect done." when a station fills while the page is open (never on the first read). */
function useStationNews(stations: Station[]): string {
  const [news, setNews] = useState("");
  const seen = useRef<Set<StationId> | null>(null);
  const doneIds = stations.filter((s) => s.done).map((s) => s.id);
  const key = doneIds.join(",");
  useEffect(() => {
    const now = new Set(doneIds);
    if (seen.current) {
      const fresh = stations.filter((s) => s.done && !seen.current!.has(s.id));
      if (fresh.length) {
        const next = stations.find((s) => !s.done);
        setNews(`${fresh.map((s) => `${s.label} done.`).join(" ")}${next ? ` Next: ${next.label}.` : ""}`);
      }
    }
    seen.current = now;
    // Keyed on the done set: `stations` is rebuilt on every render
  }, [key]);
  return news;
}

export function FirstRun({
  state,
  connections,
  flows,
  now,
  sendIsNext,
  notReadyReason,
  allowedHosts,
  onOpenGuardrails,
  onReview,
}: FirstRunProps) {
  const titleId = useId();
  const fieldRef = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const step = state.step!;
  const news = useStationNews(step.stations);
  const connected = step.stations[0].done;
  const view = connections.view;

  // The owner just connected both: focus moves on to the composer, the next thing to do, and
  // the joined dots draw in once (§4.2 #19; a reload that is already connected draws them still)
  const wasConnected = useRef(connected);
  const [justConnected, setJustConnected] = useState(false);
  const sectionRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (connected && !wasConnected.current && state.stage) {
      setJustConnected(true);
      // Only from the stage itself (or nowhere): never out of an open dialog, such as Connections
      const active = document.activeElement;
      if (!active || active === document.body || sectionRef.current?.contains(active)) {
        fieldRef.current?.focus({ preventScroll: true });
      }
    }
    wasConnected.current = connected;
  }, [connected, state.stage]);

  // An example lands in the field with its "org/repo" selected, in the same commit, so the very
  // next key press types over it
  const [picked, setPicked] = useState<{ text: string } | null>(null);
  const fill = (example: string) => {
    setText(example);
    setPicked({ text: example });
  };
  useLayoutEffect(() => {
    const field = fieldRef.current;
    if (!picked || !field) return;
    field.focus();
    const at = picked.text.indexOf(REPO_SLOT);
    if (at >= 0) field.setSelectionRange(at, at + REPO_SLOT.length);
    else field.setSelectionRange(picked.text.length, picked.text.length);
  }, [picked]);

  const send = (from: DOMRect | null) => {
    void state.send(text, from).then((sent) => sent && setText(""));
  };

  const live = (
    <p className="fp-visually-hidden" aria-live="polite">
      {news}
    </p>
  );

  if (!state.stage) {
    return (
      <section className="fp-first" data-mode="strip" aria-labelledby={titleId}>
        <div className="fp-first-strip">
          <h2 className="fp-label fp-first-striplabel" id={titleId}>
            First run
          </h2>
          <Track stations={step.stations} current={step.current} />
        </div>
        <div className="fp-first-strip-foot">
          <Hint state={state} allowedHosts={allowedHosts} onReview={onReview} />
          {step.current !== null && (
            <button type="button" className="fp-text-btn fp-first-skip" onClick={state.skip}>
              Skip the walkthrough
            </button>
          )}
        </div>
        {step.current === "connect" && view && <ConnectCards view={view} flows={flows} now={now} />}
        {live}
      </section>
    );
  }

  return (
    <section className="fp-first" data-mode="stage" aria-labelledby={titleId} ref={sectionRef}>
      <Track stations={step.stations} current={step.current} />
      <div className="fp-first-intro">
        <h2 className="fp-first-title" id={titleId}>
          What do you want validated?
        </h2>
        <p className="fp-first-sub">
          {connected
            ? "Name a repo and what to check. The agent drafts a run in a fresh Sandbox; nothing starts until you approve it."
            : "You can ask questions now. Starting a run needs both sign-ins."}
        </p>
      </div>
      {view && !connected && <ConnectCards view={view} flows={flows} now={now} />}
      {connected && (
        <p className="fp-first-joined" data-fresh={justConnected || undefined}>
          <span className="fp-first-dots" aria-hidden="true">
            <i />
            <i />
          </span>
          {view && view.missing_tools.length > 0
            ? `Databricks and GitHub are connected. This install is missing ${view.missing_tools.join(", ")}: ask whoever installed PartyFact.`
            : "Databricks and GitHub are connected. Runs can start."}
        </p>
      )}
      <StartComposer
        ref={fieldRef}
        text={text}
        onText={setText}
        onSend={send}
        busy={state.sending}
        primary={sendIsNext}
        error={state.sendError}
        notReadyReason={notReadyReason}
      />
      <figure className="fp-first-ghost pf-tokens">
        <EventDisplaySvg model={EMPTY_EVENT} />
        <figcaption className="fp-first-ghost-cap">
          <span className="fp-bay">01</span> Your first run appears here.{" "}
          <button type="button" className="fp-text-btn" onClick={onOpenGuardrails}>
            What the rings are
          </button>
        </figcaption>
      </figure>
      <div className="fp-first-examples" role="group" aria-label="Examples">
        {EXAMPLES.map((example) => (
          <button key={example} type="button" className="fp-first-example" onClick={() => fill(example)}>
            {example}
          </button>
        ))}
      </div>
      <div className="fp-first-foot">
        <button type="button" className="fp-text-btn" onClick={state.skip}>
          Skip the walkthrough
        </button>
      </div>
      {live}
    </section>
  );
}
