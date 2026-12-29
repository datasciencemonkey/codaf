import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

it("still fails for what never comes, with its name, and before the test's own time is over", async () => {
  render(<p>Here</p>);
  const began = performance.now();
  await expect(screen.findByRole("button", { name: "Never there" })).rejects.toThrow(/Unable to find role="button" and name "Never there"/);
  expect(performance.now() - began).toBeGreaterThan(2900);
});
