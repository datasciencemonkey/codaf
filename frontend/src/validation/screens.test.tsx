import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { noEvidence } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";
import { ACCEPT } from "./InterviewCard";
import { ONLY_READ } from "./Item";
import { ON_ITS_WAY_MS } from "./UnseenList";

// The validation screens (#379) on the fake backend, through the real client.

const app = (api: FakeApi, path = "") => {
  window.history.replaceState(null, "", `#validations${path}`);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
};
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const press = async (name: string | RegExp) => {
  const [found] = await screen.findAllByRole("button", { name });
  await act(async () => fireEvent.click(found));
};
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByRole("textbox", { name: label }), { target: { value } });
const next = (name: string | RegExp) => screen.findByRole("heading", { level: 3, name });
const clip = (name = "demo.mp4", size = 4) => {
  const file = new File(["clip"], name);
  Object.defineProperty(file, "size", { value: size });
  return file;
};
const choose = async (label: string, file: File) => act(async () => fireEvent.change(screen.getByLabelText(label, { selector: "input" }), { target: { files: [file] } }));
const count = (api: FakeApi, request: string) => api.fake.requests.filter((r) => r === request).length;
const world = (api: FakeApi, id: string) => api.fake.world.validations.list.find((v) => v.id === id)!;
const lava = () => [...document.querySelectorAll(".fp-next-action, .fp-val-lava")];

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  vi.useRealTimers();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

