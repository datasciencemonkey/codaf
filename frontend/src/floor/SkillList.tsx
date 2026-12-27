import { useId, useRef, useState } from "react";
import type { AgentView, SkillView } from "../api/types";
import { CloseIcon } from "../components/Icons";
import { AgentText } from "./ApprovalCard";
import { ConfirmButton } from "./ConfirmButton";
import {
  BUILTIN_NOTE,
  BUILTIN_NOTE_CHAT,
  BUILTIN_OFF_NOTE,
  BUILTIN_OFF_NOTE_CHAT,
  BUILTIN_PART_LABEL,
  GROUP_LABEL,
  STATUS_WORD,
  groupOf,
  tally,
  type SkillGroupKey,
} from "./agentSheetText";

/** Rows a group shows before "Show all". */
const PREVIEW = 3;

/** In use: a filled square. Off: an outline. Couldn't load: a low bar (StateMark's shapes). */
export function SkillMark({ status }: { status: SkillView["status"] }) {
  return (
    <svg className="fp-skill-mark" data-status={status} viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
      {status === "in_use" && <rect x="2" y="2" width="8" height="8" />}
      {status === "off" && <rect x="2.5" y="2.5" width="7" height="7" />}
      {status === "failed" && <rect x="1" y="6" width="10" height="4" />}
    </svg>
  );
}

/**
 * The rack: one slot per skill, in list order, grouped by source. A slot fills when its skill
 * comes into use, in a left-to-right sweep when many do at once (the built-in pack on). It is a
 * picture of the legend under it, so assistive tech reads the legend.
 */
function Rack({ skills }: { skills: readonly SkillView[] }) {
  const groups: SkillView[][] = [];
  let last: string | null = null;
  for (const s of skills) {
    if (s.source !== last) groups.push([]);
    groups[groups.length - 1].push(s);
    last = s.source;
  }
  let i = 0;
  return (
    <div className="fp-rack" aria-hidden="true">
      {groups.map((g, gi) => (
        <span className="fp-rack-group" key={gi}>
          {g.map((s) => (
            <span key={s.skill_id} className="fp-rack-slot" data-status={s.status} style={{ ["--i" as string]: i++ }} />
          ))}
        </span>
      ))}
    </div>
  );
}

function Legend({ skills }: { skills: readonly SkillView[] }) {
  const t = tally(skills);
  const parts = (["in_use", "off", "failed"] as const).filter((k) => k === "in_use" || t[k] > 0);
  return (
    <p className="fp-rack-legend">
      {parts.map((k) => (
        <span key={k} className="fp-rack-key">
          <SkillMark status={k} />
          <span className="fp-data">{t[k]}</span> {STATUS_WORD[k].toLowerCase()}
        </span>
      ))}
    </p>
  );
}

/** Every skill at a glance: the rack and its legend (what is in use, off, or failed). */
export function SkillRack({ skills }: { skills: readonly SkillView[] }) {
  return (
    <div className="fp-rack-wrap">
      <Rack skills={skills} />
      <Legend skills={skills} />
    </div>
  );
}

function SkillRow({
  skill,
  onRemove,
  busy,
  writable,
}: {
  skill: SkillView;
  onRemove?(skill: SkillView): void;
  busy: boolean;
  writable: boolean;
}) {
  // Only the built-ins are PartyFact's own words. An added skill is its author's, and a Unity
  // Catalog skill may be anyone's with access to the schema: revealed, never trusted.
  const untrusted = skill.source === "added" || skill.source === "unity_catalog";
  return (
    <li className="fp-skill-row" data-status={skill.status}>
      <SkillMark status={skill.status} />
      <span className="fp-skill-name">{untrusted ? <AgentText text={skill.name} /> : skill.name}</span>
      <span className="fp-skill-desc" title={untrusted ? undefined : skill.description}>
        {untrusted ? <AgentText text={skill.description} /> : skill.description}
      </span>
      <span className="fp-skill-status">{STATUS_WORD[skill.status]}</span>
      {onRemove && skill.can_remove && (
        <ConfirmButton
          label={`Remove ${skill.name}`}
          note="Later runs won't have it."
          busy={busy}
          disabled={!writable}
          onConfirm={() => onRemove(skill)}
        >
          <CloseIcon size={12} />
        </ConfirmButton>
      )}
      {skill.status === "failed" && skill.status_reason && (
        <span className="fp-skill-reason">
          <AgentText text={skill.status_reason} />
        </span>
      )}
    </li>
  );
}

function Rows({
  skills,
  expanded,
  onExpand,
  onRemove,
  removing,
  label,
  writable,
}: {
  skills: readonly SkillView[];
  writable: boolean;
  expanded: boolean;
  onExpand(): void;
  onRemove?(skill: SkillView): void;
  removing: string | null;
  label: string;
}) {
  const shown = expanded ? skills : skills.slice(0, PREVIEW);
  return (
    <>
      <ul className="fp-skill-rows" aria-label={label}>
        {shown.map((s) => (
          <SkillRow key={s.skill_id} skill={s} onRemove={onRemove} busy={removing === s.skill_id} writable={writable} />
        ))}
      </ul>
      {skills.length > PREVIEW && (
        <button type="button" className="fp-text-btn fp-skill-more" aria-expanded={expanded} onClick={onExpand}>
          {expanded ? "Show fewer" : `Show all ${skills.length}`}
        </button>
      )}
    </>
  );
}

/**
 * The built-in pack's one switch (#280, owner: the whole pack or none). On by default; it turns
 * off while the view says it can (`can_turn_off`) and back on from `state` alone: `can_turn_on`
 * is the old share-to-UC turn-on's, always false (project-knowhow/builtin-skills-pack-280.md).
 */
