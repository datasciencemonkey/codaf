import { useLayoutEffect, useRef, useState } from "react";
import type { SkillAdditionView } from "../api/types";
import { AddSkill } from "./AddSkill";
import { InstallReadout, ShareBuiltin } from "./AgentAdvanced";
import { SaidLine, type Said, type SheetContext, type SheetSections } from "./AgentSheet";
import { SandboxSettings } from "./SandboxSettings";
import { SkillReview } from "./SkillReview";
import { SkillsLocation } from "./SkillsLocation";
import { NotifySwitch, WorkSwitch, type NotificationsSwitch } from "./WorkSwitch";

/**
 * The Agent sheet's developer sections (#394): reviewing, adding and placing skills, the Work
 * switch, Sandboxes and Advanced. `AgentSheet` puts each in its place and lends them its writes.
 */
export function agentSheetSections(
  sheet: SheetContext,
  { notifications, onSignIn }: { notifications: NotificationsSwitch; onSignIn(): void }
): SheetSections {
  return {
    reviews: <Reviews sheet={sheet} />,
    addSkill: <AddAndPlace sheet={sheet} />,
    work: <Work sheet={sheet} notifications={notifications} />,
    advanced: <Advanced sheet={sheet} onSignIn={onSignIn} />,
  };
}

function Reviews({ sheet }: { sheet: SheetContext }) {
  const { view, busy, errors, doAct, skills, knownReviews } = sheet;
  const heads = useRef(new Map<string, HTMLHeadingElement>());
  const reviews = view.pending_skills;

  // A skill that passed its check gets focus on its review, which is now listed
  const pendingIds = reviews.map((a) => a.addition_id).join(" ");
  useLayoutEffect(() => {
    const known = knownReviews.current;
    if (!known) return;
    const fresh = pendingIds.split(" ").find((id) => id && !known.has(id));
    if (fresh) {
      knownReviews.current = null;
      heads.current.get(fresh)?.focus();
    }
  }, [pendingIds, knownReviews]);

  if (reviews.length === 0) return null;
  const loc = view.skills_location;
  const reviewBlocked = !loc.can_write
    ? (loc.blocked_reason ?? "Sign in with a code first.")
    : !loc.catalog
      ? "Choose where skills are stored first."
      : null;
  // The view shows the newest 10; `pending_total` counts every one waiting (#233)
  const waiting = Math.max(view.pending_total ?? reviews.length, reviews.length);
  const more = waiting - reviews.length;
  return (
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
              if (el) heads.current.set(a.addition_id, el);
              else heads.current.delete(a.addition_id);
            }}
            onApprove={(addition) => void doAct(key, { type: "approve_skill", addition }, skills)}
            onDiscard={(addition) => void doAct(key, { type: "discard_skill", addition }, skills)}
          />
        );
      })}
      {more > 0 && (
        <p className="fp-muted fp-reviews-more">
          {more === 1 ? "1 more is waiting." : `${more} more are waiting.`} Decide these to see {more === 1 ? "it" : "them"}.
        </p>
      )}
    </div>
  );
}

function AddAndPlace({ sheet }: { sheet: SheetContext }) {
  const { view, busy, errors, doAct, skills, location, knownReviews } = sheet;
  const loc = view.skills_location;
  return (
    <>
      <AddSkill
        location={loc}
        maxUploadBytes={view.max_upload_bytes}
        busy={busy.has("add")}
        error={errors["add"] ?? null}
        onCheck={async (input) => {
          knownReviews.current = new Set(view.pending_skills.map((a) => a.addition_id));
          const ok = await doAct("add", { type: "check_skill", input }, { say: skills.say });
          if (!ok) knownReviews.current = null;
          return ok;
        }}
      />

      <SkillsLocation
        location={loc}
        open={location.open ?? (loc.can_write && loc.catalog === null)}
        onOpen={location.setOpen}
        busy={busy.has("location")}
        error={errors["location"] ?? null}
        onSave={(catalog) => void doAct("location", { type: "save_location", catalog }, skills)}
        inputRef={location.input}
      />
    </>
  );
}

function Work({ sheet, notifications }: { sheet: SheetContext; notifications: NotificationsSwitch }) {
  const { view, busy, errors, doAct } = sheet;
  const [sandboxSaid, setSandboxSaid] = useState<Said>(null);
  const sandboxLine = useRef<HTMLParagraphElement>(null);
  return (
    <>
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
        <NotifySwitch notifications={notifications} />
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
    </>
  );
}

function Advanced({ sheet, onSignIn }: { sheet: SheetContext; onSignIn(): void }) {
  const { view, busy, errors, doAct, location } = sheet;
  const [said, setSaid] = useState<Said>(null);
  const line = useRef<HTMLParagraphElement>(null);
  return (
    <section className="fp-sheet-section" aria-labelledby="floor-agent-advanced">
      <h3 className="fp-sheet-head" id="floor-agent-advanced">
        <span className="fp-label">Advanced</span>
      </h3>
      <p className="fp-muted">What this install&apos;s runs rely on, and a copy of the built-in skills for other tools.</p>
      <InstallReadout install={view.install} />
      <ShareBuiltin
        count={view.builtin.count}
        location={view.skills_location}
        busy={busy.has("share")}
        error={errors["share"] ?? null}
        onShare={() => void doAct("share", { type: "share_builtin" }, { say: setSaid })}
        onSignIn={onSignIn}
        onChooseLocation={() => {
          location.setOpen(true);
          // After the disclosure has opened
          window.setTimeout(() => location.input.current?.focus(), 0);
        }}
      />
      <SaidLine said={said} lineRef={line} />
    </section>
  );
}
