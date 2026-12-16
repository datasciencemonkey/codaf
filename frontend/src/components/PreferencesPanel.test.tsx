import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PreferencesPanel, type PreferenceItem } from "./PreferencesPanel";

// Issue #114: preference cards speak plain English (scope, status and source badges) instead of
// raw enum brackets like `[factory quarantined human_prefer]`.

const pref = (over: Partial<PreferenceItem>): PreferenceItem => ({
  pref_id: "p1",
  scope: "factory",
  factory_id: "codaf-demo",
  pref_key: "test_harness",
  value_text: "Always verify against real pgserver Postgres 16.2",
  raw_signal: "no sqlite shims please",
  status: "quarantined",
  source_type: "human_prefer",
  ...over,
});

const card = (prefId: string) => {
  const el = document.querySelector(`[data-pref-id="${prefId}"]`);
  if (!(el instanceof HTMLElement)) throw new Error(`No card for ${prefId}`);
  return el;
};
const badge = (prefId: string, kind: "scope" | "status" | "source") =>
  within(card(prefId)).getByTestId(`pref-${kind}`);

describe("PreferencesPanel human-readable cards (#114)", () => {
  it("labels scope, status and source in plain English with semantic tones", () => {
    render(
      <PreferencesPanel
        preferences={[
          pref({ pref_id: "q", status: "quarantined", source_type: "human_prefer" }),
          pref({
            pref_id: "g",
            scope: "global",
            factory_id: null,
            status: "active",
            source_type: "auto_distilled",
          }),
          pref({ pref_id: "s", status: "superseded", source_type: "pr_review" }),
        ]}
      />
    );

    expect(badge("q", "status").textContent).toBe("Pending review");
    expect(badge("q", "status").className).toBe("codaf-pill is-warn");
    expect(badge("q", "scope").textContent).toBe("Factory: codaf-demo");
    expect(badge("q", "source").textContent).toBe("From your chat");

    expect(badge("g", "status").textContent).toBe("Active");
    expect(badge("g", "status").className).toBe("codaf-pill is-ok");
    expect(badge("g", "scope").textContent).toBe("Global");
    expect(badge("g", "source").textContent).toBe("Learned automatically");

    expect(badge("s", "status").textContent).toBe("Superseded");
    expect(badge("s", "status").className).toBe("codaf-pill");
    expect(badge("s", "source").textContent).toBe("From PR review");
  });

  it("maps every source the backend writes and formats unknown ones cleanly", () => {
    const sources: Array<[string, string]> = [
      ["human_prefer", "From your chat"],
      ["auto_distilled", "Learned automatically"],
      ["owner_turn_distilled", "Learned automatically"],
      ["review", "From PR review"],
      ["pr_review", "From PR review"],
      ["llm_suggested", "Suggested in chat"],
      ["custom_import_job", "Custom import job"],
    ];
    render(
      <PreferencesPanel
        preferences={sources.map(([source_type], i) =>
          pref({ pref_id: `src-${i}`, pref_key: `k${i}`, source_type })
        )}
      />
    );

    sources.forEach(([, label], i) => expect(badge(`src-${i}`, "source").textContent).toBe(label));
  });

  it("never shows raw enum brackets or snake_case source ids", () => {
    const { container } = render(
      <PreferencesPanel
        preferences={[
          pref({ pref_id: "q" }),
          pref({ pref_id: "a", status: "active", source_type: "auto_distilled" }),
          pref({ pref_id: "g", scope: "global", factory_id: null, status: "active" }),
        ]}
      />
    );

    const text = container.textContent ?? "";
    expect(text).not.toMatch(/\[(factory|global)\b/);
    for (const raw of ["human_prefer", "auto_distilled", "quarantined human", "active human"]) {
      expect(text).not.toContain(raw);
    }
  });

  it("titles the scope badge with the full factory id so a long one can ellipsize", () => {
    const longId = "lakebase-autoscaling-deploy-factory-with-a-very-long-identifier";
    render(<PreferencesPanel preferences={[pref({ pref_id: "q", factory_id: longId })]} />);

    expect(badge("q", "scope").textContent).toBe(`Factory: ${longId}`);
    expect(badge("q", "scope").getAttribute("title")).toBe(`Factory: ${longId}`);
  });

  it("keeps Confirm, Promote, Reject and Delete wired to the right preference", () => {
    const onConfirm = vi.fn();
    const onPromoteGlobal = vi.fn();
    const onDelete = vi.fn();
    render(
      <PreferencesPanel
        preferences={[
          pref({ pref_id: "q" }),
          pref({ pref_id: "af", status: "active" }),
          pref({ pref_id: "ag", scope: "global", factory_id: null, status: "active" }),
        ]}
        onConfirm={onConfirm}
        onPromoteGlobal={onPromoteGlobal}
        onDelete={onDelete}
      />
    );

    fireEvent.click(within(card("q")).getByRole("button", { name: "Confirm & Activate" }));
    fireEvent.click(within(card("q")).getByRole("button", { name: "Reject" }));
    fireEvent.click(within(card("af")).getByRole("button", { name: "Promote to Global" }));
    fireEvent.click(within(card("ag")).getByRole("button", { name: "Delete" }));
    expect(onConfirm).toHaveBeenCalledWith("q");
    expect(onPromoteGlobal).toHaveBeenCalledWith("af");
    expect(onDelete.mock.calls).toEqual([["q"], ["ag"]]);
    // A global preference cannot be promoted again
    expect(within(card("ag")).queryByRole("button", { name: /Promote to Global/ })).toBeNull();
  });

  it("appends the Touch ID suffix only when a real passkey step-up will run", () => {
    const prefs = [pref({ pref_id: "q" }), pref({ pref_id: "af", status: "active" })];
    const { rerender } = render(<PreferencesPanel preferences={prefs} showTouchIdBadge />);
    expect(screen.getByRole("button", { name: "Confirm & Activate (Touch ID)" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Promote to Global (Touch ID)" })).toBeTruthy();

    rerender(<PreferencesPanel preferences={prefs} />);
    expect(screen.queryByRole("button", { name: /Touch ID/ })).toBeNull();
  });

  it("renders the verbatim value and raw signal strictly as text, never HTML", () => {
    const { container } = render(
      <PreferencesPanel
        preferences={[
          pref({
            pref_id: "x",
            pref_key: "<b>key</b>",
            value_text: '<img src=x onerror="window.__xss=1">',
            raw_signal: "<script>window.__xss=1</script> [phish](https://evil.example)",
          }),
        ]}
      />
    );

    expect(screen.getByTestId("pref-verbatim").textContent).toBe(
      '<img src=x onerror="window.__xss=1">'
    );
    expect(screen.getByTestId("pref-raw-signal").textContent).toBe(
      "<script>window.__xss=1</script> [phish](https://evil.example)"
    );
    expect(container.querySelector("img, script, a, b")).toBeNull();
  });

  it("marks the key and values as wrap-anywhere text so long ones stay inside the card", () => {
    render(<PreferencesPanel preferences={[pref({ pref_id: "q" })]} />);

    expect(within(card("q")).getByText("test_harness").className).toBe("codaf-pref-key");
    expect(screen.getByTestId("pref-verbatim").className).toBe("codaf-pref-value");
    expect(screen.getByTestId("pref-raw-signal").className).toBe("codaf-pref-signal");
  });

  it("keeps the empty state when nothing has been learned yet", () => {
    render(<PreferencesPanel preferences={[]} />);
    expect(screen.getByText("No preferences recorded yet")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Learned Preferences (0)" })).toBeTruthy();
  });
});
