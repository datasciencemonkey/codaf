import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ALLOWED_CATALOG_ACTIONS, isAllowedOpenUrl, type A2UIEnvelope } from "./a2ui/A2UISurface";

// Issue #106: the server-built Plan Coding hand-off. "File on GitHub ↗" opens a prefilled
// issues/new link, the canonical body is copyable, and "Sync issues into Attention Queue" runs
// the guarded sync route client-side (never the exempt /api/a2ui/event) and opens the queue.

const json = (body: unknown, status = 200): Promise<Response> =>
  Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    })
  );

const REPO = "datasciencemonkey/codaf";
const TITLE = "Add metrics endpoint";
const BODY = [
  "## Goal",
  "Expose Prometheus counters.",
  "",
  "## Acceptance Criteria",
  "- [ ] GET /metrics returns 200",
  "",
  "## Declared Paths",
  "`backend/codaf/api/metrics.py`",
  "",
  "Depends on: #10",
  "",
].join("\n");
const FILE_URL =
  `https://github.com/${REPO}/issues/new?title=${encodeURIComponent(TITLE)}` +
  `&body=${encodeURIComponent(BODY)}`;

const FACTORIES = [
  {
    factory_id: "f-plan",
    name: "Plan Factory",
    config_version: 1,
    config: { intent: "Ship metrics", repo: REPO, execution_target: "in_app" },
  },
  {
    factory_id: "f-other",
    name: "Other Factory",
    config_version: 1,
    config: { intent: "Other", repo: "datasciencemonkey/other", execution_target: "in_app" },
  },
];

const SYNCED_TICKET = {
  kind: "ticket_approval",
  id: "f-other#11",
  factory_id: "f-other",
  issue_number: 11,
  title: TITLE,
  est_usd: 2.5,
  body_hash: "hash-11",
  paths: ["backend/codaf/api/metrics.py"],
  depends_on: [10],
  issue_url: "https://github.com/datasciencemonkey/other/issues/11",
};

function planEnvelope(syncFactoryId: string): A2UIEnvelope {
  return {
    envelope_seq: 3,
    surface_id: "surf_plan",
    conversation_id: "conv_plan",
    message: {
      version: "1.0",
      updateComponents: {
        surfaceId: "surf_plan",
        components: [
          {
            id: "root",
            component: "Card",
            props: { title: "Plan: metrics" },
            children: [
              { id: "plan-md", component: "Markdown", props: { text: "One narrow ticket." } },
              {
                id: "final-narration-md",
                component: "Markdown",
                props: { text: "Review the tickets above, then file each one on GitHub." },
              },
              {
                id: "handoff-section",
                component: "Column",
                props: {},
                children: [
                  {
                    id: "handoff-intro",
                    component: "Markdown",
                    props: { text: "### Next step: file these tickets on GitHub" },
                  },
                  {
                    id: "handoff-ticket-1",
                    component: "Card",
                    props: { title: `1. ${TITLE}`, subtitle: "1 path · depends on #10" },
                    children: [
                      {
                        id: "handoff-actions-1",
                        component: "Row",
                        props: {},
                        children: [
                          {
                            id: "handoff-file-1",
                            component: "Button",
                            props: {
                              label: "File on GitHub ↗",
                              onClick: { "@call": "openUrl", url: FILE_URL },
                            },
                          },
                        ],
                      },
                      {
                        id: "handoff-body-1",
                        component: "CodeBlock",
                        props: { code: BODY, language: "markdown" },
                      },
                    ],
                  },
                  {
                    id: "handoff-sync-row",
                    component: "Row",
                    props: {},
                    children: [
                      {
                        id: "handoff-sync",
                        component: "Button",
                        props: {
                          label: "Sync issues into Attention Queue",
                          variant: "primary",
                          onClick: {
                            "@call": "invoke_codaf_action",
                            action: "sync_factory_issues",
                            payload: { factory_id: syncFactoryId },
                          },
                        },
                      },
                    ],
                  },
                ],
              },
            ],
          },
        ],
      },
    },
  };
}

let calls: { method: string; url: string }[];
let synced: boolean;
let github: Record<string, unknown>;
let syncFactoryId: string;

