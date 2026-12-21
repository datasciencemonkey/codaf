import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { RunView } from "../api/types";
import { GuardrailsSheet } from "./GuardrailsSheet";

// Floorplan S6 (#224, spec §2.2): Home's five layers and "What these layers do not catch" stay
// reachable from the Floor, PRODUCT.md's honesty requirement.

const guardrails = (over: Partial<RunView["guardrails"]>): RunView["guardrails"] => ({
  hook_denials_total: 0,
  judge_blocked_total: 0,
  judge_flagged_total: 0,
  hook_denials: [],
  judge_flags: [],
  ...over,
});

describe("GuardrailsSheet", () => {
  it("names the five layers, inside out, and what they do not catch", () => {
    render(<GuardrailsSheet run={null} />);
    const layers = within(screen.getByRole("list", { name: "Five layers between an agent and your workspace" }));
    expect(layers.getAllByRole("heading").map((h) => h.textContent)).toEqual([
      "No way back into PartyFact",
      "Locked hooks on destructive actions",
      "A judge on what the agent reads",
      "Every call traced",
      "Unity Catalog grants and Gateway policies",
    ]);
    const limits = within(screen.getByRole("region", { name: "What these layers do not catch" }));
    expect(limits.getByText("Hooks are defense-in-depth, not a security boundary.")).toBeTruthy();
    expect(limits.getByText("The worker's token is readable by any process the agent runs.")).toBeTruthy();
  });

  it("puts one run's counts beside the layers that caught them", () => {
    const run = {
      run_id: "run_05",
      seq: 5,
      repo: "acme/connector",
      guardrails: guardrails({ hook_denials_total: 1, judge_blocked_total: 2, judge_flagged_total: 1 }),
    } as RunView;
    render(<GuardrailsSheet run={run} />);
    expect(screen.getByText("Run 05 · acme/connector")).toBeTruthy();
    const items = screen.getAllByRole("listitem");
    expect(within(items[1]).getByText("This run: 1 command blocked.")).toBeTruthy();
    expect(
      within(items[2]).getByText("This run: 2 pieces of content blocked · 1 piece of content flagged, not blocked.")
    ).toBeTruthy();
    expect(within(items[0]).queryByText(/This run/)).toBeNull();
  });
});
