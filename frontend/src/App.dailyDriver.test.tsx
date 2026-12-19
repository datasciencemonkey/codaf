import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { A2UIComponentNode, A2UIEnvelope } from "./a2ui/A2UISurface";
import { CommandPalette, type PaletteCommand } from "./components/CommandPalette";

// Issue #108: runs above the fold, a collapsible "Register a factory" form, and a ⌘K palette
// that does daily-driver work (new threads, GitHub sync, reopening History threads).

type Handler = (init?: RequestInit) => Response | Promise<Response>;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const factory = (factory_id: string, name: string, repo: string) => ({
  factory_id,
  name,
  config_version: 1,
  config: { intent: `Ship ${name}`, repo, execution_target: "in_app" },
});

const DEMO = factory("codaf-demo", "CoDAF Demo Factory", "datasciencemonkey/codaf");
const LAKEBASE = factory("lakebase", "Lakebase Factory", "datasciencemonkey/lakebase");

const RUN = {
  run_id: "run-1",
  factory_id: "codaf-demo",
  issue_number: 7,
  attempt: 1,
  target: "in_app",
  state: "running",
  title: "Show the Lakebase CU ceiling",
};

const card = (surface: string, conv: string, components: A2UIComponentNode[]): A2UIEnvelope => ({
  envelope_seq: 1,
  surface_id: surface,
  conversation_id: conv,
  message: { version: "1.0", updateComponents: { surfaceId: surface, components } },
});

const textTurn = (surface: string, conv: string, mode: string, text: string) => ({
  surface_id: surface,
  mode,
  prompt: `prompt for ${surface}`,
  envelope: card(surface, conv, [{ id: "m", component: "Text", props: { text } }]),
});

const conversation = (id: string, title: string, mode = "ask_genie") => ({
  conversation_id: id,
  factory_id: null,
  mode,
  title,
  updated_at: null,
});

interface Setup {
  factories?: () => unknown[];
  runs?: unknown[];
  github?: Record<string, unknown>;
  conversations?: unknown[];
  routes?: Record<string, Handler>;
}

function stubBackend({
  factories = () => [DEMO, LAKEBASE],
  runs = [RUN],
  github = {},
  conversations = [],
  routes = {},
}: Setup = {}) {
  const calls: { method: string; url: string; body?: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ method, url, body: typeof init?.body === "string" ? init.body : undefined });
      const custom = routes[`${method} ${url}`];
      if (custom) return Promise.resolve().then(() => custom(init));
      if (url === "/api/me") return Promise.resolve(json({ csrf_token: "csrf", dev_mode: true }));
      if (url === "/api/auth/status") return Promise.resolve(json({ auth_state: "RUNNING" }));
      if (url === "/api/github/auth/status") {
        return Promise.resolve(
          json({ authenticated: true, login: "octocat", configured: true, ...github })
        );
      }
      if (url === "/api/factories") return Promise.resolve(json({ factories: factories() }));
      if (url === "/api/runs") return Promise.resolve(json({ runs }));
      if (url === "/api/a2ui/conversations") return Promise.resolve(json({ conversations }));
      return Promise.resolve(json({}));
    })
  );
  return calls;
}

async function renderLive(hash = "#attention") {
  window.history.replaceState(null, "", hash);
  render(<App />);
  await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));
}

const section = () => screen.getByRole("region", { name: "Factories and Live Runs" });
const registerToggle = () => screen.getByRole("button", { name: "+ Register a factory" });
const composer = () => screen.getByLabelText("Unified PartyFact Prompt") as HTMLTextAreaElement;
const banner = () => screen.getByTestId("action-banner").textContent ?? "";

function openPalette(query: string) {
  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  const filter = screen.getByLabelText("Filter commands");
  fireEvent.change(filter, { target: { value: query } });
  return filter;
}

/** Option labels without their group badge, in palette order. */
const optionLabels = () =>
  screen
    .getAllByRole("option")
    .map((o) => o.querySelector(".codaf-palette-text")?.textContent ?? "");

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.history.replaceState(null, "", "#attention");
});

