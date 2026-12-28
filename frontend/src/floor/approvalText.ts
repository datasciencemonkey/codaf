import type { ApprovalView } from "../api/types";

/**
 * The words and plain-text rules of Needs you (Floorplan spec §2.8, §6.7, #212). Pure.
 */

export const TITLES: Record<ApprovalView["kind"], string> = {
  // "Start", as the agent asks it ("Ready to start…?", #272): pressing it is the approval
  run_proposal: "Start this run?",
  command: "Allow this command?",
  tool_write: "Allow this change?",
  question: "The agent asks:",
  flagged_content: "Review flagged content",
};

export const KNOWN_KINDS: ReadonlySet<string> = new Set(Object.keys(TITLES));

/** What the owner did with something that waited for them. */
export type ReceiptVerb = "approved" | "allowed" | "denied" | "answered" | "retried" | "dismissed";

const VERBS: Record<ReceiptVerb, string> = {
  approved: "Approved",
  allowed: "Allowed",
  denied: "Denied",
  answered: "Answered",
  retried: "Tried again",
  dismissed: "Dismissed",
};

export const verbWord = (verb: ReceiptVerb) => VERBS[verb];

/** "14:02", in the owner's time zone. */
export function clock(ms: number): string {
  return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

/** How much text an approval covers: blank lines could push part of it out of sight (#191). */
export function textSize(text: string): string {
  const lines = text.split("\n").length;
  const bytes = new TextEncoder().encode(text).length;
  return `${lines} ${lines === 1 ? "line" : "lines"} · ${bytes} ${bytes === 1 ? "byte" : "bytes"}`;
}

/** The server's reason a command can never be allowed, in the product's words (§6.7). */
export function notAllowedText(reason: string | null): string {
  if (!reason || reason.startsWith("Never approvable: PartyFact self-protection")) {
    return "This command can't be allowed: it would change PartyFact itself.";
  }
  return `This command can't be allowed: ${reason.replace(/^(Not|Never) approvable:\s*/, "")}`;
}

export const agentName = (agent: string) => (agent === "codex" ? "Codex" : "Claude Code");

/**
 * Characters that change what text looks like without being seen: C0/C1 controls (not `\n`
 * and `\t`), bidi controls, zero-width and invisible formatting characters, the BOM.
 */
// Code point ranges, not literal characters: the source stays printable ASCII
const HIDDEN_RANGES: readonly (readonly [number, number])[] = [
  [0x00, 0x08],
  [0x0b, 0x1f],
  [0x7f, 0x9f],
  [0xad, 0xad],
  [0x34f, 0x34f],
  [0x61c, 0x61c],
  [0x115f, 0x1160],
  [0x17b4, 0x17b5],
  [0x180e, 0x180e],
  [0x200b, 0x200f],
  [0x2028, 0x202e],
  [0x2060, 0x2064],
  [0x2066, 0x206f],
  [0x3164, 0x3164],
  [0xfeff, 0xfeff],
  [0xffa0, 0xffa0],
  [0xfff9, 0xfffb],
  // Unicode tag characters: invisible, the usual carrier of hidden instructions
  [0xe0000, 0xe007f],
];

const isHidden = (cp: number) => HIDDEN_RANGES.some(([lo, hi]) => cp >= lo && cp <= hi);

/** Anything outside printable ASCII, `\n` and `\t`: what a command must not contain. */
const notShowable = (cp: number) => !(cp === 0x09 || cp === 0x0a || (cp >= 0x20 && cp <= 0x7e));

export interface TextPart {
  text: string;
  /** A character shown as its code point ("U+202E") instead of itself. */
  hidden: boolean;
}

/**
 * Split text so every character that could hide or reorder what the owner reads is shown as
 * its code point. `strict` (commands) treats everything outside printable ASCII so.
 */
export function revealHidden(text: string, { strict = false }: { strict?: boolean } = {}): TextPart[] {
  const hide = strict ? notShowable : isHidden;
  const parts: TextPart[] = [];
  let plain = "";
  for (const ch of text) {
    const cp = ch.codePointAt(0)!;
    if (hide(cp)) {
      if (plain) parts.push({ text: plain, hidden: false });
      plain = "";
      parts.push({ text: `U+${cp.toString(16).toUpperCase().padStart(4, "0")}`, hidden: true });
    } else {
      plain += ch;
    }
  }
  if (plain || parts.length === 0) parts.push({ text: plain, hidden: false });
  return parts;
}

/** An https URL on a host the contract allows (`ConnectionsView.allowed_link_hosts`), else null. */
export function allowedHref(href: string | null | undefined, hosts: readonly string[]): string | null {
  if (!href) return null;
  try {
    const url = new URL(href);
    return url.protocol === "https:" && hosts.includes(url.hostname) ? url.href : null;
  } catch {
    return null;
  }
}

/** Where a card sits on the page, so a bay can jump to it. */
export const cardAnchorId = (key: string) => `fp-card-${key.replace(/[^A-Za-z0-9_-]/g, "-")}`;
