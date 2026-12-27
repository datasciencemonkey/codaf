import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { SkillAdditionView } from "../api/types";
import type { AgentAction, AgentOutcome } from "../state/agentActions";
import type { AgentState } from "../state/useAgentView";
import { AddSkill } from "./AddSkill";
import { InstallReadout, ShareBuiltin } from "./AgentAdvanced";
import { AgentText } from "./ApprovalCard";
import { LearnedList } from "./LearnedList";
import { EarlierConversations, type ConversationsContext } from "./EarlierConversations";
import { NewConversation } from "./NewConversation";
import { SkillList, SkillRack } from "./SkillList";
import { SkillReview } from "./SkillReview";
import { SkillsLocation } from "./SkillsLocation";
import { NotifySwitch, WorkSwitch, type NotificationsSwitch } from "./WorkSwitch";
import { SandboxSettings } from "./SandboxSettings";
import "./agent.styles.css";

type Said = { text: string; tone: "ok" | "err" } | null;

/** The words a write left: plain text, read out by the line's live region. */
function SaidLine({ said, lineRef }: { said: Said; lineRef: React.Ref<HTMLParagraphElement> }) {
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
 * rest is about runs, or needs a route only developer mode has. New conversation goes through
 * `useEarlierConversations`, shared with the agent panel's menu.
 */
export function AgentSheet({
  agent,
  conversations,
  notifications,
  onSignIn,
  developer = true,
}: {
  agent: AgentState;
  /** New conversation and Earlier conversations (#303). */
  conversations: ConversationsContext;
  /** The desktop-notifications opt-in (spec §2.10); the sheet leaves it out without one. */
  notifications?: NotificationsSwitch;
  onSignIn?: () => void;
  /** False in the validation view (#378). */
  developer?: boolean;
}) {
  const { view, error, act } = agent;
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  const inFlight = useRef(new Set<string>());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [skillsSaid, setSkillsSaid] = useState<Said>(null);
  const [learnedSaid, setLearnedSaid] = useState<Said>(null);
  const [memorySaid, setMemorySaid] = useState<Said>(null);
  const [advancedSaid, setAdvancedSaid] = useState<Said>(null);
  const [sandboxSaid, setSandboxSaid] = useState<Said>(null);
  const sandboxLine = useRef<HTMLParagraphElement>(null);
  const skillsLine = useRef<HTMLParagraphElement>(null);
  const learnedLine = useRef<HTMLParagraphElement>(null);
  const memoryLine = useRef<HTMLParagraphElement>(null);
  const advancedLine = useRef<HTMLParagraphElement>(null);
  const [locationOpen, setLocationOpen] = useState<boolean | null>(null);
  const reviewHeads = useRef(new Map<string, HTMLHeadingElement>());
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
    { say, line, errorsToLine = false }: { say?: (said: Said) => void; line?: React.RefObject<HTMLParagraphElement | null>; errorsToLine?: boolean } = {}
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
  const doAct = (key: string, action: AgentAction, opts?: Parameters<typeof perform>[2]) => perform(key, () => act(action), opts);

  const focusAfter = useRef<{ from: HTMLElement; to: React.RefObject<HTMLParagraphElement | null> } | null>(null);
  useLayoutEffect(() => {
    const f = focusAfter.current;
    if (!f) return;
    focusAfter.current = null;
    // Gone with the re-read, or folded away in a disclosure that closed
    const hidden = !f.from.isConnected || (f.from.closest("details:not([open])") !== null && !f.from.closest("summary"));
    if (hidden) f.to.current?.focus();
  });

  // A skill that passed its check gets focus on its review, which is now listed
  const pendingIds = view?.pending_skills.map((a) => a.addition_id).join(" ") ?? "";
  useLayoutEffect(() => {
    const known = knownReviews.current;
    if (!known) return;
    const fresh = pendingIds.split(" ").find((id) => id && !known.has(id));
    if (fresh) {
      knownReviews.current = null;
      reviewHeads.current.get(fresh)?.focus();
    }
  }, [pendingIds]);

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

  const loc = view.skills_location;
  const reviewBlocked = !loc.can_write
    ? (loc.blocked_reason ?? "Sign in with a code first.")
    : !loc.catalog
      ? "Choose where skills are stored first."
      : null;
  const whereOpen = locationOpen ?? (loc.can_write && loc.catalog === null);
  const openLocation = () => {
    setLocationOpen(true);
    // After the disclosure has opened
    window.setTimeout(() => locationInput.current?.focus(), 0);
  };
  const reviews = developer ? view.pending_skills : [];
  // The view shows the newest 10; `pending_total` counts every one waiting (#233)
  const waiting = developer ? Math.max(view.pending_total ?? reviews.length, reviews.length) : 0;
  const more = waiting - reviews.length;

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

        {reviews.length > 0 && (
          <div className="fp-reviews" role="group" aria-labelledby="floor-agent-reviews">
            <h4 className="fp-skill-group-head" id="floor-agent-reviews">
              <span className="fp-label">Waiting for your review</span>
              <span className="fp-skill-group-rule" aria-hidden="true" />
              <span className="fp-count">{waiting}</span>
            </h4>
            {reviews.map((a: SkillAdditionView) => {
              const key = `review:${a.addition_id}`;
              return (
                  <SkillReview
                    key={`${a.addition_id}:${a.bundle_sha256}`}
                    addition={a}
                    blocked={reviewBlocked}
                    canDiscard={loc.can_write}
                    busy={busy.has(key)}
                    error={errors[key] ?? null}
                    headingRef={(el) => {
                      if (el) reviewHeads.current.set(a.addition_id, el);
                      else reviewHeads.current.delete(a.addition_id);
                    }}
                    onApprove={(addition) => void doAct(key, { type: "approve_skill", addition }, { say: setSkillsSaid, line: skillsLine })}
                    onDiscard={(addition) => void doAct(key, { type: "discard_skill", addition }, { say: setSkillsSaid, line: skillsLine })}
                  />
              );
            })}
            {more > 0 && (
              <p className="fp-muted fp-reviews-more">
                {more === 1 ? "1 more is waiting." : `${more} more are waiting.`} Decide these to see {more === 1 ? "it" : "them"}.
              </p>
            )}
          </div>
        )}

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

        {developer && (<>
        <AddSkill
          location={loc}
          maxUploadBytes={view.max_upload_bytes}
          busy={busy.has("add")}
          error={errors["add"] ?? null}
          onCheck={async (input) => {
            knownReviews.current = new Set(reviews.map((a) => a.addition_id));
            const ok = await doAct("add", { type: "check_skill", input }, { say: setSkillsSaid });
            if (!ok) knownReviews.current = null;
            return ok;
          }}
        />

        <SkillsLocation
          location={loc}
          open={whereOpen}
          onOpen={setLocationOpen}
          busy={busy.has("location")}
          error={errors["location"] ?? null}
          onSave={(catalog) => void doAct("location", { type: "save_location", catalog }, { say: setSkillsSaid, line: skillsLine })}
          inputRef={locationInput}
        />
        </>)}
      </section>

      {developer && (<>
      <section className="fp-sheet-section" aria-labelledby="floor-agent-work">
        <h3 className="fp-sheet-head" id="floor-agent-work">
          <span className="fp-label">Work</span>
        </h3>
        <WorkSwitch
          worker={view.worker}
          busy={busy.has("pause")}
          onToggle={() => void doAct("pause", { type: "set_paused", paused: !view.worker.paused })}
        />
        {errors["pause"] && (
          <p className="fp-sheet-error" role="alert">
            {errors["pause"]}
          </p>
        )}
        {notifications && <NotifySwitch notifications={notifications} />}
      </section>

      <section className="fp-sheet-section" aria-labelledby="floor-agent-sandboxes">
        <h3 className="fp-sheet-head" id="floor-agent-sandboxes">
          <span className="fp-label">Sandboxes</span>
        </h3>
        <p className="fp-muted">Where runs go: a new Sandbox for each run, or one Sandbox PartyFact made that you can go into afterwards.</p>
        <SandboxSettings
          settings={view.sandboxes}
          busy={busy}
          errors={errors}
          onAct={(key, action) => void doAct(key, action, { say: setSandboxSaid, line: sandboxLine })}
        />
        <SaidLine said={sandboxSaid} lineRef={sandboxLine} />
      </section>
      </>)}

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

      {developer && (
      <section className="fp-sheet-section" aria-labelledby="floor-agent-advanced">
        <h3 className="fp-sheet-head" id="floor-agent-advanced">
          <span className="fp-label">Advanced</span>
        </h3>
        <p className="fp-muted">What this install&apos;s runs rely on, and a copy of the built-in skills for other tools.</p>
        <InstallReadout install={view.install} />
        <ShareBuiltin
          count={view.builtin.count}
          location={loc}
          busy={busy.has("share")}
          error={errors["share"] ?? null}
          onShare={() => void doAct("share", { type: "share_builtin" }, { say: setAdvancedSaid })}
          onSignIn={onSignIn}
          onChooseLocation={openLocation}
        />
        <SaidLine said={advancedSaid} lineRef={advancedLine} />
      </section>
      )}
    </div>
  );
}
