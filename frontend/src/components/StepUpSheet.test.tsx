import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StepUpSheet } from "./StepUpSheet";

describe("StepUpSheet action label (#97)", () => {
  it("shows the exact action being authorized in its own wrap-safe line", () => {
    const label =
      "Approve & launch ticket codaf-demo-with-a-really-long-factory-identifier #95 ($4.50, 3 paths)";
    render(<StepUpSheet state={{ status: "waiting", actionLabel: label }} onDismiss={() => {}} />);
    const action = screen.getByTestId("stepup-action-label");
    expect(action.textContent).toBe(label);
    expect(action.className).toContain("codaf-stepup-action");
    expect(screen.getByTestId("stepup-sheet").textContent).not.toContain("privileged action");
  });

  it("keeps the action visible when the passkey prompt was cancelled", () => {
    render(
      <StepUpSheet
        state={{ status: "cancelled", actionLabel: "Retry run run_abc", message: "Cancelled" }}
        onDismiss={() => {}}
      />
    );
    expect(screen.getByTestId("stepup-action-label").textContent).toBe("Retry run run_abc");
    expect(screen.getByTestId("stepup-sheet").textContent).toContain("Cancelled");
  });
});
