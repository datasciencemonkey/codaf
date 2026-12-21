import { afterEach, expect, it, vi } from "vitest";

// Floorplan spec §2.1, after S9 (#249): the bare URL opens the Floor. The owner opened the app on
// a phone and landed on the old Factories & Runs screen, which never showed a run's Omni session
// link; the Floor is now the only screen. Where each legacy hash lands: useFloorRoute.test.ts.

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", window.location.pathname);
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
});

it("opens the Floor on the bare URL, through the app's real entry", async () => {
  window.history.replaceState(null, "", window.location.pathname);
  // Every read stays in flight: the shell must not wait on the backend to draw
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
  document.body.innerHTML = '<div id="root"></div>';
  window.localStorage.setItem("codaf-theme", "dark");

  await import("./main");
  // The owner's theme is on the page before the Floor's chunk arrives: no light flash first
  expect(document.documentElement.dataset.theme).toBe("dark");

  // The Floor's chunk is a cold transform here: 1 s (the default) failed at load average 30+
  await vi.waitFor(() => expect(document.querySelector(".fp-shell")).not.toBeNull(), { timeout: 10_000 });
  expect(window.location.hash).toBe("#floor");
});
