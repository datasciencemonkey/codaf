import type { AgentView, PreferenceView, SkillAdditionView, SkillView, WorkerView } from "../api/types";
import { revealHidden, type TextPart } from "./approvalText";

/**
 * The words of the Agent sheet (Floorplan spec §2.7, §6.8, #223). Pure.
 */

export const STATUS_WORD: Record<SkillView["status"], string> = {
  in_use: "In use",
  off: "Off",
  failed: "Couldn't load",
};

export type SkillGroupKey = "builtin" | "unity_catalog" | "added";

export const GROUP_LABEL: Record<SkillGroupKey, string> = {
  builtin: "Built in",
  unity_catalog: "From Unity Catalog",
  added: "Added by you",
};

export const BUILTIN_PART_LABEL = {
  builtin_databricks: "Databricks",
  builtin_partner: "Partner AI Dev-Kit",
} as const;

export const groupOf = (s: SkillView): SkillGroupKey =>
  s.source === "builtin_databricks" || s.source === "builtin_partner" ? "builtin" : s.source;

/**
 * The built-in pack, on (#264): the agent in chat reads every one from the app bundle, and every
 * run gets the Databricks skills and the Partner AI Dev-Kit: its track's bundle, or the whole kit
 * with no track (#334, `skills/partner.py` `partner_skills`).
 */
export const BUILTIN_NOTE =
  "The agent in chat and every run use these. Every run gets the Databricks skills and the Partner AI Dev-Kit: a run with a track gets its track's Dev-Kit skills, and a run without one gets all of them.";

/** The pack, off (#280): read at Sandbox prepare, so a run already going keeps its skills. */
export const BUILTIN_OFF_NOTE = "Off: new runs and the agent in chat won't use built-in skills.";

/** The same switch in the validation view (#378), where there are no runs. */
export const BUILTIN_NOTE_CHAT = "The agent in chat uses these: the Databricks skills and the Partner AI Dev-Kit.";
export const BUILTIN_OFF_NOTE_CHAT = "Off: the agent in chat won't use built-in skills.";

type Install = NonNullable<AgentView["install"]>;

/**
 * Whether the Sandboxes API answers the owner's secure-code sign-in (`install.sandboxes`, #278):
 * the last call's outcome, never a guess. A failed call does not prove the feature is off.
 */
export function sandboxesLine(sandboxes: Install["sandboxes"], now: number): string {
  if (sandboxes === null) return "Unknown: PartyFact couldn't check";
  if (sandboxes.state === "needs_sign_in") return "Checked once you sign in with a code";
  const checked = sandboxes.checked_at ? ` · checked ${ago(sandboxes.checked_at, now)}` : "";
  if (sandboxes.state === "reachable") return `Reachable${checked}`;
  const why = sandboxes.error === "TimeoutError" ? "timed out" : (sandboxes.error ?? "no answer");
  return `Not reachable (${why})${checked}`;
}

/** What every run's pf-judge is set up with (`install.injection_judge`): config, never a call. */
export function judgeLine(judge: Install["injection_judge"]): string {
  if (judge === null) return "Not set up on this install";
  const where = judge.warehouse_id ? `Warehouse ${judge.warehouse_id}` : "Warehouse found in each Sandbox";
  return `${where} · blocks at ${judge.block_threshold} and above, flags from ${judge.flag_threshold}`;
}

export const SOURCE_KIND_LABEL: Record<SkillAdditionView["source_kind"], string> = {
  upload: "Upload",
  git: "GitHub URL",
  uc: "Catalog name",
};

export const ORIGIN_LABEL: Record<PreferenceView["origin"], string> = {
  learned: "Learned automatically",
  suggested_in_chat: "Suggested in chat",
  added_by_you: "Added by you",
};

export const PREFERENCE_STATUS: Record<PreferenceView["status"], string> = {
  active: "In use",
  suggested: "Not used yet",
  replaced: "Replaced",
};

/** "612 B", "4.1 KiB". */
export function size(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KiB`;
}

/** "4s ago", "3m ago", "2h ago", "5d ago". */
export function ago(iso: string, now: number): string {
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86_400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86_400)}d ago`;
}

/** The Work line: what the worker is doing, in one sentence. */
export function workLine(worker: WorkerView): string {
  if (worker.paused) return "New runs are paused. Runs already going keep going.";
  if (worker.online === null) return "No worker has checked in yet.";
  if (worker.online === false) return "Runs aren't being picked up right now.";
  return "Runs are being picked up.";
}

/** How many skills are in each state, for the rack's legend. */
export function tally(skills: readonly SkillView[]): Record<SkillView["status"], number> {
  const out = { in_use: 0, off: 0, failed: 0 };
  for (const s of skills) out[s.status] += 1;
  return out;
}

/** Variation selectors: invisible, and a known way to smuggle bytes past a reviewer. */
const isVariation = (cp: number) => (cp >= 0xfe00 && cp <= 0xfe0f) || (cp >= 0xe0100 && cp <= 0xe01ef);
/** Private use: no meaning anyone else can see. Planes 15 and 16 are all private use. */
const isPrivate = (cp: number) => (cp >= 0xe000 && cp <= 0xf8ff) || cp >= 0xf0000;
const UNASSIGNED = /^\p{Cn}$/u;

/** Text or emoji presentation (U+FE0E/U+FE0F) after a symbol, an emoji or a keycap base is text. */
function presentsPrevious(cp: number, prev: number | null): boolean {
  if ((cp !== 0xfe0e && cp !== 0xfe0f) || prev === null) return false;
  return (
    (prev >= 0x2000 && prev < 0x3300) ||
    prev >= 0x1f000 ||
    prev === 0x23 ||
    prev === 0x2a ||
    (prev >= 0x30 && prev <= 0x39) ||
    prev === 0xa9 ||
    prev === 0xae
  );
}

/** What a skill file may not hide beyond `revealHidden`'s set: the validator lets these through. */
function hiddenInSkill(ch: string, prev: number | null): boolean {
  const cp = ch.codePointAt(0)!;
  if (isVariation(cp)) return !presentsPrevious(cp, prev);
  return isPrivate(cp) || UNASSIGNED.test(ch);
}

const chip = (cp: number): TextPart => ({ text: `U+${cp.toString(16).toUpperCase().padStart(4, "0")}`, hidden: true });

/**
 * A skill file as plain text with every character that would not show revealed: S4's
 * `revealHidden` set, plus variation selectors (an emoji's own presentation selector stays
 * text), private-use and unassigned code points. A CRLF line end is a line end; a lone CR is
 * revealed like any other control.
 */
export function revealFile(text: string): TextPart[] {
  const parts: TextPart[] = [];
  text.split("\r\n").forEach((line, i) => {
    if (i > 0) parts.push({ text: "\n", hidden: false });
    let prev: number | null = null;
    for (const part of revealHidden(line)) {
      if (part.hidden) {
        parts.push(part);
        prev = null;
        continue;
      }
      let plain = "";
      for (const ch of part.text) {
        if (hiddenInSkill(ch, prev)) {
          if (plain) parts.push({ text: plain, hidden: false });
          plain = "";
          parts.push(chip(ch.codePointAt(0)!));
          prev = null;
        } else {
          plain += ch;
          prev = ch.codePointAt(0)!;
        }
      }
      if (plain) parts.push({ text: plain, hidden: false });
    }
  });
  return parts;
}

export const hiddenCount = (parts: readonly TextPart[]) => parts.filter((p) => p.hidden).length;
