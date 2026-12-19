import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { EventDisplaySvg } from "./EventDisplaySvg";
import { EMPTY_EVENT, ILLUSTRATIVE_EVENT, type EventModel, type EventRun } from "./model";

// Design spec §3 (what every mark means) and §15 (the detector is an image named in words).

describe("EventDisplaySvg accessibility (§15)", () => {
  it.each([
    [
      "Home's illustrative event",
      ILLUSTRATIVE_EVENT,
      "Illustrative run, synthetic data. One request starts 5 coding-agent runs (3 Claude Code, " +
        "2 Codex) through five guardrail rings. 2 actions stopped: A at layer 2, locked hooks; " +
        "B at layer 3, injection judge. Results landed on the outer ring for 5 runs. " +
        "Connected ISV track highlighted.",
    ],
    [
      "Launch's empty detector",
      EMPTY_EVENT,
      "Event display. Five guardrail rings around the Sandbox. No runs yet.",
    ],
    [
      "a drafted run",
      {
        ...EMPTY_EVENT,
        track: "mcpm",
        runs: [{ id: "r", agent: "codex", heading: -120, rho: 400, state: "drafted" }],
      } satisfies EventModel,
      "Event display. One request starts 1 coding-agent run (1 Codex) through five guardrail " +
        "rings. 1 run is drafted, not yet approved. MCPM track highlighted.",
    ],
  ])("names %s in words", (_name, model, label) => {
    render(<EventDisplaySvg model={model} />);
    // One image; its parts are not separately announced
    expect(screen.getByRole("img").getAttribute("aria-label")).toBe(label);
  });
});

describe("EventDisplaySvg mark encodings (§3)", () => {
  // [state, drawn dashed and thinner, draws a result block, draws an amber block (#169)]
  it.each([
    ["landed", false, true, false],
    ["running", false, false, false],
    ["drafted", true, false, false],
    ["stopped", false, false, true],
  ] as const)("a %s run", (state, dashed, block, halt) => {
    const run: EventRun = { id: "r1", agent: "claude", heading: -40, rho: 500, state };
    const { container } = render(
      <EventDisplaySvg
        model={{ ...EMPTY_EVENT, runs: [run, { ...run, id: "r2", agent: "codex" }] }}
      />,
    );
    const lines = [...container.querySelectorAll("[data-mark] path")];
    expect(lines.map((l) => l.classList.contains("pf-det-run-drafted"))).toEqual([dashed, dashed]);
    // Green is Claude Code, blue is Codex
    expect(lines[0].classList.contains("pf-det-run-claude")).toBe(true);
    expect(lines[1].classList.contains("pf-det-run-codex")).toBe(true);
    expect(container.querySelectorAll(".pf-det-hit")).toHaveLength(block ? 2 : 0);
    expect(container.querySelectorAll(".pf-det-halt")).toHaveLength(halt ? 2 : 0);
  });

  it("draws a judge flag as a keyed amber outline at ring 3, never as stopped-action bars", () => {
    const { container } = render(
      <EventDisplaySvg
        model={{
          ...EMPTY_EVENT,
          flags: [{ id: "f1", agent: "codex", heading: -40, rho: -160, key: "C" }],
        }}
      />,
    );
    const group = container.querySelector('g[data-mark="f1"]')!;
    expect(group.getAttribute("data-kind")).toBe("flag");
    expect(group.getAttribute("data-agent")).toBe("codex");
    expect(group.querySelector(".pf-det-key")?.textContent).toBe("C");
    expect(group.querySelectorAll(".pf-det-flag")).toHaveLength(2);
    expect(group.querySelectorAll(".pf-det-dep")).toHaveLength(0);
    // Its bars start just outside ring 3 (radius 226)
    expect(group.querySelector(".pf-det-flag")?.getAttribute("x")).toBe("228");
  });

  it("draws Home's event as one group per mark, amber only on stopped actions", () => {
    const { container } = render(<EventDisplaySvg model={ILLUSTRATIVE_EVENT} />);
    // [id, kind, agent, amber bars, key]: what hover isolation and the readout rows target
    const groups = [...container.querySelectorAll("g[data-mark]")].map((g) => [
      g.getAttribute("data-mark"),
      g.getAttribute("data-kind"),
      g.getAttribute("data-agent"),
      g.querySelectorAll(".pf-det-dep").length,
      g.querySelector(".pf-det-key")?.textContent ?? null,
    ]);
    expect(groups).toEqual([
      ["run-1", "run", "claude", 0, null],
      ["run-2", "run", "claude", 0, null],
      ["run-3", "run", "codex", 0, null],
      ["run-4", "run", "claude", 0, null],
      ["run-5", "run", "codex", 0, null],
      ["stop-a", "stop", "claude", 2, "A"],
      ["stop-b", "stop", "codex", 2, "B"],
    ]);
    // Ring 5, the real boundary, is the one heavier guardrail ring
    const strong = [...container.querySelectorAll("circle.pf-det-ring-strong")].map((c) =>
      c.getAttribute("r"),
    );
    expect(strong).toEqual(["334", "352"]);
  });

  it.each([
    ["connected_isv", "CONNECTED ISV"],
    ["delta_sharing", "DELTA SHARING"],
    [null, null],
  ] as const)("highlights the pressed track's quadrant (%s)", (track, name) => {
    const { container } = render(<EventDisplaySvg model={{ ...EMPTY_EVENT, track }} />);
    // Every quadrant is drawn, so a chip can cross-fade; only the pressed one is lit
    expect(container.querySelectorAll(".pf-det-quad")).toHaveLength(4);
    const lit = [...container.querySelectorAll(".pf-det-sector-on")];
    expect(lit.map((q) => q.getAttribute("data-track"))).toEqual(track ? [track] : []);
    const on = [...container.querySelectorAll(".pf-det-label-on")].map((l) => l.textContent);
    expect(on).toEqual(name ? [name] : []);
    // Launch's empty detector draws no runs at all
    expect(container.querySelectorAll("[data-mark]")).toHaveLength(0);
  });
});
