import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { ZIP } from "../api/fake/validations.fake";
import { ApiError } from "../api/views";
import { FloorShell } from "../floor/FloorShell";
import { splitSupplier, withSupplier } from "./colleague";
import { SENT } from "./words";

// Review, send, a new check and asking a colleague (#379), through the real client on the fake.

const open = (api: FakeApi, id: string) => {
  window.history.replaceState(null, "", `#validations/${id}`);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
};
const press = async (name: string | RegExp) => {
  const [found] = await screen.findAllByRole("button", { name });
  await act(async () => fireEvent.click(found));
};
/** An item's row in the full checklist. */
const openRow = async (title: RegExp) => {
  await press("See the full checklist");
  for (const more of screen.queryAllByRole("button", { name: /^Show \d+ more: / })) fireEvent.click(more);
  await press(title);
};
const world = (api: FakeApi, id: string) => api.fake.world.validations.list.find((v) => v.id === id)!;
const count = (api: FakeApi, request: string) => api.fake.requests.filter((r) => r === request).length;
const part = (name: string) => document.querySelector<HTMLDetailsElement>(`details[data-part="${name}"]`)!;
const sent = () => screen.findByRole("heading", { level: 3, name: SENT });
/** The two-step path of the held button: a press, then a second one. */
const hold = async () => {
  await press("Hold to send");
  await press("Confirm send");
};

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  vi.useRealTimers();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

const BAD_GATEWAY = { status: 502, body: { detail: "Bad gateway" } };
/** Another tab changes the package and approves what it then is. `signal`: this page is told of it. */
async function otherTabApproves(api: FakeApi, id: string, { signal = false, readsFail = false } = {}) {
  world(api, id).expectations = "Another tab wrote this.";
  const { manifest_sha256 } = await api.validations.getPackage(id);
  if (readsFail) api.fake.world.failures[`GET /api/validations/${id}/package`] = BAD_GATEWAY;
  if (signal) await act(async () => void (await api.validations.approvePackage(id, manifest_sha256)));
  else world(api, id).approved = manifest_sha256;
}
const sends = (api: FakeApi, id: string) => count(api, `POST /api/validations/${id}/package/send`);