function installBackend() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ method, url });
      if (url === "/api/me") return json({ csrf_token: "csrf", dev_mode: true });
      if (url === "/api/auth/status") return json({ auth_state: "RUNNING" });
      if (url === "/api/github/auth/status") return json(github);
      if (url === "/api/factories") return json({ factories: FACTORIES });
      if (url === "/api/attention") return json({ items: synced ? [SYNCED_TICKET] : [] });
      if (url === "/api/a2ui/conversations") {
        return json({
          conversations: [
            { conversation_id: "conv_plan", factory_id: null, mode: "plan_coding", title: "Plan metrics" },
          ],
        });
      }
      if (url === "/api/a2ui/conversations/conv_plan") {
        return json({
          conversation_id: "conv_plan",
          mode: "plan_coding",
          turns: [
            {
              surface_id: "surf_plan",
              mode: "plan_coding",
              prompt: "Plan a metrics endpoint",
              envelope: planEnvelope(syncFactoryId),
            },
          ],
        });
      }
      if (method === "POST" && url.startsWith("/api/github/factories/")) {
        synced = true;
        const fid = decodeURIComponent(url.split("/")[4]);
        const repo = FACTORIES.find((f) => f.factory_id === fid)?.config.repo;
        return json({ repo, synced: 1, needs_approval: 1 });
      }
      return json({});
    })
  );
}

async function openPlanThread() {
  render(<App />);
  await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));
  fireEvent.click(screen.getByRole("button", { name: "Chat" }));
  fireEvent.click(
    await within(screen.getByTestId("history-rail")).findByRole("button", { name: /Plan metrics/ })
  );
  await screen.findByRole("button", { name: "File on GitHub ↗" });
}

const posts = () => calls.filter((c) => c.method === "POST").map((c) => c.url);
const banner = () => screen.getByTestId("action-banner");

describe("Plan Coding hand-off (#106)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    calls = [];
    synced = false;
    syncFactoryId = "f-other";
    github = { authenticated: true, login: "octocat", configured: true };
    installBackend();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
    window.history.replaceState(null, "", "#attention");
  });

  it("allows the sync action and prefilled GitHub issues/new links in the catalog", () => {
    expect(ALLOWED_CATALOG_ACTIONS.has("sync_factory_issues")).toBe(true);
    expect(isAllowedOpenUrl(FILE_URL, "ws.cloud.databricks.com")).toBe(true);
    expect(isAllowedOpenUrl(FILE_URL.replace("https:", "http:"), "ws.cloud.databricks.com")).toBe(
      false
    );
    expect(isAllowedOpenUrl(`https://evil.example/${REPO}/issues/new?title=x`, "ws")).toBe(false);
  });

  it("opens the prefilled issue and shows the canonical body ready to copy", async () => {
    const opened = vi.spyOn(window, "open").mockReturnValue(null);
    await openPlanThread();

    // Narration sits above the hand-off; the hand-off ends the card
    const card = document.querySelector(".codaf-thread")?.textContent ?? "";
    expect(card.indexOf("Review the tickets above")).toBeLessThan(card.indexOf("Next step"));
    expect(card.indexOf("Next step")).toBeLessThan(card.indexOf("Sync issues into Attention Queue"));

    const code = screen.getByTestId("a2ui-codeblock");
    expect(code.textContent).toContain("markdown");
    expect(code.querySelector("code")?.textContent).toBe(BODY);
    expect(within(code).getByRole("button", { name: "Copy" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "File on GitHub ↗" }));
    expect(opened).toHaveBeenCalledWith(FILE_URL, "_blank", "noopener,noreferrer");
    expect(posts()).toEqual([]);
  });

  it("syncs the plan's factory through the guarded route and opens the Attention Queue", async () => {
    await openPlanThread();
    fireEvent.click(screen.getByRole("button", { name: "Sync issues into Attention Queue" }));

    await waitFor(() =>
      expect(banner().textContent).toContain(
        "Synced 1 open issue from datasciencemonkey/other — 1 needs approval"
      )
    );
    expect(posts()).toEqual(["/api/github/factories/f-other/sync"]);
    expect(posts()).not.toContain("/api/a2ui/event");

    const queue = await screen.findByRole("region", { name: "Attention Queue" });
    await waitFor(() =>
      expect(
        within(queue).getByRole("tab", { name: /Tickets/ }).textContent?.replace("Tickets", "")
      ).toBe("1")
    );
    expect(queue.textContent).toContain(`f-other #11: ${TITLE}`);
  });

  it("falls back to the selected factory when the plan's factory is gone", async () => {
    syncFactoryId = "f-deleted";
    await openPlanThread();
    fireEvent.click(screen.getByRole("button", { name: "Sync issues into Attention Queue" }));
    await waitFor(() => expect(posts()).toEqual(["/api/github/factories/f-plan/sync"]));
  });

  it("shows the GitHub sign-in banner instead of calling sync when signed out", async () => {
    github = { authenticated: false, login: null, configured: true };
    await openPlanThread();
    fireEvent.click(screen.getByRole("button", { name: "Sync issues into Attention Queue" }));

    await waitFor(() =>
      expect(banner().textContent).toContain("Connect GitHub in Settings to sync issues")
    );
    expect(banner().className).toContain("is-err");
    expect(posts()).toEqual([]);
  });
});
