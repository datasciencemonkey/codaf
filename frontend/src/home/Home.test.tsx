import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { AGENT_LABEL, ILLUSTRATIVE_EVENT, summarizeEvent } from "./eventDisplay/model";
import { Home } from "./Home";

// Design spec §6 (Home), §11 (truthfulness), §15 (keyboard, readout). Copy is checked where it
// carries a fact; the layout and the rest of the copy are compared against the shots in Chrome
// (tests/test_e2e_home_shell_147.py).

afterEach(() => {
  window.history.replaceState(null, "", window.location.pathname);
  window.sessionStorage.clear();
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
});

const readout = () => screen.getByRole("table", { name: /Illustrative run/ });
const rows = () => within(readout()).getAllByRole("row");
const stage = (container: HTMLElement) => container.querySelector(".pf-stage-detector")!;

/** The ids of the stage detector's mark groups that are drawn at full strength. */
function lit(container: HTMLElement): string[] {
  return [...stage(container).querySelectorAll("[data-mark]")]
    .filter((g) => !g.hasAttribute("data-dim"))
    .map((g) => g.getAttribute("data-mark")!);
}

describe("Home readout (§6.2)", () => {
  it("lists the illustrative event as summarizeEvent counts it", () => {
    render(<Home />);
    const s = summarizeEvent(ILLUSTRATIVE_EVENT);
    expect(rows().map((r) => r.textContent)).toEqual([
      `${AGENT_LABEL.claude}${s.runs.claude} runs`,
      `${AGENT_LABEL.codex}${s.runs.codex} runs`,
      `${s.stops[0].key} DROP SCHEMADenied at layer ${s.stops[0].layer}`,
      `${s.stops[1].key} README, injection 0.99Blocked at layer ${s.stops[1].layer}`,
      `Results landed${s.landed}`,
    ]);
    // §3: the illustration is labelled as such
    expect(readout().querySelector("caption")!.textContent).toBe("Illustrative run Synthetic data");
  });

  it("isolates a row's marks while the row is hovered or focused, and restores at once", () => {
    const { container } = render(<Home />);
    const all = ["run-1", "run-2", "run-3", "run-4", "run-5", "stop-a", "stop-b"];
    const expected = [
      ["run-1", "run-2", "run-4"],
      ["run-3", "run-5"],
      ["stop-a"],
      ["stop-b"],
      // Results landed: the result blocks stay, their run lines and the stops drop back
      [],
    ];
    rows().forEach((row, i) => {
      fireEvent.pointerEnter(row);
      expect(lit(container), row.textContent!).toEqual(expected[i]);
      fireEvent.pointerLeave(row);
      expect(lit(container)).toEqual(all);
      fireEvent.focus(row);
      expect(lit(container), row.textContent!).toEqual(expected[i]);
      expect(row.classList.contains("is-on")).toBe(true);
      fireEvent.blur(row);
      expect(lit(container)).toEqual(all);
    });
    const landed = stage(container).querySelectorAll("[data-dim='line'] .pf-det-hit");
    expect(landed).toHaveLength(0);
    fireEvent.focus(rows()[4]);
    expect(stage(container).querySelectorAll("[data-dim='line'] > .pf-det-hit")).toHaveLength(5);
  });

  it("highlights the readout row of the run under the pointer in the detector", () => {
    const { container } = render(<Home />);
    const codexRun = stage(container).querySelector("[data-mark='run-3'] path")!;
    fireEvent.pointerOver(codexRun);
    expect(
      rows()
        .filter((r) => r.classList.contains("is-on"))
        .map((r) => r.textContent),
    ).toEqual(["Codex2 runs"]);
    expect(lit(container)).toEqual(["run-3", "run-5"]);
    // Off the marks (a ring) restores everything
    fireEvent.pointerOver(stage(container).querySelector(".pf-det-ring")!);
    expect(rows().some((r) => r.classList.contains("is-on"))).toBe(false);
    expect(lit(container)).toHaveLength(7);
  });
});

