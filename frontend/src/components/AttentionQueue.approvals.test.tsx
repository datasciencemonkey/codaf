import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AttentionQueue, type AttentionItem } from "./AttentionQueue";

const blocked: AttentionItem = {
  kind: "awaiting_input",
  id: "run_a",
  run_id: "run_a",
  factory_id: "f-191",
  issue_number: 7,
  question: "PartyFact's guard blocked 2 call(s)",
  approvals: [
    {
      request_id: 1,
      tool: "Bash",
      command: 'echo "<img src=x onerror=alert(1)>" && databricks jobs delete 1',
      command_sha256: "a".repeat(64),
      reason: "Destructive action blocked (databricks_delete).",
      approvable: true,
      not_approvable_reason: null,
      status: "pending",
      decision_note: null,
    },
    {
      request_id: 2,
      tool: "Bash",
      command: "databricks apps deploy partyfact",
      command_sha256: "b".repeat(64),
      reason: "PartyFact self-protection",
      approvable: false,
      not_approvable_reason:
        "Never approvable: PartyFact self-protection (Databricks apps/secrets/postgres/database CLI calls).",
      status: "pending",
      decision_note: null,
    },
  ],
  sign_in_required: false,
};

describe("Blocked calls waiting for the owner (#191)", () => {
  it("shows each command as untrusted plain text and approves only an approvable one", () => {
    const onApprove = vi.fn();
    const { container } = render(<AttentionQueue items={[blocked]} onApproveCommand={onApprove} />);
    expect(screen.getByTestId("untrusted-agent-banner").textContent).toContain(
      "Untrusted Agent Commands"
    );
    expect(container.querySelector("img")).toBeNull();
    const [first, second] = screen.getAllByTestId("blocked-call");
    expect(within(first).getByTestId("blocked-call-text").textContent).toBe(
      blocked.approvals![0].command
    );
    expect(within(first).getByTestId("blocked-call-size").textContent).toBe("1 line · 63 bytes");
    fireEvent.click(within(first).getByRole("button", { name: "Approve" }));
    expect(onApprove).toHaveBeenCalledWith(blocked, blocked.approvals![0]);
    // The never-approvable call has no Approve button at all, only Reject, and says why.
    expect(within(second).queryByRole("button", { name: "Approve" })).toBeNull();
    expect(within(second).getByText("Never approvable")).toBeTruthy();
    expect(second.textContent).toContain("PartyFact self-protection");
    expect(within(second).getByRole("button", { name: "Reject" })).toBeTruthy();
    // No free-text answer box for a run waiting on decisions.
    expect(screen.queryByPlaceholderText(/plain-text answer/)).toBeNull();
  });

  it("rejects with the owner's note and asks for sign-in before the next attempt", () => {
    const onReject = vi.fn();
    render(
      <AttentionQueue items={[{ ...blocked, sign_in_required: true }]} onRejectCommand={onReject} />
    );
    const [first] = screen.getAllByTestId("blocked-call");
    fireEvent.change(within(first).getByLabelText("Note for the agent"), {
      target: { value: "Use a dry run instead." },
    });
    fireEvent.click(within(first).getByRole("button", { name: "Reject" }));
    expect(onReject).toHaveBeenCalledWith(
      expect.objectContaining({ id: "run_a" }),
      blocked.approvals![0],
      "Use a dry run instead."
    );
    expect(screen.getByTestId("blocked-calls-sign-in").textContent).toContain(
      "Sign in with secure code"
    );
  });
});
