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

it("has the four stages", () => {
  expect(STAGES.map((s) => s.name)).toEqual(["Describe", "Show", "Review", "Send"]);
});
