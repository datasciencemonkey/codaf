import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TerminalView } from "./TerminalView";

describe("TerminalView", () => {
  it("renders SSH deep-link command and opens additional tabs", () => {
    render(
      <TerminalView
        initialTabs={[{ session_id: "term_1", ssh_command: "databricks sandbox ssh codaf-run1" }]}
      />
    );
    expect(screen.getByText(/databricks sandbox ssh codaf-run1/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /New Terminal Tab/i }));
    expect(screen.getByRole("tab", { name: "term_2" })).toBeTruthy();
  });
});
