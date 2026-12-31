import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import type { RecordingPlan, RecordingScript } from "../api/validations";
import { ApiError } from "../api/views";
import { FloorShell } from "../floor/FloorShell";
import { FRAMEWORK, FRAMEWORK_PAGE, reviewedAgainst, REVIEWS_PAGE } from "./framework";
import { ACCEPT } from "./InterviewCard";
import { howMuch, IN_DIAGRAM, LATER, NOT_TRUSTED, planText, READ_MS } from "./PlanView";
import { ON_ITS_WAY_MS } from "./UnseenList";
import { EXPORT } from "./uploads";

// The partner's demo script in the upload step (#568): only what applies, and never in the way of the upload.

const copied = vi.fn(async () => {});
beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem("pf-view", "validation");
  vi.stubGlobal("navigator", Object.assign(Object.create(window.navigator), { clipboard: { writeText: copied } }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  copied.mockClear();
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

const show = (api: FakeApi, id: string) => {
  window.history.replaceState(null, "", `#validations/${id}`);
  return render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
};
type Stored = FakeApi["fake"]["world"]["validations"]["list"][number];
const open = (id: string, change: (v: Stored) => void = () => {}, api = createFakeApi("validations")) => {
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  change(v);
  return { api, v, ...show(api, id) };
};
const desk = () => within(document.querySelector<HTMLElement>(".fp-val-desk")!);
const deskIn = async () => (await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ }), desk());
const press = async (name: string | RegExp) => {
  const found = await screen.findByRole("button", { name });
  await act(async () => void fireEvent.click(found));
};
const settle = (ms = 0) => act(async () => new Promise((done) => setTimeout(done, ms)));
const again = () => act(async () => void window.dispatchEvent(new Event("focus")));
const uploadWorks = () => expect(desk().getByRole<HTMLButtonElement>("button", { name: "Choose a recording" }).disabled).toBe(false);
const at = "2026-12-29T10:00:00Z";
/** All questions of the type, with these as a yes. */
const answered = (...yes: string[]) => (v: Stored) => {
  for (const f of ["has_users", "runs_unattended", "has_connector_list", "touches_data", "writes_data", "stages_files", "uses_lakebase", "uses_iceberg", "uses_genie", "uses_genie_one", "is_agent", "is_guardrail", "is_bi", "uses_metric_views", "is_transform", "is_reverse_etl", "is_orchestrator", "is_data_security", "is_data_privacy", "uses_sql", "uses_api", "uses_jdbc", "is_embedded", "runs_python", "is_catalog", "is_observability"])
    v.facts[f] = { value: yes.includes(f), reason: null, at };
  v.plan = { number: 1, before: null, type: false };
};
const RECORD = /^Record this/;
const NEW = /^New plan:/;

const line = (item_id: string, text: string, over: object = {}) => ({ item_id, text, page: `https://example.com/${item_id}`, must: true, proof: [], ...over });
const PLAN: RecordingScript = {
  number: 2, made_on: "2026-12-29", seconds: 450, whole: line("w", "Show it all."), tip: "Use a table with few rows.",
  parts: [
    { title: "Connect it", seconds: 90, lines: [line("a", "Show the setup."), line("b", "Show a person signing out.", { must: false }), line("c", "Show the list.")] },
    { title: "Use it", seconds: 180, lines: [line("d", "Show a table.")] },
    { title: "The rest", seconds: 180, lines: [line("e", "Show the end.")] },
  ],
  elsewhere: [line("f", "Your User-Agent", { proof: ["repo", "log"] }), line("g", "Written guides", { proof: ["document"] }), line("h", "Bulk loads", { proof: ["repo", "log"] })],
  not_clear: [{ fact_id: "stages_files", when: "If it stages files", lines: [line("i", "Show where they go.")] }], more_open: 0, more_must: 0,
};
const gives = (api: FakeApi, answer: Partial<RecordingScript>, over: Partial<RecordingPlan> = {}) =>
  vi.spyOn(api.validations, "getRecordingPlan").mockResolvedValue({ plan: { ...PLAN, ...answer }, full_checklist: false, changed: null, ...over });

