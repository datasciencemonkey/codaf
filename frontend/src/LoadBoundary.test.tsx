import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LoadBoundary } from "./LoadBoundary";

// #249: every URL now waits on the Floor's chunk. A failed fetch (a network blip, a proxy or
// sign-in redirect) must say so and offer a reload, never leave a blank page.

function Broken(): never {
  throw new Error("Failed to fetch dynamically imported module: /assets/FloorRoot-x.js");
}

afterEach(() => vi.restoreAllMocks());

it("says PartyFact didn't load and offers a reload when the Floor's chunk fails", () => {
  vi.spyOn(console, "error").mockImplementation(() => {}); // React logs the caught error
  const reload = vi.fn();
  render(
    <LoadBoundary reload={reload}>
      <Broken />
    </LoadBoundary>
  );
  expect(screen.getByRole("alert").textContent).toContain("PartyFact didn't load.");
  fireEvent.click(screen.getByRole("button", { name: "Reload" }));
  expect(reload).toHaveBeenCalledOnce();
});
