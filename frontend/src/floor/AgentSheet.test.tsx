import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";

// Floorplan S5 (#223): the Agent sheet on the fake backend, through the real client and
// useAgentView. Each flow ends on what the server now holds.

const MD = "---\nname: lint-rules\ndescription: Our lint rules\n---\n\nRun ruff before every PR.\n";

async function openSheet(api: FakeApi) {
  window.history.replaceState(null, "", "#floor/agent");
  render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
  const sheet = await screen.findByRole("dialog", { name: "Agent" });
  await within(sheet).findByRole("group", { name: /Added by you/ });
  return sheet;
}

const saidIn = (sheet: HTMLElement) => sheet.querySelector(".fp-sheet-said") as HTMLElement;

describe("AgentSheet", () => {
  afterEach(() => window.history.replaceState(null, "", window.location.pathname));

  it("adds a skill: check it, review it, approve it; it is in use and focus lands on what happened", async () => {
    const api = createFakeApi("runsInFlight");
    const sheet = await openSheet(api);

    fireEvent.click(within(sheet).getByRole("button", { name: "Add a skill" }));
    const file = new File([MD], "SKILL.md", { type: "text/markdown" });
    fireEvent.change(within(sheet).getByLabelText("A .zip that contains SKILL.md, or a SKILL.md file"), { target: { files: [file] } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Check skill" }));

    const review = await within(sheet).findByRole("article", { name: "lint-rules" });
    await waitFor(() => expect(document.activeElement).toBe(within(review).getByRole("heading", { name: "lint-rules" })));
    expect(saidIn(sheet).textContent).toBe("It passed the check. Review every file, then approve.");
    const approve = within(review).getByRole("button", { name: "Approve" }) as HTMLButtonElement;
    await waitFor(() => expect(approve.disabled).toBe(false));
    approve.focus();
    fireEvent.click(approve);

    const added = within(sheet).getByRole("group", { name: /Added by you/ });
    await waitFor(() => expect(within(added).getByText("lint-rules").closest("li")?.textContent).toContain("In use"));
    expect(within(sheet).queryByRole("article")).toBeNull();
    expect(saidIn(sheet).textContent).toBe("Added lint-rules. It applies from the next run.");
    await waitFor(() => expect(document.activeElement).toBe(saidIn(sheet)));
    expect(api.fake.world.agent.additions.find((a) => a.skill_name === "lint-rules")?.status).toBe("published");
  });

  it("chooses where skills are stored from the built-in box, then turns the built-in skills on", async () => {
    const api = createFakeApi("runsInFlight");
    Object.assign(api.fake.world.agent, { location: null, builtinOnAt: null });
    const sheet = await openSheet(api);
    const turnOn = within(sheet).getByRole("button", { name: "Turn on built-in skills" }) as HTMLButtonElement;
    expect(turnOn.disabled).toBe(true);

    fireEvent.click(within(sheet).getByRole("button", { name: "Choose where" }));
    const catalog = within(sheet).getByRole("textbox", { name: "Catalog" }) as HTMLInputElement;
    await waitFor(() => expect(document.activeElement).toBe(catalog));
    // Prefilled with the workspace's default catalog (`default_catalog`, #233): one press saves it
    expect(catalog.value).toBe("main");
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saidIn(sheet).textContent).toBe("Saved."));
    expect(sheet.querySelector(".fp-where-value")?.textContent).toBe("main.partyfact_you");

    await waitFor(() => expect(turnOn.disabled).toBe(false));
    fireEvent.click(turnOn);
    expect(await within(sheet).findByText("Turning on built-in skills…")).toBeTruthy();
    expect(api.fake.requests).toContain("POST /api/skills/publish-vendored");
  });

  it("shows the newest reviews and says how many more wait (pending_total)", async () => {
    const api = createFakeApi("needsApproval");
    const additions = api.fake.world.agent.additions;
    const review = additions.find((a) => a.status === "pending")!;
    for (let i = 0; i < 11; i += 1) additions.push({ ...review, addition_id: `sa_more_${i}` });
    const sheet = await openSheet(api);
    const reviews = within(sheet).getByRole("group", { name: /Waiting for your review/ });
    expect(within(reviews).getAllByRole("article")).toHaveLength(10);
    expect(reviews.querySelector(".fp-skill-group-head .fp-count")?.textContent).toBe("12");
    expect(within(reviews).getByText("2 more are waiting. Decide these to see them.")).toBeTruthy();
  });

  it("resets conversation memory only once confirmed, and says it clears only the agent's summary", async () => {
    const api = createFakeApi("runsInFlight");
    const sheet = await openSheet(api);
    const memory = within(sheet).getByRole("region", { name: "Memory" });
    const resets = () => api.fake.requests.filter((r) => r === "POST /api/conversation/memory/reset").length;

    fireEvent.click(within(memory).getByRole("button", { name: "Reset conversation memory…" }));
    const confirm = within(memory).getByRole("group", { name: "Reset the agent's memory of your conversation?" });
    expect(confirm.textContent).toContain("This clears only the agent's summary of older messages. Your runs and their history stay");
    await waitFor(() => expect(document.activeElement).toBe(within(confirm).getByRole("button", { name: "Cancel" })));
    // Escape steps back from the question and keeps the sheet open
    fireEvent.keyDown(within(confirm).getByRole("button", { name: "Cancel" }), { key: "Escape" });
    expect(within(memory).queryByRole("group")).toBeNull();
    expect(screen.getByRole("dialog", { name: "Agent" })).toBeTruthy();
    expect(resets()).toBe(0);

    fireEvent.click(within(memory).getByRole("button", { name: "Reset conversation memory…" }));
    fireEvent.click(within(memory).getByRole("button", { name: "Reset memory" }));
    await waitFor(() => expect(resets()).toBe(1));
    const said = memory.querySelector(".fp-sheet-said") as HTMLElement;
    await waitFor(() => expect(said.textContent).toBe("Memory reset. Your runs and the conversation are unchanged."));
    await waitFor(() => expect(document.activeElement).toBe(said));
  });
});
