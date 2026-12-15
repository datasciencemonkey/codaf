import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App, upsertStreamedTurn } from "./App";
import type { A2UIEnvelope } from "./a2ui/A2UISurface";

describe("CoDAF Control Plane SPA", () => {
  afterEach(() => {
    window.localStorage.clear();
  });

  it("renders shell heading, status bar, and plain-text Untrusted Agent Question banner", () => {
    const { container } = render(
      <App
        initialAttention={[
          {
            kind: "awaiting_input",
            id: "run-42",
            question: "<script>alert(1)</script> [click me](https://evil.example)",
          },
        ]}
        initialPreferences={[
          {
            pref_id: "p1",
            scope: "factory",
            factory_id: "f1",
            pref_key: "style",
            value_text: "Prefer strict pytest TDD",
            raw_signal: "always do red green refactor",
            status: "quarantined",
            source_type: "human_prefer",
          },
        ]}
      />
    );

    expect(screen.getByRole("heading", { name: /CoDAF/i })).toBeTruthy();
    expect(screen.getByText(/Control Plane Shell/i)).toBeTruthy();

    // Untrusted Agent Question rendered strictly as plain text with zero HTML/links!
    expect(screen.getByTestId("untrusted-agent-banner")).toBeTruthy();
    expect(screen.getByTestId("agent-question-text").textContent).toContain("<script>alert(1)</script>");
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("a")).toBeNull();

    // Explicit mode toggle in Chat (renamed from A2UI Workspace) + History rail + safe New Thread
    fireEvent.click(screen.getByRole("button", { name: "Chat" }));
    expect(screen.getByTestId("history-rail")).toBeTruthy();
    const newThreadBtn = screen.getByTestId("new-thread-btn") as HTMLButtonElement;
    expect(newThreadBtn.closest('[role="radiogroup"]')).toBeNull();
    expect(newThreadBtn.disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /Plan Coding Task/i }));
    fireEvent.change(screen.getByLabelText("Unified CoDAF Prompt"), {
      target: { value: "Build Gate Check #6" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(screen.getByTestId("a2ui-surface")).toBeTruthy();
    expect(newThreadBtn.disabled).toBe(false);

    // Factories button has no hardcoded "(WebAuthn)" when passkey is off (C2)
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/i }));
    expect(screen.getByRole("button", { name: "Create Factory" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Create Factory \(WebAuthn\)/i })).toBeNull();

    // Merged Settings tab hosts both Connections & Auth and Learned Preferences (D4)
    fireEvent.click(screen.getByRole("button", { name: /Settings/i }));
    expect(screen.getByTestId("setup-checklist")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Learned Preferences/i }));
    expect(screen.getByTestId("pref-verbatim").textContent).toBe("Prefer strict pytest TDD");
    expect(screen.getByTestId("pref-raw-signal").textContent).toBe("always do red green refactor");

    // Sidebar collapse & theme toggle live inside the sidebar rail itself (D6)
    const rail = container.querySelector(".codaf-rail")!;
    const toggle = screen.getByTestId("theme-toggle");
    expect(rail.contains(toggle)).toBe(true);
    expect(rail.contains(screen.getByTestId("sidebar-toggle"))).toBe(true);
    expect(document.documentElement.dataset.theme).toBe("light");
    fireEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("dark");
    fireEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("light");

    // Cmd/Ctrl+K opens Command Palette and jumps to Setup & Auth inside Settings
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.getByTestId("command-palette")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Filter commands"), { target: { value: "Setup" } });
    fireEvent.keyDown(screen.getByLabelText("Filter commands"), { key: "Enter" });
    expect(screen.getByTestId("setup-checklist")).toBeTruthy();
  });

  it("mounts the factory topology strip and tracks worker pause without a motion runtime", () => {
    const { container } = render(<App initialAttention={[]} initialPreferences={[]} />);

    // jsdom has neither WebGL2 nor matchMedia: the SVG rendering stands in and nothing animates
    const strip = screen.getByTestId("factory-topology");
    expect(strip.dataset.renderer).toBe("svg");
    expect(strip.dataset.flow).toBe("live");
    expect(container.querySelector("canvas")).toBeNull();
    expect(container.querySelector(".codaf-nav")?.hasAttribute("data-indicator")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Pause Worker" }));
    expect(screen.getByTestId("status-bar").textContent).toContain("Worker: PAUSED");
    expect(strip.dataset.flow).toBe("paused");
    expect(screen.getByTestId("fabric-node-hub").textContent).toBe("Control PlaneWorker paused");

    // Typing "factory" + Enter must keep landing on a Factory entry, so no built-in command
    // (including the topology toggle) may match that word
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.change(screen.getByLabelText("Filter commands"), { target: { value: "factory" } });
    expect(screen.queryAllByRole("option")).toHaveLength(0);
    fireEvent.keyDown(screen.getByLabelText("Filter commands"), { key: "Escape" });
    expect(screen.queryByTestId("command-palette")).toBeNull();

    // Command Palette closes in the same tick (no exit tween here) and can fold the strip away
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect((screen.getByLabelText("Filter commands") as HTMLInputElement).value).toBe("");
    fireEvent.change(screen.getByLabelText("Filter commands"), { target: { value: "Topology" } });
    fireEvent.keyDown(screen.getByLabelText("Filter commands"), { key: "Enter" });
    expect(screen.queryByTestId("command-palette")).toBeNull();
    expect(screen.getByTestId("factory-topology-summary").textContent).toContain("Worker paused");
    expect(window.localStorage.getItem("codaf-fabric")).toBe("collapsed");

    fireEvent.click(screen.getByRole("button", { name: "Show factory topology" }));
    expect(screen.getByTestId("fabric-node-hub")).toBeTruthy();
    expect(window.localStorage.getItem("codaf-fabric")).toBe("expanded");

    // Sidebar collapses via topbar button and expands via Ctrl+B
    const shell = container.querySelector(".codaf-shell")!;
    expect(shell.classList.contains("is-rail-collapsed")).toBe(false);
    fireEvent.click(screen.getByTestId("sidebar-toggle"));
    expect(shell.classList.contains("is-rail-collapsed")).toBe(true);
    expect(window.localStorage.getItem("codaf-sidebar-collapsed")).toBe("true");
    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(shell.classList.contains("is-rail-collapsed")).toBe(false);
    expect(window.localStorage.getItem("codaf-sidebar-collapsed")).toBe("false");
  });

  it("morphs streamed A2UI envelopes with the same surface_id in place instead of duplicating bubbles", () => {
    const mkEnv = (seq: number, text: string): A2UIEnvelope => ({
      envelope_seq: seq,
      surface_id: "surf_live_1",
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: "surf_live_1",
          components: [{ id: "m", component: "Markdown", props: { text } }],
        },
      },
    });
    let turns = upsertStreamedTurn([], mkEnv(1, "Step 1…"), "plan_coding", "Add alerts");
    turns = upsertStreamedTurn(turns, mkEnv(2, "Step 2…"), "plan_coding", "Add alerts");
    turns = upsertStreamedTurn(turns, mkEnv(3, "Final plan"), "plan_coding", "Add alerts");
    // Out-of-order older frame is ignored
    turns = upsertStreamedTurn(turns, mkEnv(2, "Stale"), "plan_coding", "Add alerts");

    expect(turns).toHaveLength(1);
    expect(turns[0].envelope.envelope_seq).toBe(3);
  });
});
