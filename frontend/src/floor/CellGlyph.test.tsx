import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fakeRunView } from "../api/fake/runView.fake";
import { runToCellModel } from "../cell/runToCellModel";
import { CellGlyph } from "./CellGlyph";

// Floorplan S1 (#209), spec §4.3: every bay carries a static Cell, the detector seen end-on and
// drawn for one run. The run's line grows from the core (its Sandbox) out through the five
// guardrail rings as it advances; amber marks the guardrails that fired; the line is dashed
// while it waits for the owner; a block lands on the outer band when it ships or stops.

const parts = (container: HTMLElement) =>
  [...container.querySelectorAll("[data-part]")].map((p) => p.getAttribute("data-part"));

describe("CellGlyph", () => {
  it("draws the run's line to its station, its guardrail marks, a wait and a landing, in words too", () => {
    const queued = render(<CellGlyph run={fakeRunView({ state: "queued", stage: "queued" })} />);
    // Nothing has started: no line, and the Sandbox core is still only a dashed outline
    expect(parts(queued.container)).toEqual(["core"]);
    expect(queued.container.querySelector("[data-part=core]")?.hasAttribute("data-started")).toBe(false);
    queued.unmount();

    const guarded = fakeRunView({
      agent: "codex",
      state: "awaiting_input",
      needs_you: { reason: "approval", approval_ids: ["command:1"] },
      guardrails: { hook_denials_total: 1, judge_blocked_total: 2, judge_flagged_total: 1, hook_denials: [], judge_flags: [] },
    });
    const { container } = render(<CellGlyph run={guarded} size={200} described />);
    expect(parts(container)).toEqual(["line", "core", "hook", "judge-blocked", "judge-flagged", "head"]);
    const line = container.querySelector("[data-part=line]")!;
    expect([line.getAttribute("data-agent"), line.hasAttribute("data-waiting")]).toEqual(["codex", true]);
    // The words are runToCellModel's (its own test); the described Cell is named with them
    expect(screen.getByRole("img", { name: runToCellModel(guarded).description })).toBeTruthy();

    const landed = render(<CellGlyph run={fakeRunView({ state: "done", stage: "shipped", pr: { url: "https://github.com/a/b/pull/1", number: 1, state: null } })} />);
    expect(parts(landed.container)).toContain("landed");
    // A bay's glyph is decoration: the row says the same in words
    expect(landed.container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    const stopped = render(<CellGlyph run={fakeRunView({ state: "failed", stage: "working" })} />);
    expect(parts(stopped.container)).toContain("stopped");
  });
});
