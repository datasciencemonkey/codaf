import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "./App";
import type { AttentionItem } from "./components/AttentionQueue";

const GETTING_STARTED: AttentionItem = {
  kind: "getting_started",
  id: "getting_started",
  github_signed_in: false,
  summary: "No factories yet. Ask Genie about your data, plan a coding task, or register a factory.",
};

describe("first-run Get started card (#102)", () => {
  afterEach(() => {
    window.history.replaceState(null, "", "#");
    window.localStorage.clear();
  });

  it.each([
    ["Ask Genie", "#workspace", /^Chat$/],
    ["Register a factory", "#factories", /^Factories \(\d+\) & Live Runs/],
    ["Connect GitHub", "#settings", /^Settings$/],
  ])("follows %s to %s through the existing hash routing", async (link, hash, view) => {
    render(<App initialAttention={[GETTING_STARTED]} initialPreferences={[]} />);
    expect(screen.queryByText("All clear")).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: link }));
    expect(await screen.findByRole("heading", { level: 2, name: view })).toBeTruthy();
    expect(window.location.hash).toBe(hash);
  });
});
