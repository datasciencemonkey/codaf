import { expect, it } from "vitest";
import { STAGES } from "./words";

// Only the description, the demo and the diagram are needed (#567), so nothing on the screens may read as if more were.

const sources = import.meta.glob<string>(["./**/*.{ts,tsx}", "../api/fake/validations.fake.ts", "!./**/*.test.{ts,tsx}"], { query: "?raw", import: "default", eager: true });

it("never says that a score, an item or a word of the partner stops a send", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(40);
  const text = Object.entries(sources).map(([file, source]) => `${file}: ${source.replace(/\s+/g, " ")}`);
  for (const never of ["earn no points", "stop you from sending", "cannot send before", "where you can send", "under Prove"]) {
    expect(text.filter((t) => t.toLowerCase().includes(never.toLowerCase())).map((t) => t.split(":")[0]), never).toEqual([]);
  }
});

it("never says that anything else has to be done, or is done later on the way", () => {
  // Without the comments, which say what the code has to do
  const text = Object.entries(sources).map(([file, source]) => [file, source.replace(/\/\*[\s\S]*?\*\/|(^|\s)\/\/.*$/gm, " ").replace(/\s+/g, " ")]);
  // "Do not need to" is what may be said
  for (const never of [/\byou (must|have to|need to|will need)\b/i, /(?<!not |n['’]t )\bneed to\b/i, /\b(do|share|add|show|upload) (that|this|it|them) after\b/i, /\bafter the upload\b/i, /\b(is|are|be) proven with\b/i, /\basks for more\b/i, /\bstill (needed|missing|required)\b/i]) {
    expect(text.flatMap(([file, t]) => (never.test(t) ? [`${file}: ${never.exec(t)![0]}`] : [])), String(never)).toEqual([]);
  }
});

it("has the four stages", () => {
  expect(STAGES.map((s) => s.name)).toEqual(["Describe", "Show", "Review", "Send"]);
});