describe("the script on the page", () => {
  it("says how much to record, each part with its time, its sentences and their pages, and then what is not in it", async () => {
    const api = createFakeApi("validations");
    gives(api, {});
    open("record", undefined, api);
    expect((await (await deskIn()).findByRole("heading", { name: RECORD })).textContent).toBe("Record this: 3 clips, about 8 minutes");
    expect(desk().getByText("Plan 2, 29 December 2026")).toBeTruthy();
    const plan = document.querySelector<HTMLElement>(".fp-val-plan")!;
    // Below the box for the recording, for whoever has one already
    expect(document.querySelector(".fp-val-upload")!.compareDocumentPosition(plan)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect([...plan.querySelectorAll(".fp-val-plan-parts summary")].map((s) => s.textContent)).toEqual(["Connect it 1 min 30 sec", "Use it 3 min", "The rest 3 min"]);
    const [setup] = plan.querySelectorAll<HTMLDetailsElement>(".fp-val-plan-parts details");
    expect(setup.open).toBe(true);
    const links = within(setup).getAllByRole<HTMLAnchorElement>("link");
    expect(links.map((a) => [a.getAttribute("href"), a.target])).toEqual(["a", "b", "c"].map((id) => [`https://example.com/${id}`, "_blank"]));
    expect(links[0].textContent).toBe("PWAF page for “Show the setup.” (opens in a new tab)");
    expect(within(setup).getAllByRole("listitem").map((li) => li.textContent!.includes("Good to have."))).toEqual([false, true, false]);
    // The agent's own words stand apart from the app's (AGENTS.md invariant 9)
    expect(desk().getByText("Use a table with few rows.").closest(".fp-val-said")!.textContent).toBe("Use a table with few rows.Tip from the agent");
    const apart = desk().getByText("Not visible in a video: 3 things").closest("details")!;
    expect(apart.open).toBe(false);
    expect(apart.textContent).toContain(`${LATER}With your code or your logsYour User-AgentBulk loadsWith a documentWritten guides`);
    expect(desk().getByText("Not clear yet:").parentElement!.textContent).toContain("If it stages filesShow where they go.");
    expect([...plan.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Say what it does", "Copy the plan", "See the full checklist"]);
  });

  it("never puts what the architecture diagram shows under what is not needed", async () => {
    const api = createFakeApi("validations");
    gives(api, { elsewhere: [
      line("x", "The diagram shows every required element", { proof: ["diagram"] }),
      line("y", "A clear deployment model", { proof: ["diagram", "document"] }),
      line("g", "Written guides", { proof: ["document"] }),
    ] });
    open("record", undefined, api);
    await (await deskIn()).findByRole("heading", { name: RECORD });
    const apart = desk().getByText("Not visible in a video: 3 things").closest("details")!;
    expect(apart.textContent).toBe(`Not visible in a video: 3 things${IN_DIAGRAM}In your diagramThe diagram shows every required elementA clear deployment model${LATER}With a documentWritten guides`);
    await press("Copy the plan");
    expect(String(copied.mock.calls.at(-1)?.at(0))).toContain([
      "Not visible in a video.", IN_DIAGRAM, "- In your diagram: The diagram shows every required element; A clear deployment model", LATER, "- With a document: Written guides", "",
    ].join("\n"));
  });

  it("says that more is open, with the must-haves that wait, and leads to the card", async () => {
    const { v } = open("record");
    v.facts = {};
    await (await deskIn()).findByRole("heading", { name: RECORD });
    const more = desk().getByText(/^This is not everything yet\. \d+ questions about your product have no answer, and \d+ must-haves depend on them\.$/);
    expect(desk().getByText(/^The first 3 of \d+ questions\. If the answer is yes, record this too\.$/)).toBeTruthy();
    expect(desk().getAllByRole("button", { name: "Say what it does" })).toHaveLength(1);
    fireEvent.click(within(more.parentElement!).getByRole("button", { name: "Say what it does" }));
    expect(await screen.findAllByRole("checkbox")).toHaveLength(25);
  });

  it("copies all of it as plain text, with the plan's number and day in the first line", async () => {
    const api = createFakeApi("validations");
    gives(api, {});
    open("record", undefined, api);
    await press("Copy the plan");
    expect(String(copied.mock.calls.at(-1)?.at(0))).toBe([
      "Plan 2, 29 December 2026: what to record for Acme Scribe", "",
      "Show it all.", "3 clips, about 8 minutes.", "Each clip: mp4, mov or webm, up to 24 MB. All clips together: up to 15 minutes.", EXPORT, "",
      "1. Connect it (1 min 30 sec)", "- Show the setup.", "  https://example.com/a", "- Show a person signing out. (Good to have.)", "  https://example.com/b", "- Show the list.", "  https://example.com/c", "",
      "2. Use it (3 min)", "- Show a table.", "  https://example.com/d", "",
      "3. The rest (3 min)", "- Show the end.", "  https://example.com/e", "",
      "Tip from the agent: Use a table with few rows.", "",
      "Not visible in a video.", LATER, "- With your code or your logs: Your User-Agent; Bulk loads", "- With a document: Written guides", "",
      "Not clear yet", "If it stages files:", "- Show where they go.", "  https://example.com/i",
    ].join("\n"));
  });

  it("has words for a plan without a number, for one of each, and for what is open beside the three", () => {
    const text = planText({ ...PLAN, number: null, more_open: 2, more_must: 1 }, "Sync", null);
    expect(text.split("\n")[0]).toBe("Plan of 29 December 2026: what to record for Sync");
    expect(text).toContain("\nThis is not everything yet. 3 questions about your product have no answer, and 2 must-haves depend on them.\n");
    expect(howMuch({ ...PLAN, parts: PLAN.parts.slice(0, 1), seconds: 30 })).toBe("1 clip, about 1 minute");
    const none = [{ ...PLAN.not_clear[0], lines: [line("i", "Show it.", { must: false })] }];
    expect(planText({ ...PLAN, not_clear: none, more_open: 1 }, "Sync", null)).toContain("2 questions about your product have no answer.\n");
  });

  it("folds the parts on a phone, with the titles and times in sight", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q === "(max-width: 640px)", media: q, addEventListener() {}, removeEventListener() {} }));
    open("record");
    await (await deskIn()).findByRole("heading", { name: RECORD });
    const folds = [...document.querySelectorAll<HTMLDetailsElement>(".fp-val-plan-fold")];
    expect(folds.length).toBeGreaterThan(1);
    expect(folds.some((f) => f.open)).toBe(false);
    expect(desk().getByRole("heading", { name: "Connect it to Databricks" }).closest("summary")!.textContent).toMatch(/ \d (min|sec)/);
  });

  it("has nothing of the general guidance any more, and the limits stay at the box", async () => {
    open("record", answered("has_users", "touches_data"));
    await (await deskIn()).findByRole("heading", { name: RECORD });
    const text = document.querySelector(".fp-val-desk")!.textContent!;
    expect(text).not.toMatch(/Only if your product does this|For every partner type|Use it the way a customer would|What to record|Not clear yet|not everything yet/);
    expect(document.querySelector(".fp-val-upload")!.textContent).toContain(EXPORT);
    expect(document.querySelector(".fp-val-upload")!.textContent).toContain("up to 24 MB each.All your clips together may be 15 minutes long.");
    // Code and logs are named in one place, and right there it says that they are not needed
    desk().getByText(/^Not visible in a video:/).closest("details")!.remove();
    expect(document.querySelector(".fp-val-desk")!.textContent).not.toMatch(/your (code|logs)/);
  });

  it("goes to the full checklist and back, with one way to it on the page", async () => {
    open("record");
    await (await deskIn()).findByRole("heading", { name: RECORD });
    expect(screen.getAllByRole("button", { name: "See the full checklist" })).toHaveLength(1);
    await press("See the full checklist");
    const hide = await screen.findByRole("button", { name: "Hide the full checklist" });
    expect(document.activeElement).toBe(hide);
    expect(desk().getByRole("button", { name: "Go to the full checklist" })).toBeTruthy();
    await act(async () => void fireEvent.click(hide));
    expect(hide.isConnected).toBe(true); // the focus is on it
  });
});

