import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { RestartNotice } from "./RestartNotice";

// #336: once a write is refused even with a fresh CSRF token, the page says why in plain words
// and offers the one way out. Http's own recovery is pinned in api/http.test.ts.

describe("RestartNotice", () => {
  it("stays away until a write is refused after its retry, then offers a reload in plain words", async () => {
    const api = createFakeApi("runsInFlight");
    const reload = vi.fn();
    render(
      <ApiProvider api={api}>
        <RestartNotice reload={reload} />
      </ApiProvider>
    );
    expect(screen.queryByRole("alert")).toBeNull();

    // Refused even after /api/me's fresh token: the page's session is from before a restart
    api.fake.world.failures["PUT /api/agent/builtin-skills"] = { status: 403, body: { detail: "Missing or invalid X-CoDAF-CSRF token" } };
    await act(() => api.http.write("PUT", "/api/agent/builtin-skills", "fake-csrf", { enabled: true }));

    // The alert is the sentence; the button is beside it, not read out as part of it
    expect(screen.getByRole("alert").textContent).toBe("PartyFact restarted. Reload the page to continue.");
    expect(document.body.textContent).not.toMatch(/csrf/i);
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(reload).toHaveBeenCalledOnce();
  });
});