describe("Home request (§6.2)", () => {
  it("moves the quadrant highlight and the example request with the pressed track", () => {
    const { container } = render(<Home />);
    const field = screen.getAllByRole("textbox", { name: "What do you want validated?" })[0];
    expect(field.getAttribute("placeholder")).toBe("Validate my connector repo for Connected ISV");
    fireEvent.click(screen.getByRole("button", { name: "MCPM" }));
    expect(screen.getByRole("button", { name: "MCPM" }).getAttribute("aria-pressed")).toBe("true");
    expect(field.getAttribute("placeholder")).toBe("Validate my MCP server for MCPM");
    const label = stage(container).querySelector(".pf-det-label-on")!;
    expect(label.textContent).toBe("MCPM");
    // The illustrative runs stay where they are drawn
    expect(lit(container)).toHaveLength(7);
  });

  it("carries the typed text and the pressed track to #launch from the stage and the close", () => {
    render(<Home />);
    const [stageField, closeField] = screen.getAllByRole("textbox", {
      name: "What do you want validated?",
    });
    const [stageVertex, closeVertex] = screen.getAllByRole("button", { name: "Launch the agent" });
    fireEvent.click(screen.getByRole("button", { name: "Built-On" }));
    fireEvent.change(stageField, { target: { value: "Validate acme/lakehouse-connector" } });
    fireEvent.click(stageVertex);
    expect(window.location.hash).toBe("#launch");
    expect(JSON.parse(window.sessionStorage.getItem("pf-launch-draft")!)).toEqual({
      text: "Validate acme/lakehouse-connector",
      track: "built_on",
    });

    // Empty text is allowed; Enter in the close's field submits the same way
    window.history.replaceState(null, "", window.location.pathname);
    fireEvent.change(closeField, { target: { value: "" } });
    fireEvent.submit(closeField.closest("form")!);
    expect(window.location.hash).toBe("#launch");
    expect(JSON.parse(window.sessionStorage.getItem("pf-launch-draft")!)).toEqual({
      text: "",
      track: "built_on",
    });
    expect(closeVertex.getAttribute("type")).toBe("submit");
  });
});

describe("Home sections (§6.3, §11)", () => {
  it("opens Launch with a track pressed from that track's column heading", () => {
    render(<Home />);
    const section = document.getElementById("tracks")!;
    fireEvent.click(within(section).getByRole("link", { name: "Delta Sharing" }));
    expect(window.location.hash).toBe("#launch");
    expect(JSON.parse(window.sessionStorage.getItem("pf-launch-draft")!).track).toBe(
      "delta_sharing",
    );
  });

  it("labels the three parts the running build does not ship yet (O-4)", () => {
    render(<Home />);
    const labelled = screen
      .getAllByText("Not in this build yet")
      .map((el) => el.closest("[data-part]")!.getAttribute("data-part"));
    expect(labelled.sort()).toEqual(["evidence-pack", "trace", "tracks"]);
  });

  it("states the judge bands from the owner decision, not the old 0.8 threshold", () => {
    render(<Home />);
    const layers = document.getElementById("layers")!;
    expect(layers.textContent).toContain(
      "At 0.9 or above the content is blocked and flagged to you. From 0.8 to 0.9 it is " +
        "flagged but not blocked.",
    );
  });
});

describe("Home keyboard (§15)", () => {
  it("tabs through the bar, the field, the vertex, the chips, the readout rows, then the sections", () => {
    const { container } = render(<Home />);
    const tabbable = [
      ...container.querySelectorAll<HTMLElement>("a[href], button, input, [tabindex='0']"),
    ].map((el) => el.getAttribute("aria-label") || el.textContent!.trim() || el.tagName);
    expect(tabbable.slice(0, 18)).toEqual([
      "PartyFact",
      "How a run goes",
      "Guardrails",
      "What comes back",
      "Tracks",
      "Before you start",
      "Open workstation",
      "Switch to dark theme",
      "What do you want validated?",
      "Launch the agent",
      "Connected ISV",
      "MCPM",
      "Built-On",
      "Delta Sharing",
      "Claude Code3 runs",
      "Codex2 runs",
      "A DROP SCHEMADenied at layer 2",
      "B README, injection 0.99Blocked at layer 3",
    ]);
    expect(tabbable[18]).toBe("Results landed5");
    // Nothing on the page takes a positive tabindex, so DOM order is the Tab order
    expect(
      container.querySelector("[tabindex]:not([tabindex='0']):not([tabindex='-1'])"),
    ).toBeNull();
  });
});
