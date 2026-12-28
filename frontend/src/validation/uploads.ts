import type { FileKind } from "../api/validations";
import { megabytes, nameText } from "./words";

/** What each upload takes: the server's own limits, said before a byte is sent (#379). */
export type UploadKind = Exclude<FileKind, "repo_bundle">;

export const UPLOADS: Readonly<Record<UploadKind, { max: number; endings: readonly string[]; types: string; choose: string; tooBig: string }>> = {
  demo: {
    max: 24_000_000,
    endings: ["mp4", "mov", "webm"],
    types: "mp4, mov or webm",
    choose: "Choose a recording",
    tooBig: "Export it at 720p, or cut it into two clips: you can add as many as you need.",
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
