import { revealHidden } from "../floor/approvalText";
import type { ChecklistItem, Evidence, FileKind, ItemStatus, NextStep, PartnerType, ProofSource, Stop, ValidationStage, ValidationView } from "../api/validations";
import type { MarkKind } from "../floor/StateMark";

/**
 * Every word the validation screens say about a state (#379). Nothing here may read as a verdict:
 * only a Databricks partner engineer decides, so no "passed", "certified" or "verified".
 */

export const STAGES: readonly { id: ValidationStage; name: string }[] = [
  { id: "describe", name: "Describe" },
  { id: "show", name: "Show" },
  { id: "prove", name: "Prove" },
  { id: "review", name: "Review" },
  { id: "send", name: "Send" },
];

export const PARTNER_TYPES: readonly { id: PartnerType; name: string; what: string }[] = [
  { id: "connected_isv", name: "Connected product", what: "Your product runs outside Databricks and connects to a customer's workspace." },
  { id: "built_on", name: "Built on Databricks", what: "Your product runs on Databricks, in a workspace you manage." },
  { id: "delta_sharing", name: "Data sharing", what: "You share data with customers through OpenSharing." },
  { id: "mcpm", name: "MCP server", what: "You offer an MCP server that customers add from the Marketplace." },
];

export const typeName = (track: PartnerType | null) => PARTNER_TYPES.find((t) => t.id === track)?.name ?? "Type not set yet";

export const isPartnerType = (value: string | undefined): value is PartnerType => PARTNER_TYPES.some((t) => t.id === value);

export const STATUS: Readonly<Record<ItemStatus, { word: string; mark: MarkKind }>> = {
  failed: { word: "Evidence speaks against it", mark: "stopped" },
  conflict: { word: "Your evidence disagrees", mark: "stopped" },
  open: { word: "Nothing shown yet", mark: "queued" },
  unclear: { word: "We looked and did not find it", mark: "queued" },
  shown: { word: "Seen, but it needs another kind of proof", mark: "starting" },
  partly: { word: "Partly shown", mark: "publishing" },
  claimed: { word: "You told us this. Databricks will check it.", mark: "waiting" },
  verified: { word: "Evidence found", mark: "shipped" },
  not_applicable: { word: "Does not apply", mark: "cancelled" },
  databricks: { word: "Later, with Databricks", mark: "queued" },
};

/** In place of `failed` and `conflict` while nobody said whether the item applies: nothing counts against it yet (#455). */
export const MAY_NOT_APPLY: { word: string; mark: MarkKind } = { word: "It may not apply: its question has no answer yet", mark: "waiting" };

export const WHO: Readonly<Record<ChecklistItem["who"], string>> = {
  app: "PartyFact checks this",
  partner_proof: "You show this",
  partner_confirms: "You confirm this",
  databricks: "Databricks does this",
};

/** What a proof source is, as the end of "Show it with …". */
export const SOURCE: Readonly<Record<ProofSource, string>> = {
  demo: "a clip",
  document: "a document",
  diagram: "a diagram",
  log: "your logs",
  repo: "your code",
};

export const EVIDENCE_FROM: Readonly<Record<Evidence["source"], string>> = {
  demo: "Your demo",
  document: "Your document",
  diagram: "Your diagram",
  log: "Your logs",
  repo: "Your code",
  partner: "You",
};

export const EVIDENCE_SAYS: Readonly<Record<Evidence["answer"], string>> = {
  supports: "shows this",
  contradicts: "speaks against this",
  not_found: "does not show this",
};

export const FILE_NAME: Readonly<Record<FileKind, string>> = {
  demo: "Demo",
  diagram: "Diagram",
  other: "Document",
  repo_bundle: "Code bundle",
};

