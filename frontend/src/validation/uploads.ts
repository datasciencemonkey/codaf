import type { FileKind, ValidationView } from "../api/validations";
import { clock, lengthInWords, megabytes, nameText } from "./words";

/** What each upload takes: the server's own limits, said before a byte is sent (#379). */
export type UploadKind = Exclude<FileKind, "repo_bundle">;

export const UPLOADS: Readonly<Record<UploadKind, { max: number; endings: readonly string[]; types: string; choose: string; tooBig: string }>> = {
  demo: {
    max: 24_000_000,
    endings: ["mp4", "mov", "webm"],
    types: "mp4, mov or webm",
    choose: "Choose a recording",
    tooBig: "Export it at 720p, or cut it into two clips, one for each topic.",
  },
  diagram: {
    max: 20_000_000,
    endings: ["png", "jpg", "jpeg", "pdf"],
    types: "png, jpeg or pdf",
    choose: "Choose a diagram",
    tooBig: "Export it again at a smaller size.",
  },
  other: {
    max: 24_000_000,
    endings: ["pdf", "md", "txt", "png", "jpg", "jpeg", "mp4", "mov", "webm"],
    types: "pdf, md, txt, an image or a clip",
    choose: "Choose a document",
    tooBig: "Split it, or save it at a smaller size.",
  },
};

/** 24 MB at 1 Mbit/s is a little over three minutes. */
export const EXPORT = `${megabytes(UPLOADS.demo.max)} is about 3 minutes at 1 Mbit/s, so export at 720p. Keep passwords, tokens and customer data off the screen.`;

const isClip = (name: string) => UPLOADS.demo.endings.some((e) => name.toLowerCase().endsWith(`.${e}`));

/**
 * How long all clips together may be and what is left of it, as the server says it (#447). `full`:
 * the server takes no other clip now. That is no fault: more may have been accepted before.
 */
export function clipTime({ demo_limit_s: limit, demo_left_s: left, files }: ValidationView): { full: boolean; text: string } | null {
  if (limit === null || left === null) return null;
  const all = lengthInWords(limit);
  if (left < 1) return { full: true, text: `Your clips fill the ${all} they may have together. To add another one, remove one first.` };
  const checking = files.some((f) => f.state === "received" && isClip(f.name));
  const rest = left < limit ? ` You have ${clock(left)} left${checking ? ", without the clip that is still being checked" : ""}.` : "";
  return { full: false, text: `All your clips together may be ${all} long.${rest}` };
}

/** Why this file would be refused, or null. */
export function uploadProblem(kind: UploadKind, file: { name: string; size: number }): string | null {
  const { max, endings, types, tooBig } = UPLOADS[kind];
  const name = nameText(file.name);
  if (!endings.includes(/\.([^.]+)$/.exec(file.name)?.[1].toLowerCase() ?? "")) {
    return `“${name}” is not a type we can open here. Choose ${types}.`;
  }
  if (file.size === 0) return `“${name}” is empty. Choose another file.`;
  if (file.size > max) return `“${name}” is ${megabytes(file.size)}. The limit is ${megabytes(max)}. ${tooBig}`;
  return null;
}