describe("reading and sending the package", () => {
  it("cannot send what another tab approved while this tab's reads fail", async () => {
    const api = createFakeApi("validations");
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    await otherTabApproves(api, "approved", { signal: true, readsFail: true });
    await screen.findByText(/could not check that this is still the package you approved/);
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
    delete api.fake.world.failures["GET /api/validations/approved/package"];
    await press("Check again");
    await screen.findByText(/Something changed since you opened this/);
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
    expect(sends(api, "approved")).toBe(0);
  });

  it("asks before it sends, so an approval it never heard of is found, and sends nothing if it cannot ask", async () => {
    const api = createFakeApi("validations");
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    api.fake.world.failures["GET /api/validations/approved/package"] = BAD_GATEWAY;
    await hold();
    await screen.findByText(/could not check/);
    expect(screen.queryByText(/do not know yet if the package is in your outbox/)).toBeNull();
    delete api.fake.world.failures["GET /api/validations/approved/package"];
    await press("Check again");
    await screen.findByRole("button", { name: "Hold to send" });
    await otherTabApproves(api, "approved"); // and no word of it
    await hold();
    await screen.findByText(/Something changed since you opened this/);
    expect(sends(api, "approved")).toBe(0);
  });

  it("says nothing about a send from the failed check until the package was read again", async () => {
    const api = createFakeApi("validations");
    const shown = await api.validations.getPackage("approved");
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    let answer = (_: typeof shown) => {};
    vi.spyOn(api.validations, "getPackage")
      .mockRejectedValueOnce(new ApiError(502, "Bad gateway"))
      .mockImplementation(() => new Promise((done) => (answer = done)));
    await hold();
    await screen.findByText("Bad gateway");
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
    await act(async () => answer(shown));
    await screen.findByRole("button", { name: "Hold to send" });
    expect(sends(api, "approved")).toBe(0);
  });

  it("names what it showed when it sends, so the server refuses a change in between", async () => {
    const api = createFakeApi("validations");
    const shown = await api.validations.getPackage("approved");
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    await otherTabApproves(api, "approved");
    vi.spyOn(api.validations, "getPackage").mockResolvedValueOnce(shown);
    const send = vi.spyOn(api.validations, "sendPackage");
    await hold();
    await screen.findByText(/Something changed since you opened this/);
    expect(send).toHaveBeenCalledWith("approved", shown.manifest_sha256);
    expect(world(api, "approved").sent).toBeNull();
    // One thing to do, and it is not to send again
    expect(screen.queryByText(/Send it again|approve it again/i)).toBeNull();
  });

  // Another tab changed, approved and already sent the package this tab still shows
  it.each([
    ["the page finds out when it asks", false, false],
    ["the server refuses it", true, false],
    ["the server refuses it and nothing can be read after that", true, true],
  ])("ends on what was sent when another package went out first: %s", async (_how, between, readsFail) => {
    const api = createFakeApi("validations");
    const shown = await api.validations.getPackage("approved");
    const PACKAGE = "GET /api/validations/approved/package";
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    await otherTabApproves(api, "approved");
    const other = await api.validations.getPackage("approved");
    Object.assign(world(api, "approved"), { sent: { ...other, state: "written", can_send: false }, sentAt: "2026-12-20T10:00:00Z" }); // and no word of it
    if (between) vi.spyOn(api.validations, "getPackage").mockResolvedValueOnce(shown);
    if (readsFail) Object.assign(api.fake.world.failures, { [PACKAGE]: BAD_GATEWAY, "GET /api/validations/approved": BAD_GATEWAY });
    await hold();
    await screen.findByText("A package of this check is already in your outbox. Start a new check to change anything.");
    expect(screen.queryByRole("button", { name: /Hold to send|Approve this/ })).toBeNull();
    expect(screen.queryByText(/Send it again|It has not been sent yet|do not know yet/)).toBeNull();
    if (readsFail) {
      for (const key of Object.keys(api.fake.world.failures)) delete api.fake.world.failures[key];
      await press("Check again");
    }
    await sent();
    const panel = await screen.findByRole("region", { name: "What is in your package" });
    await within(panel).findByText("Another tab wrote this.");
    // Why the press did not send is still there to read
    expect(screen.getByText("A package of this check is already in your outbox. Start a new check to change anything.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Hold to send|Approve this/ })).toBeNull();
    expect(sends(api, "approved")).toBe(between ? 1 : 0);
    expect(world(api, "approved").sent!.manifest_sha256).toBe(other.manifest_sha256);
  });

  it("does not offer to send another tab's approval of another package", async () => {
    const api = createFakeApi("validations");
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    await otherTabApproves(api, "approved", { signal: true });
    await screen.findByText(/Something changed since you opened this/);
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
    expect(part("description").textContent).not.toContain("Another tab wrote this.");
  });

  it("asks for a new approval when the old one no longer counts", async () => {
    const api = createFakeApi("validations");
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    world(api, "approved").approved = null;
    await hold();
    expect((await screen.findByRole("alert")).textContent).toBe("Your approval no longer counts. Approve the package again.");
    expect(screen.getByRole("button", { name: "Approve this package" })).toBeTruthy();
    expect(sends(api, "approved")).toBe(0);
  });

  it.each([
    ["was answered", null],
    ["lost its answer", { status: 504, code: "", message: "Gateway timeout", anyway: true }],
  ])("says it was sent when the send %s and the page cannot be read again", async (_how, answer) => {
    const api = createFakeApi("validations");
    api.fake.world.validations.sendAnswers = answer;
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    api.fake.world.failures["GET /api/validations/approved"] = BAD_GATEWAY;
    await hold();
    await sent();
    expect(screen.getByText("See what is in it")).toBeTruthy();
    expect(screen.queryByText(/You approved this package|do not know yet/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Approve this|Hold to send/ })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Send the package you approved." })).toBeNull();
  });

  it("asks to look for visible passwords before approving, and says where the server found one", async () => {
    const api = createFakeApi("validations");
    open(api, "review");
    await screen.findByText(/^First look through your pictures, PDFs and videos for visible passwords or tokens/);
    const found = "Your description has what looks like a GitHub token, so this cannot be sent.";
    vi.spyOn(api.validations, "approvePackage").mockRejectedValue(new ApiError(409, found, "secret_found"));
    await press("Approve this package");
    expect((await screen.findByRole("alert")).textContent).toBe(found);
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
  });

  it("shows every field the server gives, then approves and sends once", async () => {
    const api = createFakeApi("validations");
    open(api, "review");
    const approve = await screen.findByRole("button", { name: "Approve this package" });
    const { manifest } = await api.validations.getPackage("review");
    const text = document.querySelector(".fp-val-package")!.textContent!;
    // Each leaf of the manifest is on the page, as it is or in its words
    for (const leaf of [
      manifest.partner_name, manifest.product_name, manifest.expectations, manifest.checklist, manifest.checklist_sha256, manifest.commit_sha!,
      manifest.app_version, `score ${manifest.score}`, ...manifest.points.map((p) => p.title), ...manifest.items.map((i) => i.title),
      ...[...manifest.files, ...manifest.removed_files].flatMap((f) => [f.name, f.sha256, f.file_id]), "The product does not do this.", "We keep table names only",
    ]) expect(text).toContain(leaf);
    expect(text).toContain("It spoke against: Writes to managed tables by default");
    expect(screen.getByRole("main").textContent).not.toMatch(/this is everything|passed|certified/i);

    fireEvent.click(approve);
    fireEvent.click(approve);
    await screen.findByRole("button", { name: "Hold to send" });
    expect(count(api, "POST /api/validations/review/package/approve")).toBe(1);
    expect(count(api, "POST /api/validations/review/package/send")).toBe(0);
    await hold();
    await sent();
    expect(count(api, "POST /api/validations/review/package/send")).toBe(1);
    const panel = await screen.findByRole("region", { name: "What is in your package" });
    await within(panel).findByText("setup-guide.pdf", { exact: false, selector: "li" });
    expect(within(panel).queryByRole("button", { name: /send|approve/i })).toBeNull();
  });

  it("shows the very pages of the package before the approval and after it, in frames that may do nothing (#450)", async () => {
    const api = createFakeApi("validations");
    world(api, "review").expectations = "Copies <script>alert(1)</script> tables";
    open(api, "review");
    await screen.findByRole("button", { name: "Approve this package" });
    const { pages } = await api.validations.getPackage("review");
    const same = async () => {
      const region = await screen.findByRole("region", { name: "The pages Databricks reads" });
      const frames = () => [...region.querySelectorAll("iframe")];
      // The evidence is there to read. The app's results are one press away, as for the engineer
      expect([...region.querySelectorAll("details")].map((d) => d.open)).toEqual([true, false]);
      const results = within(region).getByText(/the app's own results/);
      fireEvent.click(results);
      expect(frames().map((f) => f.getAttribute("srcdoc"))).toEqual(pages!.map((p) => p.html));
      expect(frames().map((f) => f.getAttribute("sandbox"))).toEqual(["", ""]);
      fireEvent.click(results);
      expect(region.compareDocumentPosition(document.querySelector(".fp-val-package")!)).toBe(Node.DOCUMENT_POSITION_PRECEDING);
    };
    await same();
    await press("Approve this package");
    await hold();
    await sent();
    // What was sent is one line until it is asked for, and then the same
    expect(document.querySelector("iframe")).toBeNull();
    fireEvent.click(await screen.findByText("Show it"));
    await same();
  });

  it("says why an approval no longer counts, and blames an update only for what it did (#485)", async () => {
    const api = createFakeApi("validations");
    const review = world(api, "review");
    review.ended = { app_version: "0.0.9", outbox_changed: false, changes: [{ field: "items", by_update: true, hides_secret: false }, { field: "pages", by_update: true, hides_secret: false }, { field: "a_new_field", by_update: true, hides_secret: false }] };
    const { unmount } = open(api, "review");
    const said = async () => (await screen.findByText(/You approved this package before/)).closest("[role=status]")!.textContent!;
    expect(await said()).toContain("You changed nothing there: The checklist, The pages Databricks reads, Technical details.");
    expect(await said()).not.toMatch(/Not as you approved it|0\.0\.9/);
    expect(part("items").textContent).toContain("Changed");
    expect(part("description").textContent).not.toContain("Changed");
    unmount();

    review.ended = { app_version: "0.0.9", outbox_changed: false, changes: [{ field: "expectations", by_update: false, hides_secret: false }, { field: "track", by_update: false, hides_secret: false }, { field: "questions_copied_by_partner", by_update: false, hides_secret: false }] };
    open(api, "review");
    expect(await said()).toContain("Not as you approved it: Your description, Questions you copied in. The app was also updated since, from version 0.0.9 to 0.1.0, and that can be a reason too.");
    expect(await said()).not.toContain("You changed nothing");
    await press("Approve this package");
    await screen.findByRole("button", { name: "Hold to send" });
    expect(screen.queryByText(/You approved this package before/)).toBeNull();
    cleanup();

    // The app knows a new kind of token, and hides it in its own words (#510)
    review.approved = null;
    review.ended = { app_version: "0.0.9", outbox_changed: false, changes: [{ field: "points", by_update: true, hides_secret: true }, { field: "points_not_answered", by_update: true, hides_secret: true }] };
    open(api, "review");
    expect(await said()).toContain("The app now hides what looks like a password or a token in the words it had written itself, under What your demo shows. You changed nothing there.");
    expect(await said()).not.toMatch(/An update of the app changed|Not as you approved/);
  });

  it("names the outbox, and no update, when only the outbox ended the approval (#485)", async () => {
    const api = createFakeApi("validations");
    world(api, "review").ended = { app_version: "0.0.9", outbox_changed: true, changes: [] };
    open(api, "review");
    const said = (await screen.findByText(/You approved this package before/)).closest("[role=status]")!.textContent!;
    expect(said).toContain("The volume for approved packages is another one now");
    expect(said).toContain("What is in the package is the same.");
    expect(said).not.toMatch(/update|different now|0\.0\.9/);
  });

  it("has a frame only for a page that is open, folds with the press itself, and opens the whole page (#450)", async () => {
    const api = createFakeApi("validations");
    open(api, "review");
    const region = await screen.findByRole("region", { name: "The pages Databricks reads" });
    const frames = () => [...document.querySelectorAll("iframe")].map((f) => f.title);
    const [first, second] = ["To read first: the evidence", "After that: the app's own results"];
    expect(frames()).toEqual([first]);
    const fold = (title: string) => fireEvent.click(within(region).getByText(title));
    fold(second);
    expect(frames()).toEqual([first, second]);
    fold(second); // no waiting: what is under the closed fold can be pressed at once
    fold(first);
    expect(frames()).toEqual([]);
    fold(first);
    await press("Read the whole page");
    const whole = screen.getByRole("dialog", { name: first });
    expect(whole.querySelector("iframe")!.getAttribute("sandbox")).toBe("");
    fireEvent.click(within(whole).getByRole("button", { name: `Close ${first}` }));
    expect(frames()).toEqual([first]);
  });

  it("says that a sent package has pages this version can no longer show, and nothing for one that never had any", async () => {
    for (const [pages, said] of [[{ layout: 9, files: [] }, true], [null, false]] as const) {
      cleanup();
      const api = createFakeApi("validations");
      const read = api.validations.getPackage;
      vi.spyOn(api.validations, "getPackage").mockImplementation(async (id) => {
        const now = await read(id);
        return { ...now, state: "written", pages: null, manifest: { ...now.manifest, pages: pages && { ...pages, files: [] } } };
      });
      open(api, "approved");
      fireEvent.click(await screen.findByText("See what is in it"));
      expect(screen.queryByText(/this version of the app can no longer show them/) !== null).toBe(said);
    }
  });

  it("never swaps the package under the reader, or approves one that was not shown", async () => {
    const api = createFakeApi("validations");
    open(api, "review");
    await screen.findByRole("button", { name: "Approve this package" });
    // Another tab changes the description
    await act(async () => void (await api.validations.setExpectations("review", "It also reads Genie answers.")));
    expect((await screen.findByRole("alert")).textContent).toContain("Something changed since you opened this");
    expect(part("description").textContent).not.toContain("Genie");
    expect(screen.queryByRole("button", { name: "Approve this package" })).toBeNull();
    await press("Show what changed");
    expect(part("description").textContent).toContain("It also reads Genie answers.");
    expect([...document.querySelectorAll(".fp-val-part")].filter((p) => p.textContent!.includes("Changed")).map((p) => [p.getAttribute("data-part"), p.hasAttribute("open")])).toEqual([[null, true], ["description", true]]);
    // The way down to Approve moves the focus beside the button, never onto it: a held Enter would press it
    const approve = vi.spyOn(api.validations, "approvePackage");
    await press("Go to Approve");
    expect(document.activeElement).toBe(screen.getByRole("group", { name: "Approve" }));
    expect(document.activeElement!.contains(screen.getByRole("button", { name: "Approve this package" }))).toBe(true);
    expect(approve).not.toHaveBeenCalled();
    await press("Approve this package");
    await screen.findByRole("button", { name: "Hold to send" });

    // The same after approving: the approval no longer counts, and says so
    await act(async () => void (await api.validations.setExpectations("review", "And writes tables.")));
    await screen.findByText(/Something changed since you opened this/);
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
  });

  it("is refused by the server if the change was not seen yet, and then shows it", async () => {
    const api = createFakeApi("validations");
    open(api, "review");
    await screen.findByRole("button", { name: "Approve this package" });
    world(api, "review").expectations = "Changed with no signal yet."; // no frame
    const approve = vi.spyOn(api.validations, "approvePackage");
    await press("Approve this package");
    await screen.findByText(/Something changed since you opened this/);
    // It named what was on screen, not what the server has now
    expect(approve).toHaveBeenCalledTimes(1);
    expect(approve.mock.calls[0][1]).not.toBe((await api.validations.getPackage("review")).manifest_sha256);
    expect(world(api, "review").approved).toBeNull();
  });

  it("says a send that did not finish is safe to repeat, and one that did finish is not repeated", async () => {
    const api = createFakeApi("validations");
    const lost = { status: 504, code: "", message: "Gateway timeout" };
    api.fake.world.validations.sendAnswers = lost;
    const { unmount } = open(api, "approved");
    await hold();
    expect((await screen.findByRole("alert")).textContent).toMatch(/do not know yet if the package is in your outbox.*never be there twice/);
    await hold();
    await sent();
    unmount();

    // The answer was lost, but it had gone out: no second send, no error
    const other = createFakeApi("validations");
    other.fake.world.validations.sendAnswers = { ...lost, anyway: true };
    open(other, "approved");
    await hold();
    await sent();
    expect(count(other, "POST /api/validations/approved/package/send")).toBe(1);
    expect(screen.queryByText(/do not know yet/)).toBeNull();
  });

  it("says why a send was refused", async () => {
    const api = createFakeApi("validations");
    api.fake.world.validations.sendAnswers = { status: 409, code: "cannot_send", message: "This is not ready to send.", stops: ["no_diagram", "a_new_one"] };
    open(api, "approved");
    await hold();
    expect((await screen.findByRole("alert")).textContent).toBe("This is not ready to send.");
    expect(screen.getByText("There is no diagram that could be opened yet.")).toBeTruthy();
  });

  it.each(["storage_refused", "outside_outbox", "settings_missing"])("shows the server's own words for %s, which is no doubt about a send", async (code) => {
    const api = createFakeApi("validations");
    api.fake.world.validations.sendAnswers = { status: 500, code, message: "The server's own words." };
    open(api, "approved");
    await hold();
    expect((await screen.findByRole("alert")).textContent).toBe("The server's own words.");
    expect(screen.queryByText(/do not know yet/)).toBeNull();
  });

  it("claims nothing about a send that got no answer while the package cannot be read", async () => {
    const api = createFakeApi("validations");
    api.fake.world.validations.sendAnswers = { status: 504, code: "", message: "Gateway timeout" };
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    const send = api.validations.sendPackage;
    vi.spyOn(api.validations, "sendPackage").mockImplementationOnce((...a) => {
      api.fake.world.failures["GET /api/validations/approved/package"] = BAD_GATEWAY;
      return send(...a);
    });
    await hold();
    await screen.findByText("We do not know yet if the package is in your outbox. Check again to find out.");
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
    delete api.fake.world.failures["GET /api/validations/approved/package"];
    await press("Check again");
    await screen.findByRole("button", { name: "Hold to send" });
  });

  it("says where a send that failed may have left an older package", async () => {
    const api = createFakeApi("validations");
    world(api, "review").leftover = "/Volumes/main/partyfact/outbox/c1.zip";
    open(api, "review");
    expect((await screen.findByText(/may have left an older package/)).closest("[role=status]")!.textContent).toContain("/Volumes/main/partyfact/outbox/c1.zip");
  });

  it("follows a send from another tab", async () => {
    const api = createFakeApi("validations");
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    await act(async () => void (await api.validations.sendPackage("approved", (await api.validations.getPackage("approved")).manifest_sha256)));
    await sent();
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
  });

  it("is calm while the server has no package yet", async () => {
    const api = createFakeApi("validations");
    api.fake.world.validations.soon = true;
    open(api, "review");
    expect(await screen.findByText(/not ready yet/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("after a send", () => {
  const main = () => screen.getByRole("main");
  const desk = () => document.querySelector<HTMLElement>(".fp-val-desk")!;
  /** Where it is and whom to tell, and nothing that only a receipt could prove (#381). */
  const told = async () => {
    await sent();
    expect(desk().querySelector(".fp-val-desk-who")!.textContent).toBe("Your next step");
    expect(within(desk()).getByRole("button", { name: "Download the package" }).className).toContain("fp-next-action");
    expect(desk().textContent).not.toContain("/Volumes/"); // Databricks cannot open it (#515)
    expect(document.querySelectorAll(".fp-next-action, .fp-val-lava").length).toBe(1);
    expect(document.body.textContent).not.toMatch(/With Databricks now|Ready for Databricks|Waiting for Databricks/);
  };

  /** What the browser was given to save, and under which name. */
  const downloads = () => {
    const files: { name: string; file: Blob }[] = [];
    let last: Blob;
    vi.stubGlobal("URL", Object.assign(Object.create(URL), { createObjectURL: (b: Blob) => ((last = b), "blob:x"), revokeObjectURL: () => {} }));
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      if (this.href === "blob:x") files.push({ name: this.download, file: last });
    });
    return files;
  };
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
  const MESSAGE = { name: "A message to send with it" };

  it("downloads the file that was sent, and has its fingerprint in the message", async () => {
    const copied: string[] = [];
    vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { clipboard: { writeText: async (t: string) => void copied.push(t) } }));
    const files = downloads();
    const api = createFakeApi("validations");
    const { package_path, package_sha256 } = await api.validations.get("sent");
    open(api, "sent");
    await told();
    await press("Download the package");
    await waitFor(() => expect(files).toHaveLength(1));
    // A Blob of Node's fetch has text() and is not one for jsdom's FileReader; jsdom's own is the other way round
    const file = files[0].file;
    const text = "text" in file ? await file.text() : await new Promise((done) => {
      const reader = new FileReader();
      reader.onload = () => done(reader.result);
      reader.readAsText(file);
    });
    expect([files[0].name, text]).toEqual(["validation-package.zip", ZIP]);
    // The one Lava goes on to the message
    await waitFor(() => expect([...document.querySelectorAll(".fp-next-action")].map((b) => b.textContent)).toEqual(["Copy the message"]));
    await press("Copy the message");
    for (const part of ["Acme Classic", package_sha256!, "validation-package.zip", "shasum -a 256 validation-package.zip", "Get-FileHash validation-package.zip"]) expect(copied[0]).toContain(part);
    expect(copied[0]).not.toMatch(/\/Volumes|How would you like/);
    // What is copied is what was read
    expect(within(desk()).getByRole("group", MESSAGE).textContent).toBe(copied[0]);
    expect(await screen.findByText(/^Written to your outbox December 20, 2026/)).toBeTruthy();
    expect(within(main()).getAllByText(package_path!)).toHaveLength(1);
    expect(main().textContent).not.toMatch(/It was sent|What was sent/);
  });

  it.each([
    ["the server's words", { status: 409, body: { detail: { code: "package_altered", message: "Do not hand it over." } } }, "Do not hand it over."],
    ["a page that is no package", { status: 200, body: "Sign in" }, /reach PartyFact/],
  ])("saves nothing that is not the package: %s", async (_what, answer, words) => {
    const files = downloads();
    const api = createFakeApi("validations");
    open(api, "sent");
    await sent();
    api.fake.world.failures["GET /api/validations/sent/package/content"] = answer;
    await press("Download the package");
    expect((await within(desk()).findByRole("alert")).textContent).toMatch(words);
    expect(files).toEqual([]);
    expect(document.querySelector(".fp-next-action")!.textContent).toBe("Download the package"); // not on to the message
    delete api.fake.world.failures["GET /api/validations/sent/package/content"];
    await press("Download the package");
    await waitFor(() => expect(files).toHaveLength(1));
    expect(within(desk()).queryByRole("alert")).toBeNull();
  });

  const WAY_ON = /^You can also take it from your outbox yourself/;
  it.each<[string, unknown, RegExp, boolean]>([
    ["the proxy gave up", { status: 504, body: "Gateway Timeout" }, /did not get through.*try again in a few minutes/, true],
    ["the server's own reason", { status: 503, body: { detail: { code: "copy_not_stored", message: "Its disk may be full." } } }, /^Its disk may be full\.$/, true],
    ["too many at once", { status: 409, body: { detail: { code: "download_busy", message: "2 downloads are still running." } } }, /^2 downloads/, false],
    ["a changed file", { status: 409, body: { detail: { code: "package_altered", message: "Do not hand it over." } } }, /^Do not/, false],
  ])("names another way to the file only when the file is not at fault: %s", async (_what, answer, words, wayOn) => {
    const api = createFakeApi("validations");
    open(api, "sent");
    await sent();
    api.fake.world.failures["GET /api/validations/sent/package/content"] = answer as { status: number; body: unknown };
    await press("Download the package");
    expect((await within(desk()).findByRole("alert")).textContent).toMatch(words);
    expect(within(desk()).queryAllByText(WAY_ON)).toHaveLength(wayOn ? 1 : 0);
    // Where it sends the partner is on the page, with the path
    expect(within(screen.getByRole("region", { name: "What is in your package" })).getByText(/^\/Volumes\//)).toBeTruthy();
  });

  it("says that the line broke, and not that the page is out of reach", async () => {
    const api = createFakeApi("validations");
    const { fetch } = api.fake.transport;
    api.fake.transport.fetch = async (input, init) => {
      if (input.includes("/package/content")) throw new DOMException("too long", "TimeoutError");
      return fetch(input, init);
    };
    open(api, "sent");
    await sent();
    await press("Download the package");
    expect((await within(desk()).findByRole("alert")).textContent).toMatch(/did not get through/);
    expect(within(desk()).getByText(WAY_ON)).toBeTruthy();
  });

  it("says that half a file is not the package", async () => {
    const files = downloads();
    const api = createFakeApi("validations");
    const { fetch } = api.fake.transport;
    api.fake.transport.fetch = async (input, init) =>
      input.includes("/package/content") ? new Response("half", { headers: { "Content-Type": "application/zip", "Content-Length": "8" } }) : fetch(input, init);
    open(api, "sent");
    await sent();
    await press("Download the package");
    expect((await within(desk()).findByRole("alert")).textContent).toMatch(/stopped before its end/);
    expect(files).toEqual([]);
  });

  it("says the same right after the send, while the page cannot be read again", async () => {
    const api = createFakeApi("validations");
    open(api, "approved");
    await screen.findByRole("button", { name: "Hold to send" });
    api.fake.world.failures["GET /api/validations/approved"] = BAD_GATEWAY;
    await hold();
    await told();
  });

  it("offers no download without a fingerprint", async () => {
    const api = createFakeApi("validations");
    world(api, "sent").sent!.package_sha256 = null;
    open(api, "sent");
    await sent();
    expect(within(desk()).queryByRole("button", { name: "Download the package" })).toBeNull();
    expect(within(desk()).getByRole("group", MESSAGE).textContent).not.toMatch(/null|undefined|fingerprint/);
  });

  it("is one state on the list too, after what is still open", async () => {
    const api = createFakeApi("validations");
    const { unmount } = open(api, "");
    const row = async () => (await screen.findByRole("link", { name: "Acme Classic" })).closest("article")!;
    expect((await row()).textContent).toContain("In your outbox");
    expect((await row()).textContent).toContain(SENT);
    unmount();
    // Newest first, but an open one still comes before it
    const { list } = api.fake.world.validations;
    api.fake.world.validations.list = [world(api, "sent"), ...list.filter((v) => v.id === "prove")];
    const again = open(api, "");
    await screen.findByRole("link", { name: "Continue with Acme Pipeline" });
    again.unmount();
    api.fake.world.validations.list = [world(api, "sent")];
    open(api, "");
    await screen.findByRole("link", { name: "Continue with Acme Classic" });
    expect(screen.queryByText("Nothing needs you now")).toBeNull();
  });
});

it("leaves a send that was begun alone when the step after the approval arrives", async () => {
  const api = createFakeApi("validations");
  open(api, "review");
  const approve = await screen.findByRole<HTMLButtonElement>("button", { name: "Approve this package" });
  const { get } = api.validations;
  const held: (() => void)[] = [];
  vi.spyOn(api.validations, "get").mockImplementation((id) => new Promise((done, fail) => held.push(() => void get(id).then(done, fail))));
  approve.focus();
  await press("Approve this package");
  const button = await screen.findByRole("button", { name: "Hold to send" });
  await act(async () => button.focus());
  await press("Hold to send");
  await act(async () => held.splice(0).forEach((go) => go()));
  await screen.findByRole("heading", { level: 3, name: "Send the package you approved." });
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Confirm send" }));
});

describe("a new check", () => {
  it("says what stays and what goes before it starts, from the code and after sending", async () => {
    const api = createFakeApi("validations");
    open(api, "sent");
    await sent();
    await press("Check my latest code");
    const box = screen.getByRole("group", { name: "Start a new check" });
    expect(document.activeElement).toBe(within(box).getByRole("button", { name: "Cancel" }));
    expect(box.textContent).toMatch(/newest commit in acme\/reports.*told us in words stay, and so does what we already compared\. We look at your newest code again first\. Until that is done you cannot approve a package/);
    expect(count(api, "POST /api/validations/sent/cycles")).toBe(0);
    await act(async () => fireEvent.click(within(box).getByRole("button", { name: "Start a new check" })));
    await waitFor(() => expect(world(api, "sent")).toMatchObject({ cycle: 2, sentAt: null, commit: null }));
    await screen.findByRole("heading", { level: 3, name: "Your evidence is being compared with the checklist again before you can approve the package." });
    await act(async () => api.fake.advance(1000));
    // Nothing changed, so nothing is asked for again; and the words say which check they are from
    await screen.findByRole("heading", { level: 3, name: "Read exactly what will be sent, then approve it." });
    expect((await api.validations.get("sent")).items.flatMap((i) => i.evidence).filter((e) => e.source === "partner")).toMatchObject([{ from_check: 1 }]);
  });
});

it("compares everything again only when asked to, and says what that costs", async () => {
  const api = createFakeApi("validations");
  open(api, "sent");
  await sent();
  await press("Check my latest code");
  expect(screen.getByRole("group", { name: "Start a new check" }).textContent).toMatch(/also compares again what did not change\. It takes longer\. What was found before counts until it is compared again\./);
  await press("Check everything again");
  await waitFor(() => expect(world(api, "sent").cycle).toBe(2));
  // Nothing is taken away for it, and each answer is one of this check once it was asked again
  const from = () => [...new Set(Object.values(world(api, "sent").evidence).flat().filter((e) => e.source !== "partner" && e.source !== "repo").map((e) => e.from_check))];
  expect(from()).toEqual([1]);
  await act(async () => api.fake.advance(1000));
  expect(from()).toEqual([null]);
});

describe("a new check on the page that sent the last one", () => {
  const ID = "approved";
  /** The page says what the server says, and never that this check's package went out. */
  const agrees = async (api: FakeApi, code: string) => {
    const { next_step } = await api.validations.get(ID);
    expect(next_step.code).toBe(code);
    await waitFor(() => expect(document.querySelector(".fp-val-desk-title")!.textContent).toBe(next_step.text));
    expect(document.querySelector(".fp-val-desk-who")!.textContent).toBe("Your next step");
    expect(screen.queryByText(SENT)).toBeNull();
  };
  /** The checks of the new round are done, and nothing is missing. */
  const checked = (api: FakeApi, before: Pick<ReturnType<typeof world>, "evidence" | "commit">) =>
    act(async () => {
      Object.assign(world(api, ID), before);
      await api.validations.setExpectations(ID, "The second round.");
    });

  it.each(["at once", "slowly"])("follows the server to review and to send when reads answer %s", async (how) => {
    const api = createFakeApi("validations");
    if (how === "slowly") {
      const { get, getPackage } = api.validations;
      const late = <T,>(value: T) => new Promise<T>((done) => setTimeout(() => done(value), 60));
      vi.spyOn(api.validations, "get").mockImplementation((id) => get(id).then(late));
      vi.spyOn(api.validations, "getPackage").mockImplementation((id) => getPackage(id).then(late));
    }
    open(api, ID);
    await screen.findByRole("button", { name: "Hold to send" });
    await hold();
    await sent();
    await press(/^(Check my latest code|Start a new check)$/);
    await act(async () => fireEvent.click(within(screen.getByRole("group", { name: "Start a new check" })).getByRole("button", { name: "Start a new check" })));
    // What was compared came along, so there is a package as soon as the code was looked at again
    await screen.findByRole("heading", { level: 3, name: "Your evidence is being compared with the checklist again before you can approve the package." });
    await act(async () => api.fake.advance(1000));
    await screen.findByRole("button", { name: "Approve this package" });
    await agrees(api, "review_package");
    await press("Approve this package");
    await screen.findByRole("button", { name: "Hold to send" });
    await agrees(api, "send_package");
    await hold();
    await sent();
    expect(sends(api, ID)).toBe(2);
  });

  it("follows the server when this page never heard that the validation was sent", async () => {
    const api = createFakeApi("validations");
    const { evidence, commit } = world(api, ID);
    open(api, ID);
    await screen.findByRole("button", { name: "Hold to send" });
    api.fake.world.failures[`GET /api/validations/${ID}`] = BAD_GATEWAY;
    await hold();
    await sent();
    // Another tab starts the next check, and it is ready for review before this page can read again
    await act(async () => void (await api.validations.startNewCheck(ID)));
    await act(async () => api.fake.advance(1000));
    await checked(api, { evidence, commit });
    expect(screen.getByText("See what is in it")).toBeTruthy();
    delete api.fake.world.failures[`GET /api/validations/${ID}`];
    await press("Read it again");
    await screen.findByRole("button", { name: "Approve this package" });
    await agrees(api, "review_package");
    // It is this check's package, not a newer version of the one that went out
    expect(screen.queryByText(/Something changed/)).toBeNull();
    await press("Approve this package");
    await screen.findByRole("button", { name: "Hold to send" });
    await agrees(api, "send_package");
  });
});

describe("asking a colleague", () => {
  it("gives a message about the item, and keeps who supplied the answer", async () => {
    const written: string[] = [];
    vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { clipboard: { writeText: async (t: string) => void written.push(t) } }));
    const api = createFakeApi("validations");
    open(api, "prove");
    await openRow(/^SQL connections carry your User-Agent/);
    await press("Ask a colleague");
    await press("Copy the message");
    expect(written[0]).toContain("Acme Pipeline");
    expect(written[0]).toContain("SQL connections carry your User-Agent");
    expect(written[0]).toContain("https://isvpartners.databricks.com/");
    vi.unstubAllGlobals();
    screen.getByRole("button", { name: "Note who supplied it" }).focus();
    await press("Note who supplied it");
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "In your own words" }));
    fireEvent.change(screen.getByRole("textbox", { name: "In your own words" }), { target: { value: "The driver sets it." } });
    fireEvent.change(screen.getByRole("textbox", { name: /^Who supplied/ }), { target: { value: "Dana, platform team." } });
    await press("Save what you said");
    await waitFor(() => expect(world(api, "prove").evidence["connected.telemetry.sql"][0].words).toBe("The driver sets it.\n\nSupplied by Dana, platform team."));
    // Opened again, both are there to change
    await press("Show: You told us");
    await press(/^SQL connections carry your User-Agent/);
    await press("Tell us instead");
    expect((screen.getByRole("textbox", { name: /^Who supplied/ }) as HTMLInputElement).value).toBe("Dana, platform team");
  });

  it("keeps words and supplier apart, whatever the words are", () => {
    expect(splitSupplier(withSupplier("a", "Dana"))).toEqual({ words: "a", from: "Dana" });
    expect(splitSupplier("Supplied by us")).toEqual({ words: "Supplied by us", from: "" });
    expect(splitSupplier("a\n\nSupplied by b\nmore")).toEqual({ words: "a\n\nSupplied by b\nmore", from: "" });
  });
});

it("lists unread files, five at most and the number of the rest", async () => {
  const api = createFakeApi("validations");
  const [e] = world(api, "prove").evidence["connected.demo"];
  world(api, "prove").evidence["connected.telemetry.sql"] = [{ ...e, source: "repo", answer: "not_found", moments: [], not_read: Array.from({ length: 8 }, (_, i) => `src/f${i}.py`) }];
  open(api, "prove");
  await openRow(/^SQL connections carry your User-Agent/);
  expect(await screen.findByText("8 files could not be read:")).toBeTruthy();
  expect(screen.getByText("and 3 more")).toBeTruthy();
  expect(screen.queryByText("src/f5.py")).toBeNull();
});

it("goes back to the list from the brand, and to the open validation after the developer view", async () => {
  const api = createFakeApi("validations");
  api.fake.world.me.developer_mode = true;
  open(api, "prove");
  await screen.findByTestId("validation-page");
  expect(screen.getByRole("link", { name: "PartyFact" }).getAttribute("href")).toBe("#validations");
  await press("Developer");
  await waitFor(() => expect(window.location.hash).toBe("#home"));
  await press("Validation");
  await waitFor(() => expect(window.location.hash).toBe("#validations/prove"));
});