/** Why a file could not be used, and what to do. The contract gives only the code. */
const REJECTED: Readonly<Record<string, string>> = {
  file_changed: "The stored file is not the one you uploaded. Upload it again.",
  empty: "The file is empty. Choose another one.",
  too_large: "The file is too large. Upload a shorter or smaller one.",
  type_not_allowed: "This type of file is not accepted here.",
  wrong_content: "The content does not match the file's ending. Export it again in the format you want.",
  broken_file: "The file is damaged or cut off. Export it again.",
  trailing_data: "The file has extra data after its end. Export it again.",
  git_bundle: "This is a git bundle, not a document.",
  archive: "This is an archive, or has one inside. Upload each file by itself.",
  patch: "This text is a code change. Describe the change in words instead.",
  not_text: "This is not plain text. Save it as UTF-8 text.",
  attachment: "Another file is attached inside this one. Remove it first.",
  pdf_locked: "The PDF has a password. Save it without one.",
  pdf_unreadable: "Parts of the PDF cannot be read. Print it to a new PDF and upload that one.",
  no_duration: "The video does not say how long it is. Export it again as mp4.",
  no_video: "The file has sound but no picture. Upload a screen recording.",
};
/** What a text file had in it (#444). The server says only the kind, never the text. */
const SECRET: Readonly<Record<string, string>> = {
  secret_databricks_pat: "a Databricks token",
  secret_databricks_oauth_secret: "a Databricks OAuth secret",
  secret_github_token: "a GitHub token",
  secret_github_fine_grained: "a GitHub token",
  secret_aws_access_key: "an AWS access key",
  secret_private_key_pem: "a private key",
  secret_openai_or_anthropic_key: "an OpenAI or Anthropic key",
  secret_signed_token: "a sign-in token",
  secret_url_password: "a web or database address with a password in it",
  secret_labelled_password: "a password or a secret key",
  secret_labelled_token: "a token or a secret",
};
export const looksLike = (kinds: readonly string[]) => [...new Set(kinds.map((k) => SECRET[`secret_${k}`] ?? "a password or a token"))].join(" and ");
/** Where in a file something was seen. A page is that of the first thing the reader quoted. */
export const placeIn = ({ start_s, page }: { start_s: number | null; page: number | null }) =>
  start_s !== null ? ` at ${clock(start_s)}` : page !== null ? `, on or near page ${page},` : "";
export function rejectedWords(code: string | null, limit: number | null = null): string {
  if (code === "demos_too_long") {
    return `With it, your clips would be longer than ${limit === null ? "they may be" : lengthInWords(limit)} together. Upload a shorter one, or remove another clip and upload this one again.`;
  }
  if (code?.startsWith("secret_")) {
    return `The text has what looks like ${SECRET[code] ?? "a password or a token"}. Take it out and upload the file again. If it is not a real one, write <your-token> in its place.`;
  }
  return REJECTED[code ?? ""] ?? "This file could not be opened. Export it again and upload the new one.";
}

/** The file that was sent for this step and could not be used, by name, and why (#511). */
export const refusedWords = ({ refused_file: file }: NextStep): string | null =>
  file && `${nameText(file.name)}: ${rejectedWords(file.reject_code, file.demo_limit_s)}`;

export const ALERT: Readonly<Record<ValidationView["alerts"][number]["kind"], string>> = {
  new_check_started: "The yearly check has started. It needs your recording and your diagram again. Your description and your answers are still here.",
  no_longer_compliant: "Something you showed before no longer holds.",
  needs_new_evidence: "This needs newer evidence.",
  time_to_check_again: "It is time for the yearly check.",
};

/** Where a validation stands, on its card in the list and in the chat. */
export const stageName = (v: Pick<ValidationView, "stage" | "sent_at">) =>
  v.sent_at ? "In your outbox" : (STAGES.find((s) => s.id === v.stage)?.name ?? "");

/** Whose turn it is. Databricks' only by the partner's own word, so never that it is waiting or reviewing (#511), before a receipt exists (#381). */
export const TURN: Readonly<Record<NextStep["who"], string>> = {
  you: "Your next step",
  app: "PartyFact is working",
  databricks: "Nothing needs you now",
};

/** What the server says once a package is sent; said here too, until the page has read it. */
export const SENT = "Your package was put in your outbox. Tell your Databricks partner contact that it is ready, if you have not yet.";

/** What keeps a package from being sent, and where to do something about it. */
export const STOP: Readonly<Record<Stop, string>> = {
  track_not_confirmed: "The partner type is not confirmed yet.",
  expectations_not_confirmed: "The description is not written yet.",
  no_demo: "There is no demo that could be opened yet.",
  no_diagram: "There is no diagram that could be opened yet.",
  must_pass_failed: "Something you showed speaks against a must-have item.",
  must_pass_conflict: "Your evidence disagrees about a must-have item.",
  question_unanswered: "Something you showed speaks against an item that may not apply. Its question needs your answer first.",
  points_not_confirmed: "A moment of your demo still needs your answer: yes, other words, or leave it out.",
  score_too_low: "The score is under 60.",
  still_checking: "Your logs or your code are still being looked at again in this check.",
  already_sent: "The package of this check is already in your outbox.",
};

/** "1:12": a moment in a clip. */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** "15 minutes", as the server's own refusals say a limit. */
export const lengthInWords = (seconds: number) => `${Math.floor(seconds / 60)} minutes`;

