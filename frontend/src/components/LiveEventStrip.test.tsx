import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LiveEventStrip } from "./LiveEventStrip";

// #169: the workstation's live event display. The mapping itself is runsToEventModel's test;
// this covers what the strip adds: the picture's name and the text list that says the same.

const FACTORIES = [{ factory_id: "f1", config: { harness: "codex" } }];

describe("LiveEventStrip (#169)", () => {
  it("names the live event in words and lists every drawn run with its guardrail keys", () => {
    const runs = [
      {
        run_id: "run_a",
        factory_id: "f1",
        issue_number: 12,
        state: "running",
        results: {
          outcome: "in_progress",
          hook_denials_total: 2,
          judge_flags: [{ tool: "Read", probability: 0.85, blocked: false }],
          judge_flags_total: 1,
          judge_blocked_total: 0,
        },
      },
      { run_id: "run_b", factory_id: "f1", issue_number: 13, state: "needs_human" },
    ];
    render(<LiveEventStrip runs={runs} factories={FACTORIES} />);

    const picture = screen.getByRole("img");
    expect(picture.getAttribute("aria-label")).toBe(
      "Live event. 2 runs (2 Codex): 1 running, 1 stopped with a problem (amber block). " +
        "Guardrails: A, run run_a: 2 hook denials at ring 2, locked hooks; B, run run_a: the " +
        "injection judge flagged 1 output at ring 3, not blocked.",
    );
    const rows = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(rows).toEqual([
      "run_aCodex · #12Running" +
        "A2 hook denials at ring 2, locked hooks" +
        "Bthe injection judge flagged 1 output at ring 3, not blocked",
      "run_bCodex · #13Needs you",
    ]);
  });

  it("shows an empty detector with a plain note when there are no runs", () => {
    render(<LiveEventStrip runs={[]} factories={[]} />);
    expect(screen.getByRole("img").getAttribute("aria-label")).toBe(
      "Live event. No runs yet. Five guardrail rings around the Sandbox.",
    );
    expect(screen.getByTestId("live-event-empty").textContent).toBe(
      "No runs yet. Each approved run draws one line here.",
    );
    expect(screen.queryByRole("list")).toBeNull();
  });
});