describe("before there is a script", () => {
  it("leads to the card while nothing is accepted, and says nothing of a fault", async () => {
    const { api } = open("upload");
    await (await deskIn()).findByText("Say what your product does, and this page tells you what to record.");
    uploadWorks();
    expect(document.querySelector(".fp-val-basis")!.textContent).toContain("Each partner type has a checklist here.");
    expect(screen.queryByText(NOT_TRUSTED)).toBeNull();
    expect(api.fake.requests.filter((r) => r.includes("recording-plan"))).toEqual([]);
    await press("Say what it does");
    const type = await screen.findByRole("radio", { name: /^Connected product/ });
    expect((document.activeElement as HTMLElement).textContent).toBe("Acme Loader, by Acme");
    await act(async () => void fireEvent.click(type));
    await screen.findByRole("checkbox", { name: "Use Lakebase" });
    await press("Show the summary");
    await screen.findByRole("button", { name: ACCEPT });
    await settle(ON_ITS_WAY_MS + 50);
    await press(ACCEPT);
    await (await deskIn()).findByRole("heading", { name: RECORD });
    expect(desk().getByText("Plan 1, 29 December 2026")).toBeTruthy();
    expect(desk().queryByText(NEW)).toBeNull(); // the first one is no other plan
    await waitFor(() => expect(document.activeElement?.id).toBe("val-next"));
  });

  it("takes the same answer from the server for a validation with a type", async () => {
    const api = createFakeApi("validations");
    vi.spyOn(api.validations, "getRecordingPlan").mockResolvedValue({ plan: null, full_checklist: false, changed: null });
    open("record", undefined, api);
    await (await deskIn()).findByRole("button", { name: "Say what it does" });
    expect(screen.queryByText(NOT_TRUSTED)).toBeNull();
    expect(screen.getAllByRole("button", { name: "See the full checklist" })).toHaveLength(1);
  });

  it("opens the full checklist in place of a script that cannot be trusted", async () => {
    open("record", (v) => void (v.planFault = true));
    expect((await (await deskIn()).findByText(NOT_TRUSTED)).textContent).toBe("We could not make a plan that we trust. This is everything that counts.");
    uploadWorks();
    expect(await screen.findByRole("region", { name: "Your checklist" })).toBeTruthy();
    expect(document.activeElement).toBe(document.body); // it opens by itself, so it moves nobody
    await press("Go to the full checklist");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Hide the full checklist" }));
    await press("Hide the full checklist");
    await again();
    expect(screen.queryByRole("region", { name: "Your checklist" })).toBeNull();
  });

  it("keeps the upload in reach while the script is slow and after it failed, and tries again by itself", async () => {
    const api = createFakeApi("validations");
    const real = api.validations.getRecordingPlan;
    let fail = (_: unknown) => {};
    const get = vi.spyOn(api.validations, "getRecordingPlan").mockImplementationOnce(() => new Promise((_, no) => (fail = no)));
    open("record", undefined, api);
    await (await deskIn()).findByText("Getting your demo script…");
    uploadWorks();
    await act(async () => fail(new ApiError(503, "Down.")));
    await (await deskIn()).findByText("We could not get your demo script. You can upload a recording without it.");
    uploadWorks();
    expect(screen.queryByRole("alert")).toBeNull();
    get.mockRejectedValueOnce(new ApiError(503, "Down.")).mockImplementation(real);
    await press("Try again");
    expect(desk().queryByRole("heading", { name: RECORD })).toBeNull();
    await again();
    await (await deskIn()).findByRole("heading", { name: RECORD });
  });
});