/** "1:12" or "72" as seconds; null when it is neither. */
export function secondsOf(text: string): number | null {
  const match = /^\s*(?:(\d{1,3}):)?(\d{1,4})\s*$/.exec(text);
  if (!match || (match[1] !== undefined && Number(match[2]) > 59)) return null;
  return Number(match[1] ?? 0) * 60 + Number(match[2]);
}

export const megabytes = (bytes: number) => (bytes < 100_000 ? "under 0.1 MB" : `${(bytes / 1_000_000).toFixed(bytes < 10_000_000 ? 1 : 0)} MB`);

/** What this check did not look at again, because it is the same as then (#451). */
export const fromCheck = (check: number | null) => (check === null ? "" : `, from check ${check}`);

/** Evidence that has no file name of its own to be called by. */
export const NOT_A_FILE: Readonly<Record<ProofSource | "partner", string>> = {
  demo: "A recording", document: "A file", diagram: "A diagram", repo: "Your code", log: "Your logs", partner: "Your answer",
};

/** The titles for these item ids, and never an id: an older package can name items a newer checklist has not. */
export function titlesOf(ids: readonly string[], items: readonly { item_id: string; title: string }[]): string[] {
  const gone = ids.filter((id) => !items.some((i) => i.item_id === id)).length;
  return [
    ...items.filter((i) => ids.includes(i.item_id)).map((i) => i.title),
    ...(gone === 0 ? [] : [gone === 1 ? "an item that is no longer on the checklist" : `${gone} items that are no longer on the checklist`]),
  ];
}

/** "a clip, a document or your logs". */
export const either = (words: readonly string[]) =>
  words.length < 2 ? (words[0] ?? "") : `${words.slice(0, -1).join(", ")} or ${words[words.length - 1]}`;

// Joiners (U+200C, U+200D) are part of the spelling in these scripts, and tie emoji together
const JOINER = /^[\u200c\u200d]$/;
const JOINED_SCRIPTS = ["Arabic", "Mongolian", "Devanagari", "Bengali", "Gurmukhi", "Gujarati", "Oriya", "Tamil", "Telugu", "Kannada", "Malayalam", "Sinhala", "Khmer", "Myanmar", "Syriac"];
const JOINED_LETTER = new RegExp(`^(?=\\p{L})[${JOINED_SCRIPTS.map((s) => `\\p{Script=${s}}`).join("")}]$`, "u");
const EMOJI = /^\p{Extended_Pictographic}$/u;
/** A skin tone, or the sign that asks for the picture: part of the emoji before it. */
const EMOJI_PART = /^[\p{Emoji_Modifier}\ufe0f]$/u;
/** Picks another form of the character before it, and cannot be seen itself. */
const VARIATION = /^[\ufe00-\ufe0f\u{e0100}-\u{e01ef}]$/u;
/** The flags of England, Scotland and Wales: the only names spelled with tag characters. */
const TAG_FLAG = new RegExp(["gbeng", "gbsct", "gbwls"].map((id) => `\u{1f3f4}${[...id].map((c) => String.fromCodePoint(0xe0000 + c.charCodeAt(0))).join("")}\u{e007f}`).join("|"), "u");

const codeOf = (c: string) => `U+${c.codePointAt(0)!.toString(16).toUpperCase()}`;

function belongs(chars: readonly string[], i: number): boolean {
  const before = (skip: RegExp) => {
    let at = i - 1;
    while (at >= 0 && skip.test(chars[at])) at -= 1;
    return chars[at] ?? "";
  };
  if (JOINER.test(chars[i])) return JOINED_LETTER.test(before(/^\p{M}$/u)) || (EMOJI.test(before(EMOJI_PART)) && EMOJI.test(chars[i + 1] ?? ""));
  // After an emoji, in a keycap, or for a Han character that a name is written with a rarer form of
  return EMOJI.test(chars[i - 1] ?? "") || chars[i + 1] === "\u20e3" || (chars[i] >= "\u{e0100}" && /^\p{Script=Han}$/u.test(chars[i - 1] ?? ""));
}

/**
 * A partner's, product's or file's name as it is read: a character that would hide in the text or
 * turn it around shows as its code point ("U+202E"), as it does in the rest of the app. One that
 * the name is written with stays. Only for the screen: what is saved and sent is not touched.
 */
export function nameText(name: string): string {
  const flags = name.match(new RegExp(TAG_FLAG, "gu")) ?? [];
  const plain = (text: string) => {
    const chars = [...text];
    return chars.map((c, i) => {
      if (!JOINER.test(c) && !VARIATION.test(c)) return revealHidden(c).map((part) => part.text).join("");
      return belongs(chars, i) ? c : codeOf(c);
    }).join("");
  };
  return name.split(TAG_FLAG).map((text, i) => plain(text) + (flags[i] ?? "")).join("");
}