function BuiltinSwitch({
  developer,
  builtin,
  busy,
  error,
  onSet,
}: {
  developer: boolean;
  builtin: AgentView["builtin"];
  busy: boolean;
  error: string | null;
  onSet(enabled: boolean): void;
}) {
  const labelId = useId();
  const noteId = useId();
  const on = builtin.state === "on";
  const can = on ? builtin.can_turn_off === true : builtin.state === "off";
  return (
    <>
      <div className="fp-switch-row">
        <span id={labelId}>Built-in skills</span>
        <button
          type="button"
          role="switch"
          aria-checked={on}
          aria-labelledby={labelId}
          aria-describedby={noteId}
          aria-busy={busy || undefined}
          disabled={busy || !can}
          className="fp-switch"
          onClick={() => onSet(!on)}
        >
          <span className="fp-switch-knob" aria-hidden="true" />
        </button>
      </div>
      <p className="fp-muted fp-skill-note" id={noteId}>
        {developer ? (on ? BUILTIN_NOTE : BUILTIN_OFF_NOTE) : on ? BUILTIN_NOTE_CHAT : BUILTIN_OFF_NOTE_CHAT}
      </p>
      {error && (
        <p className="fp-sheet-error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

const GROUPS: SkillGroupKey[] = ["builtin", "unity_catalog", "added"];

/**
 * Every skill the agent has, grouped by source, each with its status (spec §2.7): what the
 * owner asked for when they couldn't tell which skills were used. Built-in skills are listed
 * on or off, under the pack's one switch; each row reads In use or Off with the pack.
 */
export function SkillList({
  view,
  developer = true,
  packBusy,
  packError,
  removing,
  onSetPack,
  onRemove,
  onReload,
}: {
  view: AgentView;
  /**
   * False in the validation view (#378): nothing is removed here, and a source with no skill to
   * show is left out (it has no sign-in to offer for it).
   */
  developer?: boolean;
  /** The pack's switch is being written. */
  packBusy: boolean;
  /** Why the last switch failed, beside it. */
  packError: string | null;
  removing: string | null;
  onSetPack(enabled: boolean): void;
  onRemove(skill: SkillView): void;
  /** Read the agent view again (after Unity Catalog couldn't be read). */
  onReload(): Promise<void>;
}) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const ucHead = useRef<HTMLHeadingElement>(null);
  // The button leaves once the read works: focus goes to the group it read
  const readAgain = () => void onReload().then(() => ucHead.current?.focus());
  const toggle = (key: string) => setExpanded((open) => (open === key ? null : key));
  const loc = view.skills_location;
  const remove = developer ? onRemove : undefined;
  // No Unity Catalog skills means "none" only when the catalog could be read (#233: a failed read
  // has its own reason); added skills are PartyFact's own records, listed signed in or not
  const unread = !developer
    ? null
    : !loc.can_write
    ? "Sign in with a code to list your skills."
    : !loc.catalog
      ? "Save the catalog to list your skills."
      : loc.list_failed_reason;

  return (
    <div className="fp-skills">
      {GROUPS.map((group) => {
        const skills = view.skills.filter((s) => groupOf(s) === group);
        if (!developer && group !== "builtin" && skills.length === 0) return null;
        const headId = `floor-skills-${group}`;
        return (
          <div className="fp-skill-group" role="group" aria-labelledby={headId} key={group}>
            <h4 className="fp-skill-group-head" id={headId} tabIndex={-1} ref={group === "unity_catalog" ? ucHead : undefined}>
              <span className="fp-label">{GROUP_LABEL[group]}</span>
              <span className="fp-skill-group-rule" aria-hidden="true" />
              {/* Unread is not none: the count is a dash until the catalog can be read */}
              <span className="fp-count">{group === "unity_catalog" && unread ? "–" : skills.length}</span>
            </h4>
            {group === "builtin" ? (
              <>
                <BuiltinSwitch developer={developer} builtin={view.builtin} busy={packBusy} error={packError} onSet={onSetPack} />
                {(["builtin_databricks", "builtin_partner"] as const).map((part) => {
                  const rows = skills.filter((s) => s.source === part);
                  return (
                    <div className="fp-skill-part" key={part}>
                      <p className="fp-skill-part-head">
                        {BUILTIN_PART_LABEL[part]} <span className="fp-count">{rows.length}</span>
                      </p>
                      <Rows
                        skills={rows}
                        label={BUILTIN_PART_LABEL[part]}
                        expanded={expanded === part}
                        onExpand={() => toggle(part)}
                        onRemove={remove}
                        removing={removing}
                        writable={loc.can_write}
                      />
                    </div>
                  );
                })}
              </>
            ) : group === "unity_catalog" && unread ? (
              <p className="fp-muted fp-skill-empty">
                <AgentText text={unread} />
                {loc.list_failed_reason && unread === loc.list_failed_reason && (
                  <>
                    {" "}
                    {/* The reason already says "Try again.": the button says what it does */}
                    <button type="button" className="fp-text-btn" onClick={readAgain}>
                      Read again
                    </button>
                  </>
                )}
              </p>
            ) : skills.length === 0 ? (
              <p className="fp-muted fp-skill-empty">No skills yet.</p>
            ) : (
              <Rows
                skills={skills}
                label={GROUP_LABEL[group]}
                expanded={expanded === group}
                onExpand={() => toggle(group)}
                onRemove={remove}
                removing={removing}
                writable={loc.can_write}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}
