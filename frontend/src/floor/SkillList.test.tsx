import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createFakeApi } from "../api/fake";
import type { ScenarioName } from "../api/fake";
import type { AgentView } from "../api/types";
import { BUILTIN_NOTE } from "./agentSheetText";
import { SkillList } from "./SkillList";

// Floorplan S5 (#223): every skill the agent has, by source, with its status; and the one-click
// turn-on for the built-in skills, with the reason beside it when it can't be used.

const NOW = Date.parse("2026-12-21T14:00:00Z");

const agentOf = (scenario: ScenarioName) => createFakeApi(scenario, { now: NOW }).views.getAgent();

function renderList(view: AgentView, props: Partial<Parameters<typeof SkillList>[0]> = {}) {
  const handlers = { onTurnOn: vi.fn(), onRemove: vi.fn(), onChooseLocation: vi.fn(), onSignIn: vi.fn(), onReload: vi.fn(async () => {}) };
  render(<SkillList view={view} turnOnFailed={false} turnOnError={null} turningOn={false} removing={null} {...handlers} {...props} />);
  return handlers;
}

const group = (name: RegExp) => screen.getByRole("group", { name });
const rowOf = (name: string) => screen.getByText(name).closest("li") as HTMLElement;

describe("SkillList", () => {
  it("lists every skill by source with its status, and says runs get the built-in skills either way", async () => {
    const view = await agentOf("runsInFlight");
    const { onRemove } = renderList(view);

    const builtin = group(/Built in/);
    expect(builtin.textContent).toContain(BUILTIN_NOTE);
    expect(within(builtin).getByRole("list", { name: "Databricks" }).children).toHaveLength(3);
    fireEvent.click(within(builtin).getByRole("button", { name: "Show all 39" }));
    expect(within(builtin).getByRole("list", { name: "Databricks" }).children).toHaveLength(39);
    expect(within(builtin).getByRole("list", { name: "Partner AI Dev-Kit" }).children).toHaveLength(3);
    expect(rowOf("databricks-apps").textContent).toContain("In use");

    expect(rowOf("uc-lineage").textContent).toContain("In use");
    expect(rowOf("draft-notes").textContent).toContain("Off");
    expect(within(group(/Added by you/)).getByText("acme-style")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Turn on built-in skills" })).toBeNull();

    // Removing asks once: the first press arms it, the second removes
    const remove = screen.getByRole("button", { name: "Remove acme-style" });
    fireEvent.click(remove);
    expect(onRemove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    expect(onRemove).toHaveBeenCalledWith(view.skills.find((s) => s.name === "acme-style"));
  });

  type Case = [scenario: ScenarioName, change: (v: AgentView) => void, props: Partial<Parameters<typeof SkillList>[0]>, check: (h: ReturnType<typeof renderList>) => void];
  const turnOn = () => screen.getByRole("button", { name: "Turn on built-in skills" }) as HTMLButtonElement;

  it.each<[string, ...Case]>([
    [
      "off: one click turns them on, and says where they go",
      "needsApproval",
      () => {},
      {},
      ({ onTurnOn }) => {
        expect(screen.getByText(/Turning them on adds 57 skills to/).textContent).toContain("main.partyfact_you");
        fireEvent.click(turnOn());
        expect(onTurnOn).toHaveBeenCalledTimes(1);
      },
    ],
    [
      "turning on: says so, and can't be pressed again",
      "needsApproval",
      (v) => Object.assign(v.builtin, { state: "turning_on", can_turn_on: false }),
      {},
      () => {
        expect(screen.getByText("Turning on built-in skills…")).toBeTruthy();
        expect(turnOn().disabled).toBe(true);
        expect(turnOn().getAttribute("aria-busy")).toBe("true");
      },
    ],
    [
      "blocked signed out: the reason under the button, with Sign in; Unity Catalog can't be read",
      "firstRun",
      () => {},
      {},
      ({ onSignIn }) => {
        expect(turnOn().disabled).toBe(true);
        expect(document.getElementById(turnOn().getAttribute("aria-describedby")!)?.textContent).toContain("Sign in with a code first.");
        fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
        expect(onSignIn).toHaveBeenCalled();
        const uc = group(/From Unity Catalog/);
        expect(uc.textContent).toContain("Sign in with a code to list your skills.");
        expect(uc.querySelector(".fp-count")?.textContent).toBe("–");
      },
    ],
    [
      "blocked with no catalog: the reason opens Where skills are stored",
      "needsApproval",
      (v) => Object.assign(v.builtin, { can_turn_on: false, blocked_reason: "Choose where skills are stored first." }),
      {},
      ({ onChooseLocation }) => {
        expect(turnOn().disabled).toBe(true);
        fireEvent.click(screen.getByRole("button", { name: "Choose where" }));
        expect(onChooseLocation).toHaveBeenCalled();
      },
    ],
    [
      "failed: the turn-on ended off, and it says so",
      "needsApproval",
      () => {},
      { turnOnFailed: true },
      () => expect(screen.getByRole("alert").textContent).toBe("Couldn't turn on built-in skills. Try again."),
    ],
    [
      "failed before this page: the reason the view keeps (#233), after a reload too",
      "errors",
      () => {},
      {},
      () => {
        const box = screen.getByText("Built-in skills are off.").closest(".fp-builtin") as HTMLElement;
        expect(box.querySelector(".fp-sheet-error")?.textContent).toBe(
          "Couldn't turn on built-in skills. Try again.Last attempt: UcSkillsError: create skill databricks-jobs in main.partyfact_you failed (HTTP 403, PERMISSION_DENIED)"
        );
        // Not news on a page that just opened: no alert
        expect(screen.queryByRole("alert")).toBeNull();
      },
    ],
  ])("built-in skills %s", async (_name, scenario, change, props, check) => {
    const view = await agentOf(scenario);
    change(view);
    check(renderList(view, props));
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