describe("from nothing to a demo", () => {
  it("starts one, describes it, sets up the volumes once, uploads, and confirms what was seen", async () => {
    const api = createFakeApi("firstRun");
    api.fake.world.me.developer_mode = false;
    app(api);
    fireEvent.click(await screen.findByRole("link", { name: "Start a validation" }));
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await screen.findByRole("heading", { name: "What are we validating?" });
    type("Your company", "Acme");
    type("Your product", "Acme Sync");
    await press("Start the validation");

    await next("Say in your own words what the integration should do.");
    expect(window.location.hash).toMatch(/^#validations\/val_/);
    const id = window.location.hash.split("/")[1];
    await screen.findByRole("textbox", { name: /^What it does with Databricks/ });
    type(/^What it does with Databricks/, "A person signs in and queries tables.");
    const pick = await screen.findByRole("radio", { name: /^Connected product/ });
    await act(async () => void fireEvent.click(pick));
    fireEvent.click(await screen.findByRole("checkbox", { name: "Run SQL on Databricks" }));
    type("The User-Agent your product sends (optional)", "SomeDriver/3 (Acme_Sync/1.2)");
    expect(screen.getByText(/We will look for Acme_Sync/)).toBeTruthy();
    await press("Show the summary");
    await screen.findByRole("button", { name: ACCEPT });
    await act(async () => new Promise((done) => setTimeout(done, ON_ITS_WAY_MS + 50))); // in sight long enough to count as read
    await press(ACCEPT);
    const title = await next(/^Upload a recording/);
    expect(world(api, id)).toMatchObject({ userAgent: "Acme_Sync", expectations: "A person signs in and queries tables." });
    // The keyboard goes with the step
    expect(document.activeElement).toBe(title);

    // Once per install: the exact statements, then the two volumes
    expect(screen.queryByRole("button", { name: "Choose a recording" })).toBeNull();
    type("A catalog you can use", "main");
    type("A schema in it", "partyfact");
    expect(screen.getByLabelText("The SQL to run").textContent).toContain("CREATE VOLUME IF NOT EXISTS `main`.`partyfact`.`partyfact_uploads`;");
    await press("I ran it, use these");
    await screen.findByRole("button", { name: "Choose a recording" });
    // Both limits, before anything is chosen
    expect(screen.getByText(/mp4, mov or webm, up to 24 MB each\./)).toBeTruthy();
    expect(screen.getByText("All your clips together may be 15 minutes long. Short clips work best, one for each topic.")).toBeTruthy();

    // Too large is said before anything is sent
    await choose("Choose a recording", clip("long.mp4", 61_000_000));
    expect(screen.getByRole("alert").textContent).toContain("The limit is 24 MB");
    expect(count(api, `POST /api/validations/${id}/files`)).toBe(0);

    await choose("Choose a recording", clip());
    await next(/architecture diagram/);
    await choose("Choose a diagram", clip("plan.png"));
    await next("Your files are being checked.");
    await act(async () => api.fake.advance(1000));
    await next("Your demo is being read.");
    await act(async () => api.fake.advance(1000));
    await next("Confirm what the demo shows, or correct it.");

    // One at a time: yes, other words, no
    expect(screen.getByText("1 of 4, at 0:06")).toBeTruthy();
    await press("Yes, that is right");
    await screen.findByText("2 of 4, at 0:21");
    await press("Change the words");
    type("What it really does here", "Lists only the tables it was given");
    await press("Save and confirm");
    await screen.findByText("3 of 4, at 0:44");
    await press("No, leave it out");
    await screen.findByText("4 of 4, at 1:11");
    await press("Yes, that is right");
    // Three things are enough: what comes next is the package
    await next(/^Read exactly what will be sent/);
    expect(world(api, id).points.map((p) => [p.state, p.title.slice(0, 10)])).toEqual([
      ["confirmed", "Signs in t"], ["confirmed", "Lists only"], ["dismissed", "Runs a SQL"], ["confirmed", "Writes the"],
    ]);
    // A reworded one is the partner's, over what we had written (#442)
    await press(/^Show/);
    const reworded = within(screen.getByRole("region", { name: "Your demo" })).getByText("Lists only the tables it was given").closest("li")!;
    expect(reworded.textContent).toMatch(/givenYour wordsLists the catalogs.*Agent-written text/);
    await press(/^Review/);
    await waitFor(() => expect(lava().length).toBe(1));
    expect(((await screen.findByRole("button", { name: "Approve this package" })) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("one validation", () => {
  const STEPS = ["describe", "upload", "record", "diagram", "points", "type", "prove", "fix", "review", "sent"];
  it("shows the server's next step on every stage, with one action, and never a verdict", async () => {
    const api = createFakeApi("validations");
    for (const { id } of api.fake.world.validations.list) {
      const { unmount } = app(api, `/${id}`);
      const view = await api.validations.get(id);
      await next(view.next_step.text);
      await waitFor(() => expect(lava().length).toBe(STEPS.includes(id) ? 1 : 0));
      expect(screen.getByRole("main").textContent).not.toMatch(/passed|certified|Databricks verified/i);
      unmount();
    }
  });

  it("asks three questions at a time, shows three items a group, and says what a no took off", async () => {
    const api = createFakeApi("validations");
    app(api, "/prove");
    await press("See the full checklist");
    const questions = () => within(screen.getByRole("region", { name: "Make your list shorter" }));
    const asked = () => questions().getAllByRole("radiogroup").filter((g) => !g.closest("details"));
    expect(asked().length).toBe(3);
    const rows = () => document.querySelectorAll('[data-group="todo"] .fp-val-check').length;
    expect(rows()).toBe(3);
    fireEvent.click(within(asked()[0]).getByRole("radio", { name: "No" }));
    // A no needs its reason
    expect((questions().getAllByRole("button", { name: "Save answers" })[0] as HTMLButtonElement).disabled).toBe(true);
    await press(/^Use “Our product/);
    await press("Save answers");
    await questions().findByText(/^Saved. That took \d+ items? off your list\.$/);
    expect(Object.values(world(api, "prove").facts).filter((f) => !f.value)).toEqual([expect.objectContaining({ value: false, reason: "Our product does not do this." })]);
    fireEvent.click(button(/^Show \d+ more: Show next$/));
    expect(rows()).toBeGreaterThan(20);
  });

  const groupOf = (n: number) => within(screen.getByRole("region", { name: "Make your list shorter" })).getAllByRole("radiogroup").filter((g) => !g.closest("details"))[n];
  const answer = (n: number, value: "Yes" | "No") => fireEvent.click(within(groupOf(n)).getByRole("radio", { name: value }));

  /** Every answer waits until `letGo` is called. */
  function heldAnswers(api: FakeApi) {
    let letGo = () => {};
    const held = new Promise<void>((resolve) => (letGo = resolve));
    const setFact = api.validations.setFact.bind(api.validations);
    vi.spyOn(api.validations, "setFact").mockImplementation(async (...args) => {
      await held;
      return setFact(...args);
    });
    return () => act(async () => letGo());
  }

  it("lets nothing change while answers are being saved, so no answer is lost", async () => {
    const api = createFakeApi("validations");
    app(api, "/prove");
    await press("See the full checklist");
    const letGo = heldAnswers(api);
    answer(0, "Yes");
    answer(1, "No");
    await press(/^Use “Our product/);
    const panel = screen.getByRole("region", { name: "Make your list shorter" });
    fireEvent.click(within(panel).getAllByRole("button", { name: "Save answers" })[0]);
    const inputs = [0, 1, 2].flatMap((n) => [...groupOf(n).querySelectorAll("input")]);
    expect(inputs.map((i) => i.disabled)).toEqual(inputs.map(() => true));
    expect((within(panel).getByLabelText(/^Why not/) as HTMLInputElement).disabled).toBe(true);
    await letGo();
    await within(panel).findByText(/^Saved\./);
    expect(Object.values(world(api, "prove").facts).map((f) => f.value).sort()).toEqual([false, true, true]); // one was answered before
    expect([...groupOf(0).querySelectorAll("input")].some((i) => i.disabled)).toBe(false);
  });

  it("keeps a group of answers through a refused write: says what was saved, and tries the rest again", async () => {
    const api = createFakeApi("validations");
    app(api, "/prove");
    await press("See the full checklist");
    const asked = [0, 1, 2].map((n) => groupOf(n).querySelector("p")!.textContent!);
    [0, 1, 2].forEach((n) => answer(n, "No"));
    await press(/^Use “Our product/);
    const second = `PUT /api/validations/prove/facts/${(await api.validations.get("prove")).facts.find((f) => f.question === asked[1])!.fact_id}`;
    api.fake.world.failures[second] = { status: 503, body: { detail: { code: "database_unavailable", message: "The database cannot be reached. Try again in a minute." } } };
    await press("Save answers");
    await within(screen.getByRole("region", { name: "Make your list shorter" })).findByText("The database cannot be reached. Try again in a minute.");
    expect(screen.getByText(/^1 of 3 answers saved/)).toBeTruthy();
    expect(within(groupOf(0)).getByText("Saved.")).toBeTruthy();
    expect(screen.getAllByText("Saved.").length).toBe(1);
    // Still the same three, still answered
    expect([0, 1, 2].map((n) => groupOf(n).querySelector("p")!.textContent)).toEqual(asked);
    expect([0, 1, 2].map((n) => (within(groupOf(n)).getByRole("radio", { name: "No" }) as HTMLInputElement).checked)).toEqual([true, true, true]);
    delete api.fake.world.failures[second];
    const writes = api.fake.requests.filter((r) => r.includes("/facts/")).length;
    await press("Save the rest");
    await screen.findByText(/^Saved. That took \d+ items off your list\.$/);
    expect(api.fake.requests.filter((r) => r.includes("/facts/")).length).toBe(writes + 2);
    expect(groupOf(0).querySelector("p")!.textContent).not.toBe(asked[0]);
  });

  it("keeps a half-made selection when the page changes under it", async () => {
    const api = createFakeApi("validations");
    app(api, "/prove");
    await press("See the full checklist");
    const [first, last] = [groupOf(0).querySelector("p")!.textContent, (await api.validations.get("prove")).facts.find((f) => f.question === groupOf(2).querySelector("p")!.textContent)!];
    answer(0, "Yes");
    await act(async () => void (await api.validations.setFact("prove", last.fact_id, true)));
    expect(groupOf(0).querySelector("p")!.textContent).toBe(first);
    expect((within(groupOf(0)).getByRole("radio", { name: "Yes" }) as HTMLInputElement).checked).toBe(true);
  });

  it("shows what it took as a yes as chosen, and marked as assumed", async () => {
    app(createFakeApi("validations"), "/prove");
    await press("See the full checklist");
    const fold = (await screen.findByText(/taken as yes from what you showed us$/)).closest("details")!;
    const boxes = within(fold).getAllByRole("radio", { name: "Yes, assumed", hidden: true }) as HTMLInputElement[];
    expect(boxes.length).toBeGreaterThan(0);
    expect(boxes.every((b) => b.checked)).toBe(true);
  });

  it("says why nothing can be uploaded when the settings cannot be read, and reads them again", async () => {
    const api = createFakeApi("validations");
    const down = { status: 503, body: { detail: { code: "database_unavailable", message: "The database cannot be reached. Try again in a minute." } } };
    api.fake.world.failures["GET /api/validations/settings"] = down;
    const first = app(api, "/upload");
    expect((await screen.findByRole("alert")).textContent).toContain("The database cannot be reached");
    expect(screen.queryByRole("button", { name: "Choose a recording" })).toBeNull();
    delete api.fake.world.failures["GET /api/validations/settings"];
    await press("Try again");
    expect(((await screen.findByRole("button", { name: "Choose a recording" })) as HTMLButtonElement).disabled).toBe(false);
    first.unmount();
    // Coming back to the page is enough too
    api.fake.world.failures["GET /api/validations/settings"] = down;
    app(api, "/upload");
    await screen.findByRole("alert");
    delete api.fake.world.failures["GET /api/validations/settings"];
    await act(async () => void window.dispatchEvent(new Event("focus")));
    expect(await screen.findByRole("button", { name: "Choose a recording" })).toBeTruthy();
  });

  it("gives the score in two parts, with the mark as a goal and not a gate", async () => {
    const api = createFakeApi("validations");
    world(api, "prove").evidence["connected.telemetry.sql"] = [noEvidence({ source: "partner", words: "The driver sets it." })];
    app(api, "/prove");
    const { score, score_shown, score_by_word } = await api.validations.get("prove");
    expect([score_by_word! > 0, score_shown! + score_by_word!]).toEqual([true, score]);
    expect((await screen.findByRole("button", { name: "See the full checklist" })).parentElement!.textContent).toContain(`Score ${score} of 100`);
    await press("See the full checklist");
    const box = screen.getByRole("region", { name: "Your checklist" }).querySelector(".fp-val-score")!;
    expect([...box.querySelectorAll("p")].map((p) => p.textContent!.trim())).toEqual([
      `Score ${score} of 100`, `${score_shown} shown ${score_by_word} by your word`, "60 is a good goal. You can send with less. A Databricks partner engineer decides.",
    ]);
  });

  it("offers code and logs in one quiet line, says before the code is given that it is only read, and asks for neither", async () => {
    const api = createFakeApi("validations");
    app(api, "/prove");
    expect(screen.queryByText(/your code or logs/)).toBeNull();
    await press("See the full checklist");
    const share = () => within(screen.getByRole("region", { name: "Your code and logs" }));
    expect(share().getByText("Share your code or logs, and what they show earns full points. You do not need to.")).toBeTruthy();
    expect(share().queryByRole("textbox")).toBeNull();
    await press("Share your code");
    expect(share().getByText(ONLY_READ)).toBeTruthy();
    type("A public GitHub repository", "acme/pipeline");
    await press("Save the repository");
    await waitFor(() => expect(world(api, "prove").repo).toBe("acme/pipeline"));
    // It has a panel of its own now, and only the logs are left to offer
    expect(await screen.findByRole("region", { name: "Your logs" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Share your code" })).toBeNull();
    await press("Share your logs");
    expect(button("Check my logs")).toBeTruthy();
  });

  it("locks the same way in the taken-as-yes fold", async () => {
    const api = createFakeApi("validations");
    app(api, "/prove");
    await press("See the full checklist");
    const fold = (await screen.findByText(/taken as yes from what you showed us$/)).closest("details")!;
    const inputs = () => [...fold.querySelectorAll("input")];
    const count = inputs().length / 2;
    const letGo = heldAnswers(api);
    // Space confirms the guess in one press
    fireEvent.keyDown(inputs()[0], { key: " " });
    expect(fold.querySelectorAll("[data-assumed]").length).toBe(count - 1);
    fireEvent.submit(fold.querySelector("form")!);
    expect(inputs().every((i) => i.disabled)).toBe(true);
    await letGo();
    await waitFor(() => expect(fold.querySelectorAll("[data-assumed]").length).toBe(count - 1));
    expect(inputs().length / 2).toBe(count - 1);
    expect(Object.values(world(api, "prove").facts).map((f) => f.value)).toEqual([true, true]); // one was answered before
  });

  it("locks a changed answer too, and names its button for what it does", async () => {
    const api = createFakeApi("validations");
    world(api, "prove").facts.uses_genie = { value: false, reason: "No Genie.", at: "2026-12-27T15:00:00Z" };
    app(api, "/prove");
    await press("See the full checklist");
    const row = [...document.querySelectorAll<HTMLElement>("div.fp-val-answer")].find((r) => r.textContent!.includes("Genie"))!;
    const change = row.querySelector("button")!;
    fireEvent.click(change);
    expect(change.textContent).toBe("Close");
    expect(change.getAttribute("aria-label")).toBe("Close: Does the product show answers from Genie?");
    const letGo = heldAnswers(api);
    fireEvent.click(row.querySelectorAll("input")[0]);
    fireEvent.submit(row.querySelector("form")!);
    expect([...row.querySelectorAll("input")].every((i) => i.disabled)).toBe(true);
    await letGo();
    await waitFor(() => expect(world(api, "prove").facts.uses_genie.value).toBe(true));
    await waitFor(() => expect(row.querySelector("form")).toBeNull());
    expect(document.activeElement).toBe(change);
  });

  it("gives focus back to the reason when a save started with Enter is refused", async () => {
    const api = createFakeApi("validations");
    app(api, "/prove");
    await press("See the full checklist");
    answer(0, "No");
    const reason = screen.getByLabelText(/^Why not/) as HTMLInputElement;
    fireEvent.change(reason, { target: { value: "Not in this product." } });
    const letGo = heldAnswers(api);
    const id = (await api.validations.get("prove")).facts.find((f) => f.question === groupOf(0).querySelector("p")!.textContent)!.fact_id;
    api.fake.world.failures[`PUT /api/validations/prove/facts/${id}`] = { status: 503, body: { detail: { code: "x", message: "Try again in a minute." } } };
    reason.focus();
    fireEvent.submit(reason.form!);
    expect(reason.disabled).toBe(true);
    reason.blur(); // as Chrome does to a field that is turned off
    await letGo();
    await screen.findByText("Try again in a minute.");
    expect(document.activeElement).toBe(reason);
  });

  it("opens evidence at its moment in the demo", async () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
    const api = createFakeApi("validations");
    app(api, "/fix");
    await press("See the full checklist");
    await press(/^Writes to managed tables by default/);
    await press(/^Play the demo at 1:13: The save screen/);
    const video = screen.getByLabelText("Your demo, acme-sync-demo.mp4") as HTMLVideoElement;
    expect(video.getAttribute("src")).toBe("/api/validations/fix/files/demo1/content");
    Object.defineProperty(video, "readyState", { value: 1 });
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(73);
    expect(play).toHaveBeenCalled();
    // Playback that is not there yet is said, and is not a dead end
    fireEvent.error(video);
    expect(screen.getByText(/cannot be played here yet/)).toBeTruthy();
    expect(button("Try again")).toBeTruthy();
    play.mockRestore();
  });

  it("leads back to the package after a save far below it, for as long as that is an older one", async () => {
    app(createFakeApi("validations"), "/prove");
    await screen.findByRole("button", { name: "Approve this package" });
    await press("See the full checklist");
    const list = within(screen.getByRole("region", { name: /^(Make your list shorter|Your answers)$/ }));
    expect(screen.queryByText(/Your package above changed/)).toBeNull();
    fireEvent.click(list.getAllByRole("radio", { name: "Yes" })[0]);
    await press("Save answers");
    expect((await list.findByText(/^Your package above changed\./)).closest(".fp-val-took")!.textContent).toBe("Saved. Your package above changed. Go to it");
    await press("Go to it");
    await waitFor(() => expect(document.activeElement).toBe(document.getElementById("val-next")));
    await press("Show what changed");
    expect(screen.queryByText(/Your package above changed/)).toBeNull();
    // The item goes to another group, so its first group says it
    await press(/^SQL connections carry your User-Agent/);
    await press("Tell us instead");
    type("In your own words", "Our driver sets it.");
    await press("Save what you said");
    expect((await screen.findByText(/^Your package above changed\./)).closest("[data-group]")!.getAttribute("data-group")).toBe("todo");
  });

  it("promises nothing for a word about an item that is half shown", async () => {
    const api = createFakeApi("validations");
    const get = api.validations.get;
    api.validations.get = async (id) => {
      const v = await get.call(api.validations, id);
      return { ...v, items: v.items.map((i) => (i.title.startsWith("SQL connections carry") ? { ...i, status: "partly" as const } : i)) };
    };
    app(api, "/prove");
    await press("See the full checklist");
    await press(/^Show \d+ more: Show next$/);
    await press(/^SQL connections carry your User-Agent/);
    await press("Tell us instead");
    expect(screen.getByText("Both go into the package.")).toBeTruthy();
    expect(screen.queryByText(/earns half/)).toBeNull();
  });

  it("keeps a claim in the partner's words, and says who checks it", async () => {
    const api = createFakeApi("validations");
    app(api, "/prove");
    await press("See the full checklist");
    await press(/^Show \d+ more: Show next$/);
    await press(/^SQL connections carry your User-Agent/);
    await press("Tell us instead");
    expect(screen.getByText(/Your word earns half the points\. A clip or a file that shows it earns all\.$/)).toBeTruthy();
    type("In your own words", "Our driver sets it <b>itself</b>");
    await press("Save what you said");
    await press("Show: You told us");
    expect(screen.getByText("They earn half the points. Something that shows them earns all.")).toBeTruthy();
    await press(/^SQL connections carry your User-Agent/);
    await screen.findByText("You told us this.");
    // Text, never markup
    expect(screen.getByText("Our driver sets it <b>itself</b>")).toBeTruthy();
  });

  it("says a part that is still to come calmly, and a refusal in the server's words", async () => {
    const api = createFakeApi("validations");
    api.fake.world.validations.soon = true;
    app(api, "/upload");
    await screen.findByRole("button", { name: "Choose a recording" });
    await choose("Choose a recording", clip());
    expect((await screen.findByText(/not ready yet/)).getAttribute("role")).toBe("status");
    expect(screen.queryByRole("alert")).toBeNull();
    api.fake.world.validations.soon = false;
    api.fake.world.validations.refuseUpload = { name: "demo.mp4", status: 409, code: "duplicate_file", message: "This file is already here. Choose another one." };
    await choose("Choose a recording", clip());
    expect((await screen.findByRole("alert")).textContent).toBe("This file is already here. Choose another one.");
  });

  it("says how much time the clips have left, from the server's own number", async () => {
    const api = createFakeApi("validations");
    const files = world(api, "prove").files;
    const open = async () => {
      const page = app(api, "/prove");
      await press(/^Show ?done$/);
      return page;
    };
    const first = await open();
    await press("Add a clip");
    expect(screen.getByText(/^All your clips together may be 15 minutes long\. You have 13:24 left\. Short clips/)).toBeTruthy();
    first.unmount();

    // A clip whose length nobody knows yet is not in it, whatever it was added as
    files.push({ ...files[0], file_id: "more", kind: "other", name: "more.MOV", state: "received", duration_s: null });
    const second = await open();
    await press("Add a document");
    expect(screen.getByText("A clip added here counts too. All your clips together may be 15 minutes long. You have 13:24 left, without the clip that is still being checked.")).toBeTruthy();
    second.unmount();

    // Refused: the reason, and what to do
    Object.assign(files.at(-1)!, { state: "rejected", duration_s: 805, reject_code: "demos_too_long" });
    const third = await open();
    await screen.findByText(/13:25 long\. Cannot be used\. With it, your clips would be longer than 15 minutes together\. Upload a shorter one, or remove another clip/);
    third.unmount();

    // Full, or over it from before there was a limit: nothing is wrong, and there is no button that would be refused
    files[0].duration_s = 1200;
    await open();
    await press("Add a clip");
    expect(screen.getByText("Your clips fill the 15 minutes they may have together. To add another one, remove one first.").getAttribute("role")).toBeNull();
    expect(screen.queryByRole("button", { name: "Choose a recording" })).toBeNull();
    await press("Add a document");
    expect(button("Choose a document")).toBeTruthy();
  });

  it("says every alert in words, and calls the yearly check that, never a renewal", async () => {
    const api = createFakeApi("validations");
    const kinds = ["new_check_started", "no_longer_compliant", "needs_new_evidence", "time_to_check_again"] as const;
    world(api, "prove").alerts = kinds.map((kind, n) => ({ alert_id: n + 1, kind, item_id: null, created_at: "2026-12-20T10:00:00Z" }));
    app(api, "/prove");
    await screen.findByText("It is time for the yearly check.");
    const said = [...document.querySelectorAll(".fp-val-toast > span")].map((e) => e.textContent!.trim());
    expect(said).toHaveLength(4);
    expect(said.every((words) => words.length > 10)).toBe(true);
    expect(said[0]).toMatch(/yearly check.*needs your recording and your diagram again/);
    expect(said.join(" ")).not.toMatch(/renew|lapse|expire/i);
  });

  it("says when a clip could not be heard, and nothing when the server does not say", async () => {
    const api = createFakeApi("validations");
    const show = () => press(/^Show ?done$/);
    const first = app(api, "/prove");
    await show();
    await screen.findByRole("region", { name: "Your demo" });
    expect(screen.queryByText(/could not hear/)).toBeNull();
    first.unmount();
    world(api, "prove").evidence["connected.demo"][0].sound_read = false;
    app(api, "/prove");
    await show();
    expect(await screen.findByText(/We could not hear this clip/)).toBeTruthy();
  });

  it("is read-only once sent", async () => {
    app(createFakeApi("validations"), "/sent");
    await next(/^Your package was put in your outbox/);
    for (const stage of ["Describe", "Show", "Review"]) {
      fireEvent.click(button(new RegExp(`^${stage} ?done$`)));
      expect(screen.queryByText("Show next")).toBeNull();
      expect(within(screen.getByRole("main")).queryAllByRole("button", { name: /^(Change|Add|Remove|Leave|Save|Upload|Skip|Tell|Ask)/ })).toEqual([]);
    }
  });

  it("asks for nothing on a sent checklist, not even in a row", async () => {
    const api = createFakeApi("validations");
    const v = world(api, "sent");
    v.facts = {};
    v.evidence = {};
    app(api, "/sent");
    await next(/^Your package was put in your outbox/);
    await press("See the full checklist");
    const asks = (await api.validations.get("sent")).items.map((i) => i.ask);
    const rows = document.querySelectorAll<HTMLElement>('[data-group="todo"] .fp-val-check');
    expect(rows.length).toBe(3);
    fireEvent.click(within(rows[0]).getByRole("button"));
    for (const ask of asks) expect(screen.getByRole("main").textContent).not.toContain(ask);
  });

  it("says an id that is not there, with a way back", async () => {
    app(createFakeApi("validations"), "/nope");
    expect((await screen.findByRole("alert")).textContent).toContain("Nothing here has that id");
    expect(screen.getByRole("link", { name: "All validations" }).getAttribute("href")).toBe("#validations");
  });
});

describe("staying current", () => {
  it("holds one stream, reads on a frame, on focus and after a write, and never on a timer", async () => {
    vi.useFakeTimers();
    const api = createFakeApi("validations");
    const { unmount } = app(api, "/reading");
    await act(() => vi.advanceTimersByTimeAsync(100));
    const reads = () => count(api, "GET /api/validations/reading");
    expect(count(api, "STREAM /api/validations/reading/stream")).toBe(1);
    const before = api.fake.requests.length;
    await act(() => vi.advanceTimersByTimeAsync(3_600_000));
    expect(api.fake.requests.slice(before)).toEqual([]);

    const n = reads();
    await act(async () => void window.dispatchEvent(new Event("focus")));
    expect(reads()).toBe(n + 1);
    world(api, "reading").work = [];
    await act(async () => void (await api.validations.setUserAgent("reading", "Acme_Stream")));
    expect(screen.getByRole("heading", { level: 3, name: /^Confirm the partner type/ })).toBeTruthy();
    expect(count(api, "STREAM /api/validations/reading/stream")).toBe(1);
    unmount();
    const after = api.fake.requests.length;
    await act(async () => void window.dispatchEvent(new Event("focus")));
    expect(api.fake.requests.length).toBe(after);
  });

  it("refreshes the list on focus, and puts the one that needs the partner first", async () => {
    const api = createFakeApi("validations");
    app(api);
    expect((await screen.findByRole("link", { name: "Continue with Acme Sync" })).getAttribute("href")).toBe("#validations/describe");
    expect(within(screen.getByRole("list", { name: "Validations" })).getAllByRole("article").length).toBe(12);
    const reads = count(api, "GET /api/validations");
    world(api, "describe").expectations = "Now described.";
    await act(async () => void window.dispatchEvent(new Event("focus")));
    expect(count(api, "GET /api/validations")).toBe(reads + 1);
    expect(screen.getByRole("region", { name: /^Upload a recording/ })).toBeTruthy();
  });
});
