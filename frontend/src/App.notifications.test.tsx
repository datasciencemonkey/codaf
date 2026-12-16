import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "./App";
import type { AttentionItem } from "./components/AttentionQueue";

// Issue #113: a truthful urgent count, and opt-in desktop notifications for new urgent work.

const GETTING_STARTED: AttentionItem = {
  kind: "getting_started",
  id: "getting_started",
  github_signed_in: false,
  summary: "No factories yet. Ask Genie about your data, plan a coding task, or register a factory.",
};

const question: AttentionItem = {
  kind: "awaiting_input",
  id: "run-a",
  run_id: "run-a",
  factory_id: "codaf-demo",
  issue_number: 7,
  question: "Should run-a retry the readiness probe?",
};

function attentionBadge(): string {
  const nav = screen.getByRole("button", { name: /Attention Queue/ });
  return nav.querySelector(".codaf-nav-count")?.textContent ?? "";
}

describe("urgent attention count (#113)", () => {
  afterEach(() => {
    window.history.replaceState(null, "", "#");
    window.localStorage.clear();
    document.title = "";
  });

  it("shows 0 and the plain tab title on a brand-new workstation with only the Get started card", () => {
    render(<App initialAttention={[GETTING_STARTED]} initialPreferences={[]} />);
    expect(screen.getByText("Get started")).toBeTruthy();
    expect(attentionBadge()).toBe("0");
    expect(document.title).toBe("CoDAF — CoDA Factory");
  });

  it("still counts real work that waits on the owner alongside the Get started card", () => {
    render(<App initialAttention={[GETTING_STARTED, question]} initialPreferences={[]} />);
    expect(attentionBadge()).toBe("1");
    expect(document.title).toBe("(1) CoDAF — CoDA Factory");
  });
});
