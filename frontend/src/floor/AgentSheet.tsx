import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import type { AgentView } from "../api/types";
import type { AgentAction, AgentOutcome } from "../state/agentActions";
import type { AgentState } from "../state/useAgentView";
import { AgentText } from "./AgentText";
import { LearnedList } from "./LearnedList";
import { EarlierConversations, type ConversationsContext } from "./EarlierConversations";
import { NewConversation } from "./NewConversation";
import { SkillList, SkillRack } from "./SkillList";
import "./agent.styles.css";

export type Said = { text: string; tone: "ok" | "err" } | null;

/** Where a write's words land, and which line takes focus when its control is gone. */
interface PerformOptions {
  say?: (said: Said) => void;
  line?: RefObject<HTMLParagraphElement | null>;
  errorsToLine?: boolean;
}

/** What the sheet lends the developer screens' sections (#394): the view, and one way to write. */
export interface SheetContext {
  view: AgentView;
  /** The writes in flight and the errors to show, by key. */
  busy: ReadonlySet<string>;
  errors: Readonly<Record<string, string>>;
  doAct(key: string, action: AgentAction, options?: PerformOptions): Promise<boolean>;
  /** The Skills section's line: its words, and focus. */
  skills: { say(said: Said): void; line: RefObject<HTMLParagraphElement | null> };
  /** Where skills are stored: open or folded (null until the owner chose), and its field. */
  location: { open: boolean | null; setOpen(open: boolean): void; input: RefObject<HTMLInputElement | null> };
  /** The reviews listed when a skill's check began: the new one takes focus. Null at rest. */
  knownReviews: RefObject<ReadonlySet<string> | null>;
}

/** The developer screens' sections, each in its own place in the sheet. */
export interface SheetSections {
  reviews: ReactNode;
  addSkill: ReactNode;
  work: ReactNode;
  advanced: ReactNode;
}

/** The words a write left: plain text, read out by the line's live region. */
export function SaidLine({ said, lineRef }: { said: Said; lineRef: React.Ref<HTMLParagraphElement> }) {
  return (
    <p className="fp-sheet-said" role="status" tabIndex={-1} ref={lineRef} data-tone={said?.tone}>
      {said && <AgentText text={said.text} />}
    </p>
  );
}

/**
 * The Agent sheet (Floorplan spec §2.7, #223), from `AgentView`: every skill the agent has by
 * source and whether it is in use, the built-in pack's one switch (#280), adding a skill through
 * a plain-text review, where skills are stored, the one Work switch, what the agent has learned,
 * New conversation and Earlier conversations (#303; New conversation replaced "Reset conversation
 * memory", which it covers), where runs go (#290: a new Sandbox for each run, or a reusable one),
 * and Advanced (#269): the install readout and sharing the built-in skills to Unity Catalog.
 * Writes go through `useAgentView` (`agentActions.ts`); the view is read again after each one, so
 * the sheet always shows what the server holds. The validation view (#378) shows the skills
 * (read-only but for the built-in switch), what the agent has learned, and the conversations: the
 * rest is about runs, or needs a route only developer mode has, and comes from the developer
 * screens (`sections`, `AgentSheetSections.tsx`). New conversation goes through
 * `useEarlierConversations`, shared with the agent panel's menu.
 */