describe("Factories & Runs puts runs first and tucks the register form away (#108)", () => {
  it("renders runs directly under the section header, ahead of the factory cards", async () => {
    stubBackend();
    await renderLive("#factories");
    await screen.findByTestId("run-run-1");

    const head = section().querySelector(".codaf-section-head")!;
    const runsPanel = screen.getByTestId("runs-panel");
    expect(head.nextElementSibling).toBe(runsPanel);
    const firstFactory = screen.getByTestId("factory-codaf-demo");
    expect(runsPanel.compareDocumentPosition(firstFactory) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING
    );
    expect(screen.getByRole("heading", { level: 3, name: "Factories" })).toBeTruthy();
  });

  it("collapses Register a factory behind a header disclosure once a factory exists", async () => {
    stubBackend();
    await renderLive("#factories");
    await screen.findByTestId("factory-codaf-demo");

    expect(screen.queryByTestId("create-factory-form")).toBeNull();
    const toggle = registerToggle();
    expect(section().querySelector(".codaf-section-head")!.contains(toggle)).toBe(true);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(toggle);
    const form = screen.getByTestId("create-factory-form");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(form.id).toBe(toggle.getAttribute("aria-controls"));
    expect(screen.getByLabelText("Factory ID")).toBeTruthy();

    fireEvent.click(toggle);
    expect(screen.queryByTestId("create-factory-form")).toBeNull();
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("keeps the form open with no toggle on first run (zero factories)", async () => {
    stubBackend({ factories: () => [], runs: [] });
    await renderLive("#factories");
    await waitFor(() => expect(screen.getByTestId("create-factory-form")).toBeTruthy());
    expect(screen.queryByRole("button", { name: "+ Register a factory" })).toBeNull();
    expect(screen.getByLabelText("Factory ID")).toBeTruthy();
  });

  it("tucks the form away again once the new factory is created", async () => {
    let created = false;
    const calls = stubBackend({
      factories: () => (created ? [DEMO, LAKEBASE] : [DEMO]),
      routes: {
        "POST /api/factories": () => {
          created = true;
          return json({ factory_id: "lakebase" });
        },
      },
    });
    await renderLive("#factories");
    await screen.findByTestId("factory-codaf-demo");

    fireEvent.click(registerToggle());
    fireEvent.change(screen.getByLabelText("Factory ID"), { target: { value: "lakebase" } });
    fireEvent.change(screen.getByLabelText("Factory Name"), { target: { value: "Lakebase Factory" } });
    fireEvent.change(screen.getByLabelText("Factory Repo"), {
      target: { value: "datasciencemonkey/lakebase" },
    });
    fireEvent.change(screen.getByLabelText("Factory Intent"), { target: { value: "Autoscale" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Factory" }));

    await screen.findByTestId("factory-lakebase");
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/factories")).toBe(true);
    expect(screen.queryByTestId("create-factory-form")).toBeNull();
    expect(registerToggle().getAttribute("aria-expanded")).toBe("false");
  });

  it("opens the form when a Chat card asks to create a factory (open_factory_form)", async () => {
    window.localStorage.setItem("codaf-active-conversation", "conv_nofac");
    stubBackend({
      routes: {
        "GET /api/a2ui/conversations/conv_nofac": () =>
          json({
            conversation_id: "conv_nofac",
            mode: "plan_coding",
            turns: [
              {
                surface_id: "surf_nofac",
                mode: "plan_coding",
                prompt: "plan it",
                envelope: card("surf_nofac", "conv_nofac", [
                  {
                    id: "cta",
                    component: "Button",
                    props: {
                      label: "Connect Repository / Create Factory",
                      onClick: {
                        "@call": "invoke_codaf_action",
                        action: "open_factory_form",
                        payload: {},
                      },
                    },
                  },
                ]),
              },
            ],
          }),
      },
    });
    await renderLive("#workspace");
    fireEvent.click(await screen.findByRole("button", { name: "Connect Repository / Create Factory" }));

    expect(await screen.findByTestId("create-factory-form")).toBeTruthy();
    expect(window.location.hash).toBe("#factories");
    expect(registerToggle().getAttribute("aria-expanded")).toBe("true");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Factory ID")));
  });
});

describe("⌘K palette runs daily-driver actions (#108)", () => {
  it("'genie' + Enter starts a fresh Ask Genie thread with the composer focused", async () => {
    window.localStorage.setItem("codaf-active-conversation", "conv_a");
    stubBackend({
      conversations: [conversation("conv_a", "Thread A", "plan_coding")],
      routes: {
        "GET /api/a2ui/conversations/conv_a": () =>
          json({
            conversation_id: "conv_a",
            mode: "plan_coding",
            turns: [textTurn("surf_a", "conv_a", "plan_coding", "Plan A answer")],
          }),
      },
    });
    await renderLive("#workspace");
    await screen.findByText("Plan A answer");
    expect(screen.getByRole("button", { name: "Plan Coding Task" }).getAttribute("aria-pressed")).toBe(
      "true"
    );
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "Control Plane Views" })).getByRole("button", {
        name: /Attention Queue/,
      })
    );

    const filter = openPalette("genie");
    expect(optionLabels()[0]).toBe("New Ask Genie thread");
    fireEvent.keyDown(filter, { key: "Enter" });

    expect(screen.getByRole("heading", { level: 2, name: "Chat" })).toBeTruthy();
    expect(screen.queryByText("Plan A answer")).toBeNull();
    expect(screen.getByText("Start a conversation")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Ask Genie (Non-Code)" }).getAttribute("aria-pressed")
    ).toBe("true");
    await waitFor(() => expect(document.activeElement).toBe(composer()));
  });

  it("'plan coding' + Enter starts a fresh Plan Coding thread with the composer focused", async () => {
    stubBackend();
    await renderLive();

    const filter = openPalette("plan coding");
    expect(optionLabels()).toEqual(["New Plan Coding thread"]);
    fireEvent.keyDown(filter, { key: "Enter" });

    expect(screen.getByRole("heading", { level: 2, name: "Chat" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Plan Coding Task" }).getAttribute("aria-pressed")).toBe(
      "true"
    );
    await waitFor(() => expect(document.activeElement).toBe(composer()));
  });

  it("lists the 10 most recent History threads and opens the chosen one in Chat", async () => {
    const convs = Array.from({ length: 12 }, (_, i) =>
      conversation(`conv_${String(i).padStart(2, "0")}`, `Lakebase thread ${String(i).padStart(2, "0")}`)
    );
    const calls = stubBackend({
      conversations: convs,
      routes: {
        "GET /api/a2ui/conversations/conv_00": () =>
          json({
            conversation_id: "conv_00",
            mode: "plan_coding",
            turns: [textTurn("surf_00", "conv_00", "plan_coding", "Newest thread answer")],
          }),
      },
    });
    await renderLive();

    const filter = openPalette("Open thread");
    const labels = optionLabels();
    expect(labels).toHaveLength(10);
    expect(labels[0]).toBe("Open thread: Lakebase thread 00");
    expect(labels[9]).toBe("Open thread: Lakebase thread 09");
    expect(
      within(screen.getAllByRole("option")[0]).getByText("Thread", { selector: ".codaf-palette-group" })
    ).toBeTruthy();
    fireEvent.keyDown(filter, { key: "Enter" });

    expect(screen.getByRole("heading", { level: 2, name: "Chat" })).toBeTruthy();
    expect(await screen.findByText("Newest thread answer")).toBeTruthy();
    expect(calls.some((c) => c.url === "/api/a2ui/conversations/conv_00")).toBe(true);
    expect(screen.getByRole("button", { name: "Plan Coding Task" }).getAttribute("aria-pressed")).toBe(
      "true"
    );
  });

  it("syncs a factory's GitHub issues from the palette when GitHub is signed in", async () => {
    const calls = stubBackend({
      factories: () => [DEMO, LAKEBASE, factory("unnamed-fac", "", "datasciencemonkey/unnamed")],
      routes: {
        "POST /api/github/factories/codaf-demo/sync": () =>
          json({ repo: "datasciencemonkey/codaf", synced: 2, needs_approval: 2 }),
      },
    });
    await renderLive();

    const filter = openPalette("Sync");
    expect(optionLabels()).toEqual([
      "Sync GitHub Issues: CoDAF Demo Factory",
      "Sync GitHub Issues: Lakebase Factory",
      "Sync GitHub Issues: unnamed-fac",
    ]);
    fireEvent.keyDown(filter, { key: "Enter" });

    await waitFor(() =>
      expect(banner()).toBe("Synced 2 open issues from datasciencemonkey/codaf — 2 need approval")
    );
    expect(
      calls.filter((c) => c.method === "POST" && c.url.endsWith("/sync")).map((c) => c.url)
    ).toEqual(["/api/github/factories/codaf-demo/sync"]);
  });

  it.each([
    [{ authenticated: false, configured: true }, "Connect GitHub in Settings to sync issues"],
    [
      { authenticated: false, configured: false },
      "GitHub sign-in is not configured yet — see Settings to set it up",
    ],
  ])("explains a blocked palette sync (%o) and opens Settings", async (github, reason) => {
    const calls = stubBackend({ github });
    await renderLive("#factories");
    await screen.findByTestId("factory-codaf-demo");
    // The palette gives the same reason as the Factory card's disabled Sync button
    expect(screen.getAllByText(reason).length).toBeGreaterThan(0);

    const filter = openPalette("Sync");
    expect(optionLabels()[0]).toBe("Sync GitHub Issues: CoDAF Demo Factory");
    expect(screen.getAllByRole("option")[0].querySelector(".codaf-palette-hint")?.textContent).toBeTruthy();
    fireEvent.keyDown(filter, { key: "Enter" });

    expect(banner()).toBe(reason);
    expect(screen.getByTestId("action-banner").className).toContain("is-err");
    expect(screen.getByRole("heading", { level: 2, name: "Settings" })).toBeTruthy();
    expect(screen.getByTestId("setup-checklist")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/sync"))).toBe(false);
  });

  it("still lands 'factory' + Enter on the Factory jump, never on a Sync action", async () => {
    const calls = stubBackend();
    await renderLive();

    const filter = openPalette("factory");
    const options = screen.getAllByRole("option");
    expect(options[0].querySelector(".codaf-palette-group")?.textContent).toBe("Factory");
    fireEvent.keyDown(filter, { key: "Enter" });

    expect(screen.getByRole("heading", { level: 2, name: /^Factories \(2\) & Live Runs/ })).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("re-selects the first match on every keystroke, wherever the pointer rests", async () => {
    // Real Chrome (the CUJ) re-fires mouseenter on whichever row opens under a resting pointer.
    // That row's index used to survive typing, so Enter ran a later match, or nothing at all.
    stubBackend();
    await renderLive();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.mouseEnter(screen.getAllByRole("option")[1]);

    const filter = screen.getByLabelText("Filter commands");
    fireEvent.change(filter, { target: { value: "thread" } });
    expect(optionLabels()).toEqual(["New Ask Genie thread", "New Plan Coding thread"]);
    expect(screen.getAllByRole("option")[0].getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(filter, { key: "Enter" });

    expect(
      screen.getByRole("button", { name: "Ask Genie (Non-Code)" }).getAttribute("aria-pressed")
    ).toBe("true");
  });
});

describe("CommandPalette keeps the selected row in view (#108)", () => {
  const commands = (n: number): PaletteCommand[] =>
    Array.from({ length: n }, (_, i) => ({
      id: `c${i}`,
      group: "Thread",
      label: `Open thread: Thread ${i}`,
      run: () => {},
    }));

  afterEach(() => {
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it("scrolls on keyboard moves but not when a live refresh hands it new commands", () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    const { rerender } = render(<CommandPalette open onClose={() => {}} commands={commands(30)} />);
    const filter = screen.getByLabelText("Filter commands");

    fireEvent.keyDown(filter, { key: "ArrowUp" });
    expect(scrollIntoView.mock.contexts.at(-1)).toBe(screen.getAllByRole("option")[29]);
    expect(scrollIntoView).toHaveBeenLastCalledWith({ block: "nearest" });

    // The app rebuilds its command list on every poll; that must not yank a hand-scrolled list
    scrollIntoView.mockClear();
    rerender(<CommandPalette open onClose={() => {}} commands={commands(30)} />);
    expect(scrollIntoView).not.toHaveBeenCalled();
  });
});
