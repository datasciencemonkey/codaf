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

  it("turns the built-in skills off and on again with one switch; every one follows and the sheet says so (#269)", async () => {
    const api = createFakeApi("runsInFlight");
    const sheet = await openSheet(api);
    const pack = within(sheet).getByRole("switch", { name: "Built-in skills" });
    // The rack has a slot per skill: the 57 built-ins, then one Unity Catalog skill that is off
    const off = () => sheet.querySelectorAll(".fp-rack-slot[data-status=off]").length;
    expect(off()).toBe(1);

    fireEvent.click(pack);
    await waitFor(() => expect(pack.getAttribute("aria-checked")).toBe("false"));
    expect(saidIn(sheet).textContent).toBe("Built-in skills are off. New runs and the agent in chat won't use them.");
    expect(off()).toBe(58);
    expect(api.fake.world.agent.builtinOn).toBe(false);

    fireEvent.click(pack);
    await waitFor(() => expect(pack.getAttribute("aria-checked")).toBe("true"));
    expect(off()).toBe(1);
    expect(api.fake.requests.filter((r) => r === "PUT /api/agent/builtin-skills")).toHaveLength(2);
  });

  it("shares the built-in skills to Unity Catalog from Advanced once a catalog is chosen, changing nothing they do", async () => {
    const api = createFakeApi("runsInFlight");
    Object.assign(api.fake.world.agent, { location: null });
    const sheet = await openSheet(api);
    const advanced = within(sheet).getByRole("region", { name: "Advanced" });
    const share = within(advanced).getByRole("button", { name: "Share to Unity Catalog" }) as HTMLButtonElement;
    expect(share.disabled).toBe(true);
    expect(document.getElementById(share.getAttribute("aria-describedby")!)?.textContent).toContain("Choose where skills are stored first.");

    fireEvent.click(within(advanced).getByRole("button", { name: "Choose where" }));
    const catalog = within(sheet).getByRole("textbox", { name: "Catalog" }) as HTMLInputElement;
    await waitFor(() => expect(document.activeElement).toBe(catalog));
    // Prefilled with the workspace's default catalog (`default_catalog`, #233): one press saves it
    expect(catalog.value).toBe("main");
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(share.disabled).toBe(false));

    fireEvent.click(share);
    const said = advanced.querySelector(".fp-sheet-said") as HTMLElement;
    await waitFor(() => expect(said.textContent).toBe("Sharing the built-in skills to Unity Catalog. It runs in the background."));
    expect(api.fake.requests).toContain("POST /api/skills/publish-vendored");
    expect(within(sheet).getByRole("switch", { name: "Built-in skills" }).getAttribute("aria-checked")).toBe("true");
  });

  it("reads out the install in Advanced: whether Sandboxes answer, and the injection judge's bands (#278)", async () => {
    const sheet = await openSheet(createFakeApi("runsInFlight"));
    const install = within(within(sheet).getByRole("region", { name: "Advanced" })).getByRole("list", { name: "This install" });
    expect(install.textContent).toContain("SandboxesReachable · checked 2m ago");
    expect(install.textContent).toContain("Injection judgeWarehouse found in each Sandbox · blocks at 0.9 and above, flags from 0.8");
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

  it("starts a new conversation only once confirmed; the last one is kept under Earlier conversations (#303)", async () => {
    const api = createFakeApi("runsInFlight");
    const sheet = await openSheet(api);
    const memory = within(sheet).getByRole("region", { name: "Memory" });
    const earlier = within(sheet).getByRole("region", { name: /Earlier conversations/ });
    await within(earlier).findByText("None yet. When you start a new conversation, this one is kept here.");
    const starts = () => api.fake.requests.filter((r) => r === "POST /api/conversation/new").length;
    expect(within(memory).queryByRole("button", { name: /Reset/ })).toBeNull();

    fireEvent.click(within(memory).getByRole("button", { name: "New conversation…" }));
    const confirm = within(memory).getByRole("group", { name: "Start a new conversation?" });
    expect(confirm.textContent).toContain("It stays under Earlier conversations in Agent settings, read-only.");
    await waitFor(() => expect(document.activeElement).toBe(within(confirm).getByRole("button", { name: "Cancel" })));
    // Escape steps back from the question and keeps the sheet open
    fireEvent.keyDown(within(confirm).getByRole("button", { name: "Cancel" }), { key: "Escape" });
    expect(within(memory).queryByRole("group")).toBeNull();
    expect(screen.getByRole("dialog", { name: "Agent" })).toBeTruthy();
    expect(starts()).toBe(0);
    // Focus is back on the button that asked, before anything else is pressed
    await waitFor(() => expect(document.activeElement).toBe(within(memory).getByRole("button", { name: "New conversation…" })));

    fireEvent.click(within(memory).getByRole("button", { name: "New conversation…" }));
    fireEvent.click(within(memory).getByRole("button", { name: "Start new conversation" }));
    await waitFor(() => expect(starts()).toBe(1));
    const said = memory.querySelector(".fp-sheet-said") as HTMLElement;
    await waitFor(() => expect(said.textContent).toBe("New conversation started. The last one is under Earlier conversations."));
    await waitFor(() => expect(document.activeElement).toBe(said));
    const row = await within(earlier).findByRole("button", { name: /validate acme\/connector: check the User-Agent/ });
    expect(row.textContent).toContain("2 messages");
    expect(api.fake.world.conversation.turns).toEqual([]);
  });

  it("opens an earlier conversation read-only; its receipt and run link still resolve, and Back returns to the list", async () => {
    const api = createFakeApi("prShipped");
    const sheet = await openSheet(api);
    const earlier = within(sheet).getByRole("region", { name: /Earlier conversations/ });
    const row = await within(earlier).findByRole("button", { name: /OAuth token refresh/ });
    expect(within(earlier).getAllByRole("listitem")).toHaveLength(2);
    expect(row.textContent).toContain("2 messages");

    fireEvent.click(row);
    const title = await within(earlier).findByRole("heading", { name: "validate acme/connector: OAuth token refresh" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    // Decided 36 h ago: past the approvals list, so the receipt comes from the lookup by id
    await within(earlier).findByText(/^Approved /);
    expect(within(earlier).getByText("It shipped its pull request with a PASS evidence pack.")).toBeTruthy();
    expect(within(earlier).getByRole("button", { name: /^Run \d+/ })).toBeTruthy();
    expect(within(earlier).queryByRole("textbox")).toBeNull();
    expect(within(earlier).queryByRole("button", { name: "Try again" })).toBeNull();

    fireEvent.click(within(earlier).getByRole("button", { name: /Earlier conversations/ }));
    await waitFor(() => expect(document.activeElement).toBe(within(earlier).getByRole("button", { name: /OAuth token refresh/ })));

    // Closed while one is open: the sheet opens on the list next time, and gives focus back
    fireEvent.click(within(earlier).getByRole("button", { name: /OAuth token refresh/ }));
    await within(earlier).findByRole("heading", { name: "validate acme/connector: OAuth token refresh" });
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Agent" })).toBeNull());
    const opener = screen.getAllByRole("button", { name: /^Agent/ }).find((b) => b.getAttribute("aria-haspopup") === "dialog")!;
    fireEvent.click(opener);
    const again = await screen.findByRole("dialog", { name: "Agent" });
    await within(again).findByRole("button", { name: /OAuth token refresh/ });
    expect(within(again).queryByRole("heading", { name: "validate acme/connector: OAuth token refresh" })).toBeNull();
  });
});
