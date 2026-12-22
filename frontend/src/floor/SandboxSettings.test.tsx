import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { sandboxSettings } from "../api/fake/sandboxes.fake";
import { CHAT_BOX, REUSED_BOX, STOPPED_BOX, seedWorld } from "../api/fake/scenarios.fake";
import { FAKE_NOW } from "../api/fake/runView.fake";
import { FloorShell } from "./FloorShell";
import { boxLoad, boxWords, closesChats, PREFER_COPY, PREFER_LABEL, stopsChats } from "./SandboxSettings";

// #290: the Agent sheet's Sandboxes section on the fake backend, through the real client and
// useAgentView. Runs get a new Sandbox each by default, or share one reusable Sandbox PartyFact
// made; only those are listed, and Stop and Delete wait until no run uses one.

async function openSandboxes(api: FakeApi) {
  window.history.replaceState(null, "", "#floor/agent");
  render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
  const sheet = await screen.findByRole("dialog", { name: "Agent" });
  return within(sheet).findByRole("region", { name: "Sandboxes" });
}

const said = (section: HTMLElement) => section.querySelector(".fp-sheet-said")!.textContent;
/** What a screen reader hears after an element's name: its described-by elements, in order. */
const described = (el: HTMLElement) =>
  el.getAttribute("aria-describedby")!.split(" ").map((id) => document.getElementById(id)?.textContent).join(" ");
const rowOf = (section: HTMLElement, name: string) =>
  within(within(section).getByRole("list", { name: "Reusable Sandboxes" })).getByText(name).closest("li") as HTMLElement;

