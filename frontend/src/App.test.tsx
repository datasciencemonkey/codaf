import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "./App";

describe("CoDAF Control Plane SPA", () => {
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

    // Explicit mode toggle in A2UI Workspace
    fireEvent.click(screen.getByRole("button", { name: "A2UI Workspace" }));
    fireEvent.click(screen.getByRole("button", { name: /Plan Coding Task/i }));
    fireEvent.change(screen.getByLabelText("Unified CoDAF Prompt"), {
      target: { value: "Build Gate Check #6" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(screen.getByTestId("a2ui-surface")).toBeTruthy();

    // Preferences panel shows verbatim injected text + raw human signal before confirmation
    fireEvent.click(screen.getByRole("button", { name: "Preferences" }));
    expect(screen.getByTestId("pref-verbatim").textContent).toBe("Prefer strict pytest TDD");
    expect(screen.getByTestId("pref-raw-signal").textContent).toBe("always do red green refactor");

    // Theme toggle switches data-theme between light and dark
    const toggle = screen.getByTestId("theme-toggle");
    expect(document.documentElement.dataset.theme).toBe("light");
    fireEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("dark");
    fireEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("light");

    // Cmd/Ctrl+K opens Command Palette and jumps to Setup & Auth
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.getByTestId("command-palette")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Filter commands"), { target: { value: "Setup" } });
    fireEvent.keyDown(screen.getByLabelText("Filter commands"), { key: "Enter" });
    expect(screen.getByTestId("setup-checklist")).toBeTruthy();
  });
});
