/// <reference types="vite/client" />
import { StrictMode } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import mainSrc from "../main.tsx?raw";
import { saveLaunchDraft } from "./handoff";
import { Launch } from "./Launch";
import { Root } from "./Root";
import { createFakeSecureCodeClient } from "../api/fake/secureCode.fake";

// Design spec §5 routing, end to end through the real workstation component: the bare URL opens
// Home (O-1), #launch opens Launch, and every workstation hash opens the view it always did.

function go(hash: string) {
  window.history.replaceState(null, "", hash === "" ? window.location.pathname : hash);
}

function navigate(hash: string) {
  act(() => {
    go(hash);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
}

// Fixture mode (no live fetches): the same App main.tsx mounts, fed empty data
const workstation = <App initialAttention={[]} initialPreferences={[]} />;
const launch = <Launch client={createFakeSecureCodeClient()} />;

function pageOf(container: HTMLElement): string | null {
  return container.querySelector(".pf-page")?.getAttribute("data-page") ?? null;
}

describe("Root route switch", () => {
  afterEach(() => {
    go("");
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("is what main.tsx mounts", () => {
    expect(mainSrc).toContain('import { Root } from "./home/Root";');
    expect(mainSrc).toMatch(/<StrictMode>\s*<Root \/>\s*<\/StrictMode>/);
  });

  it("opens Home on the bare URL, outside the workstation shell", () => {
    go("");
    const { container } = render(<Root workstation={workstation} launch={launch} />);
    expect(pageOf(container)).toBe("home");
    expect(container.querySelector(".codaf-shell, .codaf-rail, .codaf-topbar")).toBeNull();
    // Home's stage draws the illustrative event, labelled as such (§3, §15)
    expect(screen.getByRole("img", { name: /^Illustrative run, synthetic data\./ })).toBeTruthy();
  });

  it("opens Home on #home and Launch on #launch", () => {
    go("#home");
    const home = render(<Root workstation={workstation} launch={launch} />);
    expect(pageOf(home.container)).toBe("home");
    home.unmount();
    go("#launch");
    const launchPage = render(<Root workstation={workstation} launch={launch} />);
    expect(pageOf(launchPage.container)).toBe("launch");
  });

  it.each([
    ["#attention", "Attention Queue"],
    ["#workspace", "Chat"],
    ["#factories", "Factories & Runs"],
    ["#terminal", "Browser Terminal"],
    ["#settings", "Settings"],
    ["#settings/preferences", "Settings"],
    ["#setup", "Settings"],
    ["#/factories", "Factories & Runs"],
    ["#bogus", "Attention Queue"],
  ])("keeps %s on the workstation's %s view", (hash, title) => {
    go(hash);
    const { container } = render(<Root workstation={workstation} launch={launch} />);
    expect(pageOf(container)).toBeNull();
    expect(container.querySelector(".codaf-topbar-title")?.textContent).toBe(title);
  });

  it("follows hash changes between Home, Launch and the workstation", () => {
    go("");
    const { container } = render(<Root workstation={workstation} launch={launch} />);
    expect(pageOf(container)).toBe("home");

    navigate("#run"); // an in-page section link stays on Home
    expect(pageOf(container)).toBe("home");

    navigate("#launch");
    expect(pageOf(container)).toBe("launch");

    navigate("#workspace"); // "Open workstation"
    expect(pageOf(container)).toBeNull();
    expect(container.querySelector(".codaf-topbar-title")?.textContent).toBe("Chat");

    navigate("#home"); // the workstation's product name links back
    expect(pageOf(container)).toBe("home");
  });

  it("mounts the Floor preview on #floor beside the untouched workstation (Floorplan D7)", () => {
    go("#floor");
    const floor = <main data-testid="floor-stub" />;
    const { container } = render(<Root workstation={workstation} launch={launch} floor={floor} />);
    expect(screen.getByTestId("floor-stub")).toBeTruthy();
    expect(container.querySelector(".codaf-shell")).toBeNull();

    navigate("#workspace");
    expect(screen.queryByTestId("floor-stub")).toBeNull();
    expect(container.querySelector(".codaf-topbar-title")?.textContent).toBe("Chat");
  });

  it("keeps the theme the owner picked on Home when the workstation opens", () => {
    go("");
    window.localStorage.setItem("codaf-theme", "light");
    const { container } = render(<Root workstation={workstation} launch={launch} />);
    act(() => screen.getByTestId("theme-toggle").click());
    expect(document.documentElement.dataset.theme).toBe("dark");
    navigate("#attention");
    expect(container.querySelector(".codaf-shell")).toBeTruthy();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeTruthy();
  });
});

describe("Launch → Chat hand-off across the remount (design spec §7.4)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    go("");
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("lands in workstation Chat with the turn sent once, through the existing submit path", async () => {
    const json = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    const turns: { mode: string; prompt: string; conversation_id: string | null }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/me") return Promise.resolve(json({ csrf_token: "csrf-150", dev_mode: true }));
        if (url === "/api/a2ui/turn" && init?.method === "POST") {
          turns.push(JSON.parse(String(init.body)));
          return Promise.resolve(
            json({ status: "accepted", conversation_id: "conv_l", surface_id: "s_l", stream_url: "/s" }, 202)
          );
        }
        return Promise.resolve(json({}));
      })
    );
    // The last thread the owner had open: a launched request must not land in it
    window.localStorage.setItem("codaf-active-conversation", "conv_old");
    saveLaunchDraft({ text: "Validate github.com/acme/connector", track: "connected_isv" });
    go("#launch");
    // StrictMode, as main.tsx mounts it: double initializers and effects must not double-send
    const { container, unmount } = render(
      <StrictMode>
        <Root launch={launch} />
      </StrictMode>
    );
    const vertex = await screen.findByRole("button", { name: "Launch the agent" });
    fireEvent.click(vertex);

    // Launch unmounted, a fresh workstation mounted on Chat, and the turn went out once
    await waitFor(() => expect(turns).toHaveLength(1));
    expect(container.querySelector(".pf-page")).toBeNull();
    expect(container.querySelector(".codaf-topbar-title")?.textContent).toBe("Chat");
    expect(turns[0]).toMatchObject({
      mode: "plan_coding",
      prompt: "Track: Connected ISV\nValidate github.com/acme/connector",
      conversation_id: null,
    });
    expect(window.location.hash).toBe("#workspace");

    // A later visit to the workstation (or a reload) never sends it again
    unmount();
    render(<Root launch={launch} />);
    await screen.findByText("Chat", { selector: ".codaf-topbar-title" });
    await new Promise((r) => setTimeout(r, 30));
    expect(turns).toHaveLength(1);
  });

  it("keeps the request in the composer when the turn is not accepted", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const reply = (body: unknown, status = 200) =>
          new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
        if (url === "/api/me") return Promise.resolve(reply({ csrf_token: "csrf-150", dev_mode: true }));
        if (url === "/api/a2ui/turn" && init?.method === "POST") {
          return Promise.resolve(reply({ detail: "Orchestrator unavailable" }, 503));
        }
        return Promise.resolve(reply({}));
      })
    );
    saveLaunchDraft({ text: "Validate my share", track: "delta_sharing" });
    go("#launch");
    render(<Root launch={launch} />);
    fireEvent.click(await screen.findByRole("button", { name: "Launch the agent" }));
    const composer = (await screen.findByLabelText("Unified PartyFact Prompt")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("Track: Delta Sharing\nValidate my share"));
  });
});
