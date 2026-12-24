import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createFakeApi } from "../api/fake";
import type { ScenarioName } from "../api/fake";
import type { AgentView } from "../api/types";
import { BUILTIN_NOTE, BUILTIN_OFF_NOTE } from "./agentSheetText";
import { SkillList } from "./SkillList";

// Floorplan S5 (#223): every skill the agent has, by source, with its status; and the built-in
// pack's one switch (#280, #269): on by default, every built-in row following it.

const NOW = Date.parse("2026-12-21T14:00:00Z");

const agentOf = (scenario: ScenarioName) => createFakeApi(scenario, { now: NOW }).views.getAgent();

function renderList(view: AgentView, props: Partial<Parameters<typeof SkillList>[0]> = {}) {
  const handlers = { onSetPack: vi.fn(), onRemove: vi.fn(), onReload: vi.fn(async () => {}) };
  render(<SkillList view={view} packBusy={false} packError={null} removing={null} {...handlers} {...props} />);
  return handlers;
}

const group = (name: RegExp) => screen.getByRole("group", { name });
const rowOf = (name: string) => screen.getByText(name).closest("li") as HTMLElement;

describe("SkillList", () => {
  it("lists every skill by source with its status, and says the agent in chat and every run use the built-ins", async () => {
    const view = await agentOf("runsInFlight");
    const { onRemove } = renderList(view);

    const builtin = group(/Built in/);
    expect(builtin.textContent).toContain(BUILTIN_NOTE);
    // Every run gets the Dev-Kit (#334): a track's bundle, or the whole kit with no track (#339)
    expect(BUILTIN_NOTE).toBe(
      "The agent in chat and every run use these. Every run gets the Databricks skills and the Partner AI Dev-Kit: a run with a track gets its track's Dev-Kit skills, and a run without one gets all of them."
    );
    expect(within(builtin).getByRole("list", { name: "Databricks" }).children).toHaveLength(3);
    fireEvent.click(within(builtin).getByRole("button", { name: "Show all 39" }));
    expect(within(builtin).getByRole("list", { name: "Databricks" }).children).toHaveLength(39);
    expect(within(builtin).getByRole("list", { name: "Partner AI Dev-Kit" }).children).toHaveLength(3);
    expect(rowOf("databricks-apps").textContent).toContain("In use");

    expect(rowOf("uc-lineage").textContent).toContain("In use");
    expect(rowOf("draft-notes").textContent).toContain("Off");
    expect(within(group(/Added by you/)).getByText("acme-style")).toBeTruthy();

    // Removing asks once: the first press arms it, the second removes
    const remove = screen.getByRole("button", { name: "Remove acme-style" });
    fireEvent.click(remove);
    expect(onRemove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    expect(onRemove).toHaveBeenCalledWith(view.skills.find((s) => s.name === "acme-style"));
  });

  it("turns the whole built-in pack off with one switch at the top of Built in (#280)", async () => {
    const { onSetPack } = renderList(await agentOf("runsInFlight"));
    const pack = within(group(/Built in/)).getByRole("switch", { name: "Built-in skills" }) as HTMLButtonElement;
    expect(pack.getAttribute("aria-checked")).toBe("true");
    expect(document.getElementById(pack.getAttribute("aria-describedby")!)?.textContent).toBe(BUILTIN_NOTE);
    fireEvent.click(pack);
    expect(onSetPack).toHaveBeenCalledWith(false);
  });

  it("off: every built-in row reads Off, says so, and turns back on from the pack's state, never can_turn_on", async () => {
    const view = await agentOf("runsInFlight");
    view.builtin = { ...view.builtin, state: "off", can_turn_on: false, can_turn_off: false };
    for (const s of view.skills) if (s.source.startsWith("builtin")) s.status = "off";
    const { onSetPack } = renderList(view);
    const builtin = group(/Built in/);
    const pack = within(builtin).getByRole("switch", { name: "Built-in skills" }) as HTMLButtonElement;
    expect([pack.getAttribute("aria-checked"), pack.disabled]).toEqual(["false", false]);
    expect(builtin.textContent).toContain(BUILTIN_OFF_NOTE);
    expect(BUILTIN_OFF_NOTE).toBe("Off: new runs and the agent in chat won't use built-in skills.");
    expect(rowOf("databricks-ai-functions").textContent).toContain("Off");
    fireEvent.click(pack);
    expect(onSetPack).toHaveBeenCalledWith(true);
  });

  it("holds the switch while the view says the pack can't be turned off", async () => {
    const view = await agentOf("runsInFlight");
    view.builtin = { ...view.builtin, can_turn_off: null };
    renderList(view, { packBusy: false });
    expect((screen.getByRole("switch", { name: "Built-in skills" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("signed out, says Unity Catalog can't be listed yet, with a dash for its count", async () => {
    renderList(await agentOf("firstRun"));
    const uc = group(/From Unity Catalog/);
    expect(uc.textContent).toContain("Sign in with a code to list your skills.");
    expect(uc.querySelector(".fp-count")?.textContent).toBe("–");
  });

  it("says Unity Catalog couldn't be read, never that there are none, and offers to read again", async () => {
    const { onReload } = renderList(await agentOf("errors"));
    const uc = group(/From Unity Catalog/);
    expect(uc.querySelector(".fp-count")?.textContent).toBe("–");
    expect(uc.textContent).toContain("Couldn't read the skills in main.partyfact_you. Try again.");
    expect(uc.textContent).not.toContain("No skills yet.");
    fireEvent.click(within(uc).getByRole("button", { name: "Read again" }));
    expect(onReload).toHaveBeenCalledTimes(1);
  });
});
