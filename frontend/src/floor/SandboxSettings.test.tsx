import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { REUSED_BOX, STOPPED_BOX } from "../api/fake/scenarios.fake";
import { FloorShell } from "./FloorShell";
import { PREFER_COPY, PREFER_LABEL } from "./SandboxSettings";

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

  it("stops or deletes a Sandbox only while no run uses it; Delete waits for a hold, and a refusal says why", async () => {
    const api = createFakeApi("reuseSandbox");
    const section = await openSandboxes(api);
    const busy = api.fake.world.runs.find((r) => r.box === REUSED_BOX && r.state === "running")!.run_id;

    // In use: nothing to stop or delete, and it says by which run
    const inUse = rowOf(section, REUSED_BOX);
    expect((within(inUse).getByRole("radio") as HTMLInputElement).checked).toBe(true);
    expect(inUse.textContent).toContain(`In use by run ${busy}`);
    expect(within(inUse).queryByRole("button")).toBeNull();
    // A screen reader hears why a row's radio is what it is: the row's state describes it
    const radio = within(inUse).getByRole("radio");
    expect(document.getElementById(radio.getAttribute("aria-describedby")!.split(" ")[0])?.textContent).toBe(`In use by run ${busy}`);

    // Stopped: kept, and the next run starts it again; it can be deleted, after a hold
    const stopped = rowOf(section, STOPPED_BOX);
    expect(stopped.textContent).toContain("Stopped · the next run starts it again");
    expect(within(stopped).queryByRole("button", { name: `Stop ${STOPPED_BOX}` })).toBeNull();
    const opener = within(stopped).getByRole("button", { name: `Delete Sandbox ${STOPPED_BOX}` });
    fireEvent.click(opener);
    expect(opener.getAttribute("aria-expanded")).toBe("true");
    expect(stopped.textContent).toContain(`Delete ${STOPPED_BOX}? Its files go with it`);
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
});