describe("SandboxSettings", () => {
  afterEach(() => window.history.replaceState(null, "", window.location.pathname));

  it("is one switch, off by default: on opens the picker, and only picking a Sandbox writes (#318)", async () => {
    const api = createFakeApi("runsInFlight");
    const section = await openSandboxes(api);
    const prefer = within(section).getByRole("switch", { name: PREFER_LABEL });
    expect(prefer.getAttribute("aria-checked")).toBe("false");
    expect(document.getElementById(prefer.getAttribute("aria-describedby")!)?.textContent).toBe(PREFER_COPY);
    expect(within(section).queryByRole("radiogroup", { name: "Where runs go" })).toBeNull();
    expect(within(section).queryByRole("list", { name: "Reusable Sandboxes" })).toBeNull();

    fireEvent.click(prefer);
    expect(prefer.getAttribute("aria-checked")).toBe("true");
    expect(within(section).getByText("No reusable Sandbox yet.")).toBeTruthy();
    expect(api.fake.requests.some((r) => r.startsWith("PUT /api/sandboxes"))).toBe(false);

    fireEvent.click(within(section).getByRole("button", { name: "Create a reusable Sandbox" }));
    await waitFor(() => expect(said(section)).toBe("Creating a reusable Sandbox. It takes about half a minute."));
    const [box] = api.fake.world.sandboxes!.boxes;
    expect(rowOf(section, box.name).textContent).toContain("Being created…");

    fireEvent.click(within(rowOf(section, box.name)).getByRole("radio"));
    await waitFor(() => expect(said(section)).toBe(`New runs join Sandbox ${box.name} when there's room.`));
    expect(api.fake.world.sandboxes).toMatchObject({ mode: "reuse", selected: box.name });

    fireEvent.click(prefer);
    await waitFor(() => expect(said(section)).toBe("Each new run gets a new Sandbox."));
    expect(api.fake.world.sandboxes).toMatchObject({ mode: "new_each_run", selected: null });
    expect(prefer.getAttribute("aria-checked")).toBe("false");
  });

  it("follows the saved setting once a Sandbox is picked: deleting that one turns the switch off (#318)", async () => {
    const api = createFakeApi("runsInFlight");
    const section = await openSandboxes(api);
    const prefer = within(section).getByRole("switch", { name: PREFER_LABEL });
    fireEvent.click(prefer);
    // On here, with nothing saved yet: the switch also says what it waits for
    expect(described(prefer)).toBe(`${PREFER_COPY} Pick one: new runs join it from then on.`);
    fireEvent.click(within(section).getByRole("button", { name: "Create a reusable Sandbox" }));
    await waitFor(() => expect(said(section)).toBe("Creating a reusable Sandbox. It takes about half a minute."));
    act(() => api.fake.advance(3_000));
    const [box] = api.fake.world.sandboxes!.boxes;
    fireEvent.click(within(rowOf(section, box.name)).getByRole("radio"));
    await waitFor(() => expect(said(section)).toBe(`New runs join Sandbox ${box.name} when there's room.`));
    expect(described(prefer)).toBe(PREFER_COPY);
    // Ready and empty: room for four (#315)
    expect(rowOf(section, box.name).textContent).toContain("Running0 of 4 in use");

    fireEvent.click(within(rowOf(section, box.name)).getByRole("button", { name: `Delete Sandbox ${box.name}` }));
    fireEvent.click(within(rowOf(section, box.name)).getByRole("button", { name: "Hold to delete" }), { detail: 1 });
    await act(async () => fireEvent.click(within(rowOf(section, box.name)).getByRole("button", { name: "Confirm delete" }), { detail: 1 }));
    await waitFor(() => expect(said(section)).toBe(`Deleted ${box.name} and its files.`));
    // The backend fell back to a new Sandbox for each run, and the switch says so
    expect(prefer.getAttribute("aria-checked")).toBe("false");
  });

  it("stops or deletes a Sandbox only while no run uses it; Delete waits for a hold, and a refusal says why", async () => {
    const api = createFakeApi("reuseSandbox");
    const section = await openSandboxes(api);
    const busy = api.fake.world.runs.find((r) => r.box === REUSED_BOX && r.state === "running")!.run_id;

    // In use: nothing to stop or delete, and it says how many runs are in it out of its room
    const inUse = rowOf(section, REUSED_BOX);
    expect((within(inUse).getByRole("radio") as HTMLInputElement).checked).toBe(true);
    expect(within(inUse).queryByRole("button")).toBeNull();
    // A screen reader hears why a row's radio is what it is: the row's state, its room, the line
    expect(described(within(inUse).getByRole("radio"))).toBe(`Running 2 of 4 in use ${PREFER_COPY}`);

    // Stopped: kept, and the next run starts it again; it can be deleted, after a hold
    const stopped = rowOf(section, STOPPED_BOX);
    expect(stopped.textContent).toContain("Stopped · the next run starts it again");
    expect(within(stopped).queryByRole("button", { name: `Stop ${STOPPED_BOX}` })).toBeNull();
    const opener = within(stopped).getByRole("button", { name: `Delete Sandbox ${STOPPED_BOX}` });
    fireEvent.click(opener);
    expect(opener.getAttribute("aria-expanded")).toBe("true");
    expect(stopped.textContent).toContain(`Delete ${STOPPED_BOX}? Its files go with it`);
    expect(stopped.textContent).not.toContain("Deleting it closes"); // no run is in it
    expect(api.fake.requests.some((r) => r.startsWith("DELETE"))).toBe(false);
    // Escape steps back from the confirm only (the sheet stays), and focus returns to Delete
    fireEvent.keyDown(within(stopped).getByRole("button", { name: "Hold to delete" }), { key: "Escape" });
    expect(within(stopped).queryByRole("group", { name: `Delete ${STOPPED_BOX}` })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Agent" })).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(opener));
    fireEvent.click(opener);

    // The server refuses (a run took it meanwhile): its words land on the row
    const refusal = `Run ${busy} is using it. Wait for the run to end, or cancel it`;
    api.fake.world.failures[`DELETE /api/sandboxes/${STOPPED_BOX}`] = { status: 409, body: { detail: refusal } };
    fireEvent.click(within(stopped).getByRole("button", { name: "Hold to delete" }), { detail: 1 });
    await act(async () => fireEvent.click(within(stopped).getByRole("button", { name: "Confirm delete" }), { detail: 1 }));
    await waitFor(() => expect(within(rowOf(section, STOPPED_BOX)).getByRole("alert").textContent).toBe(refusal));

    delete api.fake.world.failures[`DELETE /api/sandboxes/${STOPPED_BOX}`];
    fireEvent.click(within(rowOf(section, STOPPED_BOX)).getByRole("button", { name: `Delete Sandbox ${STOPPED_BOX}` }));
    fireEvent.click(within(rowOf(section, STOPPED_BOX)).getByRole("button", { name: "Hold to delete" }), { detail: 1 });
    await act(async () => fireEvent.click(within(rowOf(section, STOPPED_BOX)).getByRole("button", { name: "Confirm delete" }), { detail: 1 }));
    await waitFor(() => expect(said(section)).toBe(`Deleted ${STOPPED_BOX} and its files.`));
    expect(within(section).queryByText(STOPPED_BOX)).toBeNull();
  });

  it("warns before a Delete that it closes the chats of the runs still in the Sandbox (#318)", async () => {
    const api = createFakeApi("reuseSandbox");
    const section = await openSandboxes(api);
    const row = rowOf(section, CHAT_BOX);
    expect(row.textContent).toContain("1 of 4 in use");

    fireEvent.click(within(row).getByRole("button", { name: `Delete Sandbox ${CHAT_BOX}` }));
    const warning = "1 run is in it now. Deleting it closes that run's chat.";
    expect(within(row).getByText(warning)).toBeTruthy();
    expect(described(within(row).getByRole("button", { name: "Hold to delete" }))).toContain(warning);
  });

  it("asks before a Stop that closes open chats, with how many, and stops only after the hold (#318)", async () => {
    const api = createFakeApi("reuseSandbox");
    const section = await openSandboxes(api);
    const row = rowOf(section, CHAT_BOX);
    fireEvent.click(within(row).getByRole("button", { name: `Stop ${CHAT_BOX}` }));
    expect(api.fake.requests.some((r) => r.includes("/stop"))).toBe(false);
    const warning = "Stopping closes 1 open chat.";
    expect(described(within(row).getByRole("button", { name: "Hold to stop" }))).toContain(warning);

    fireEvent.click(within(row).getByRole("button", { name: "Hold to stop" }), { detail: 1 });
    await act(async () => fireEvent.click(within(row).getByRole("button", { name: "Confirm stop" }), { detail: 1 }));
    await waitFor(() => expect(said(section)).toBe(`Stopped ${CHAT_BOX}. Its files stay; the next run starts it again.`));
    const chatting = api.fake.world.runs.find((r) => r.box === CHAT_BOX)!;
    expect(api.fake.world.chats![chatting.run_id]).toMatchObject({ state: "closed", closed_reason: "The shared Sandbox was stopped." });
    // A Sandbox that may hold chats the backend doesn't count still asks
    expect(stopsChats(null)).toBe("Stopping closes any open chats in this Sandbox.");
  });

  it("says a Sandbox's state in words; its room replaces the one run using it once the backend reports it (#318)", () => {
    const box = { ...sandboxSettings(seedWorld("reuseSandbox", FAKE_NOW)).sandboxes[0], in_use_by_run_id: "run_32" };
    expect([boxWords({ ...box, active_runs: null, capacity: null }), boxLoad({ ...box, active_runs: null, capacity: null })]).toEqual(["In use by run run_32", null]);
    expect([boxWords(box), boxLoad(box)]).toEqual(["Running", "2 of 4 in use"]);
    expect(closesChats(2)).toBe("2 runs are in it now. Deleting it closes their chats.");
  });
});
