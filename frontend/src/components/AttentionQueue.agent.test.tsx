import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AttentionQueue, type AttentionItem } from "./AttentionQueue";

const mcpWrite: AttentionItem = {
  kind: "mcp_write_approval",
  id: "mcp_1",
  approval_id: "mcp_1",
  tool_name: "create_issue",
  args_sha256: "abc123def4567890",
  mcp_service: "main.tools.jira_mcp",
};

describe("MCP write approval names its bound service (#184)", () => {
  it("shows the service the write will run on and approves it", () => {
    const onApprove = vi.fn();
    render(<AttentionQueue items={[mcpWrite]} onApproveMcp={onApprove} />);
    const card = screen.getByTestId("attention-mcp_write_approval");
    expect(card.querySelector("[data-testid='mcp-service']")?.textContent).toBe(
      "Runs on main.tools.jira_mcp"
    );
    fireEvent.click(screen.getByRole("button", { name: "Approve & Execute" }));
    expect(onApprove).toHaveBeenCalledWith(mcpWrite);
  });

  it("offers only Reject for a write queued without a service", () => {
    const onApprove = vi.fn();
    const onReject = vi.fn();
    render(
      <AttentionQueue
        items={[{ ...mcpWrite, mcp_service: null }]}
        onApproveMcp={onApprove}
        onRejectMcp={onReject}
      />
    );
    const card = screen.getByTestId("attention-mcp_write_approval");
    expect(card.textContent).toContain("No MCP service recorded: reject it and ask again");
    const approve = screen.getByRole("button", { name: "Approve & Execute" });
    expect((approve as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(approve);
    expect(onApprove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(onReject).toHaveBeenCalledTimes(1);
  });
});