describe("after a changed answer", () => {
  const change = async (api: FakeApi, v: Stored, fact: string, value: boolean) => {
    await act(async () => void (await api.validations.setFact(v.id, fact, value, "No.")));
    await again();
  };

  it("never shows the script of older answers, reads once for each set of them, and says what changed", async () => {
    const { api, v } = open("record", answered("has_users"));
    await (await deskIn()).findByRole("heading", { name: RECORD });
    const reads = () => api.fake.requests.filter((r) => r.includes("recording-plan")).length;
    await again();
    await again();
    expect(reads()).toBe(1);
    let go = () => {};
    const real = api.validations.getRecordingPlan;
    vi.spyOn(api.validations, "getRecordingPlan").mockImplementationOnce(async (id) => {
      await new Promise<void>((done) => (go = done));
      return real(id);
    });
    await change(api, v, "uses_genie", true);
    await (await deskIn()).findByText("Getting your demo script…");
    expect(desk().queryByRole("heading", { name: RECORD })).toBeNull();
    await act(async () => go());
    const news = await (await deskIn()).findByText("New plan: you said that it does show answers from Genie. Part 2 is new.");
    expect(news.compareDocumentPosition(desk().getByRole("heading", { name: RECORD }))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(desk().getByRole("heading", { name: "Genie and agents" })).toBeTruthy();
    expect(desk().getByText("Plan 2, 29 December 2026")).toBeTruthy();
  });

  it("says it until it was in sight for a moment, not again on the next visit, and anew for the next plan", async () => {
    const { api, v } = open("record", answered("has_users"));
    await (await deskIn()).findByRole("heading", { name: RECORD });
    await change(api, v, "uses_genie", true);
    await (await deskIn()).findByText(NEW);
    cleanup(); // gone before it could be read
    show(api, "record");
    await (await deskIn()).findByText(NEW);
    await settle(READ_MS + 50);
    expect(desk().getByText(NEW)).toBeTruthy(); // it does not go while they look at it
    expect(JSON.stringify(Object.entries(window.localStorage))).not.toMatch(/genie/i); // a number, and no words
    cleanup();
    show(api, "record");
    await (await deskIn()).findByRole("heading", { name: RECORD });
    expect(desk().queryByText(NEW)).toBeNull();
    await change(api, v, "is_guardrail", true);
    await (await deskIn()).findByText(/^New plan: you said that it does act as a guardrail/);
  });

  it("does not count as read behind another window or out of sight", async () => {
    let tell = (_: boolean) => {};
    vi.stubGlobal("IntersectionObserver", class {
      constructor(back: (e: { isIntersecting: boolean }[]) => void) { tell = (isIntersecting) => back([{ isIntersecting }]); }
      observe() {}
      disconnect() {}
    });
    const seen = () => window.localStorage.getItem("pf-plan-seen:record");
    const { api, v } = open("record", answered("has_users"));
    await (await deskIn()).findByRole("heading", { name: RECORD });
    await change(api, v, "uses_genie", true);
    await (await deskIn()).findByText(NEW);
    vi.useFakeTimers();
    const later = () => act(async () => void vi.advanceTimersByTime(READ_MS + 50));
    act(() => tell(false));
    await later();
    expect(seen()).toBeNull();
    const sight = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    act(() => tell(true));
    await later();
    expect(seen()).toBeNull();
    sight.mockRestore();
    act(() => void document.dispatchEvent(new Event("visibilitychange")));
    await later();
    expect(seen()).toBe("2");
  });
});

describe("once a demo is there", () => {
  it("folds the script away, and keeps the news of a new one in sight", async () => {
    const { api, v } = open("diagram", (v) => { v.track = "connected_isv"; answered("has_users")(v); });
    const fold = (await screen.findByText("Your demo script")).closest("details")!;
    expect(fold.open).toBe(false);
    expect(within(fold).getByText("You do not have to record again what your demo shows already.")).toBeTruthy();
    expect(document.querySelector(".fp-val-desk .fp-val-plan, .fp-val-basis")).toBeNull();
    await act(async () => void (await api.validations.setFact(v.id, "uses_genie", true)));
    await again();
    expect((await screen.findByText(NEW)).closest("details")).toBeNull();
  });

  it("says that it could not be read, and leaves it out after a send", async () => {
    const api = createFakeApi("validations");
    vi.spyOn(api.validations, "getRecordingPlan").mockRejectedValue(new ApiError(503, "Down."));
    const { unmount } = open("diagram", (v) => void (v.track = "connected_isv"), api);
    await screen.findByText(/^We could not get your demo script/);
    unmount();
    const sent = open("sent");
    await press(/^Show/);
    expect(screen.queryByText("Your demo script")).toBeNull();
    expect(sent.api.fake.requests.filter((r) => r.includes("recording-plan"))).toEqual([]);
  });
});

describe("what the review is based on", () => {
  it("is told with its page, under the name", async () => {
    open("record");
    const link = await screen.findByRole("link", { name: new RegExp(`^${FRAMEWORK.replace(/[()]/g, "\\$&")}`) });
    expect(link.getAttribute("href")).toBe(FRAMEWORK_PAGE);
    expect(link.closest("p")!.textContent!.replace(" (opens in a new tab)", "")).toBe(reviewedAgainst("connected_isv"));
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect((await (await deskIn()).findByRole("button", { name: "Choose a recording" })).className).toContain("fp-next-action");
  });

  it("links the page about the reviews too, for a type that the framework's own page does not name", async () => {
    open("record", (v) => void (v.track = "mcpm"));
    expect((await screen.findByRole("link", { name: /^How Databricks reviews MCP servers/ })).getAttribute("href")).toBe(REVIEWS_PAGE);
  });
});