export function AgentSheet({
  agent,
  conversations,
  developer,
  sections,
}: {
  agent: AgentState;
  /** New conversation and Earlier conversations (#303). */
  conversations: ConversationsContext;
  /** False in the validation view (#378). */
  developer: boolean;
  /** The developer screens' sections; null in the validation view, and until they have loaded. */
  sections: ((sheet: SheetContext) => SheetSections) | null;
}) {
  const { view, error, act } = agent;
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  const inFlight = useRef(new Set<string>());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [skillsSaid, setSkillsSaid] = useState<Said>(null);
  const [learnedSaid, setLearnedSaid] = useState<Said>(null);
  const [memorySaid, setMemorySaid] = useState<Said>(null);
  const skillsLine = useRef<HTMLParagraphElement>(null);
  const learnedLine = useRef<HTMLParagraphElement>(null);
  const memoryLine = useRef<HTMLParagraphElement>(null);
  const [locationOpen, setLocationOpen] = useState<boolean | null>(null);
  const knownReviews = useRef<ReadonlySet<string> | null>(null);
  const locationInput = useRef<HTMLInputElement>(null);

  /**
   * One write per control at a time. Its words land on the section's line (`say`), or beside
   * the control when it failed (`errors[key]`), or on the line too (`errorsToLine`) for a row
   * that has no room for them.
   */
  const perform = async (
    key: string,
    run: () => Promise<AgentOutcome>,
    { say, line, errorsToLine = false }: PerformOptions = {}
  ): Promise<boolean> => {
    if (inFlight.current.has(key)) return false;
    inFlight.current.add(key);
    setBusy(new Set(inFlight.current));
    setErrors(({ [key]: _gone, ...rest }) => rest);
    const focused = document.activeElement;
    try {
      const out = await run();
      if (out.ok) say?.({ text: out.said, tone: "ok" });
      else if (errorsToLine) say?.({ text: out.error, tone: "err" });
      else setErrors((prev) => ({ ...prev, [key]: out.error }));
      // A control that left with its write (a decided review, a removed row) hands focus on
      if (line && focused instanceof HTMLElement) focusAfter.current = { from: focused, to: line };
      return out.ok;
    } finally {
      inFlight.current.delete(key);
      setBusy(new Set(inFlight.current));
    }
  };
  const doAct = (key: string, action: AgentAction, opts?: PerformOptions) => perform(key, () => act(action), opts);

  const focusAfter = useRef<{ from: HTMLElement; to: React.RefObject<HTMLParagraphElement | null> } | null>(null);
  useLayoutEffect(() => {
    const f = focusAfter.current;
    if (!f) return;
    focusAfter.current = null;
    // Gone with the re-read, or folded away in a disclosure that closed
    const hidden = !f.from.isConnected || (f.from.closest("details:not([open])") !== null && !f.from.closest("summary"));
    if (hidden) f.to.current?.focus();
  });

  if (!view) {
    if (!error) return <p className="fp-muted">Loading…</p>;
    return (
      <p className="fp-sheet-error" role="alert">
        Couldn't load skills. Try again.{" "}
        <button type="button" className="fp-text-btn" onClick={() => void agent.reload()}>
          Try again
        </button>
      </p>
    );
  }

  const extra = sections?.({
    view,
    busy,
    errors,
    doAct,
    skills: { say: setSkillsSaid, line: skillsLine },
    location: { open: locationOpen, setOpen: setLocationOpen, input: locationInput },
    knownReviews,
  });

  return (
    <div className="fp-sheet-sections">
      <section className="fp-sheet-section" aria-labelledby="floor-agent-skills">
        <h3 className="fp-sheet-head" id="floor-agent-skills">
          <span className="fp-label">Skills</span>
          <span className="fp-count">{view.skills.length}</span>
        </h3>
        <p className="fp-muted">Skills the agent can use.{developer && " New skills apply from the next run."}</p>
        <SkillRack skills={view.skills} />
        <SaidLine said={skillsSaid} lineRef={skillsLine} />

        {extra?.reviews}

        <SkillList
          view={view}
          developer={developer}
          packBusy={busy.has("pack")}
          packError={errors["pack"] ?? null}
          removing={[...busy].find((k) => k.startsWith("skill:"))?.slice(6) ?? null}
          onSetPack={(enabled) => void doAct("pack", { type: "set_builtin_skills", enabled }, { say: setSkillsSaid })}
          onRemove={(skill) =>
            void doAct(`skill:${skill.skill_id}`, { type: "remove_skill", skill }, { say: setSkillsSaid, line: skillsLine, errorsToLine: true })
          }
          onReload={agent.reload}
        />

        {extra?.addSkill}
      </section>

      {extra?.work}

      <section className="fp-sheet-section" aria-labelledby="floor-agent-learned">
        <h3 className="fp-sheet-head" id="floor-agent-learned">
          <span className="fp-label">What I've learned</span>
          <span className="fp-count">{view.preferences.length}</span>
        </h3>
        <p className="fp-muted">What the agent is told, and where each one came from.</p>
        <SaidLine said={learnedSaid} lineRef={learnedLine} />
        <LearnedList
          preferences={view.preferences}
          busy={[...busy].find((k) => k.startsWith("pref:"))?.slice(5) ?? null}
          errors={Object.fromEntries(Object.entries(errors).flatMap(([k, v]) => (k.startsWith("pref:") ? [[k.slice(5), v]] : [])))}
          onUse={(preference) =>
            void doAct(`pref:${preference.preference_id}`, { type: "use_preference", preference }, { say: setLearnedSaid, line: learnedLine })
          }
          onRemove={(preference) =>
            void doAct(`pref:${preference.preference_id}`, { type: "remove_preference", preference }, { say: setLearnedSaid, line: learnedLine })
          }
        />
      </section>

      <section className="fp-sheet-section" aria-labelledby="floor-agent-memory">
        <h3 className="fp-sheet-head" id="floor-agent-memory">
          <span className="fp-label">Memory</span>
        </h3>
        <p className="fp-muted">
          The agent remembers this conversation: its latest messages, and a short summary of older ones. Start a new
          conversation when you want it to start fresh.
        </p>
        <SaidLine said={memorySaid} lineRef={memoryLine} />
        <NewConversation
          busy={busy.has("memory")}
          error={errors["memory"] ?? null}
          onStart={() => perform("memory", conversations.earlier.startNew, { say: setMemorySaid })}
          onDone={() => memoryLine.current?.focus()}
          onCancel={() => setErrors(({ memory: _gone, ...rest }) => rest)}
        />
      </section>

      <section className="fp-sheet-section" aria-labelledby="floor-agent-earlier">
        <h3 className="fp-sheet-head" id="floor-agent-earlier" tabIndex={-1}>
          <span className="fp-label">Earlier conversations</span>
          {conversations.earlier.list && <span className="fp-count">{conversations.earlier.list.total}</span>}
        </h3>
        <EarlierConversations context={conversations} />
      </section>

      {extra?.advanced}
    </div>
  );
}
