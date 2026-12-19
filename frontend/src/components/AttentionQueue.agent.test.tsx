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

const proposal: AttentionItem = {
  kind: "proposed_run",
  id: "proposal:12",
  intake_id: 12,
  factory_id: "codaf-live",
  tickets: [
    {
      issue_number: 7,
      title: "Add a health route",
      body_hash: "h7aaaaaaaaaaaa",
      paths: ["backend/"],
      depends_on: [],
      est_usd: 1.5,
      approved: true,
      issue_url: "https://github.com/datasciencemonkey/codaf/issues/7",
    },
    {
      issue_number: 8,
      title: '<img src=x onerror="window.__xss=1"> **Ship** [it](https://evil.example)',
      body_hash: "h8bbbbbbbbbbbb",
      paths: ["frontend/"],
      depends_on: [7],
      est_usd: 2,
      approved: false,
      issue_url: "https://github.com/datasciencemonkey/codaf/issues/8",
    },
  ],
  unknown_issues: [],
  created_at: "2026-12-19T10:00:00+00:00",
};

describe("Proposed run from the main agent (#184)", () => {
  it("shows agent-drafted ticket text as untrusted plain text inside the banner", () => {
    const { container } = render(<AttentionQueue items={[proposal]} />);
    const card = screen.getByTestId("attention-proposed_run");
    expect(card.className).toContain("codaf-untrusted");
    expect(card.querySelector("[data-testid='untrusted-agent-banner']")?.textContent).toContain(
      "Untrusted Agent Proposal"
    );
    const rows = screen.getAllByTestId("proposal-ticket");
    expect(rows.map((r) => r.querySelector(".codaf-proposal-title")?.textContent)).toEqual([
      "Add a health route",
      proposal.tickets![1].title,
    ]);
    expect(rows[0].textContent).toContain("Approved");
    expect(rows[1].textContent).toContain("Needs approval");
    expect(rows[1].textContent).toContain("Depends on #7");
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("strong a, li a")).toBeNull();
    // Issue links come from the owner-registered repo, outside the untrusted text
    expect(
      screen.getAllByRole("link").map((a) => a.getAttribute("href"))
    ).toEqual([
      "https://github.com/datasciencemonkey/codaf/issues/7",
      "https://github.com/datasciencemonkey/codaf/issues/8",
    ]);
  });

  it("approves or dismisses the whole proposal", () => {
    const onApprove = vi.fn();
    const onDismiss = vi.fn();
    render(
      <AttentionQueue
        items={[proposal]}
        onApproveProposal={onApprove}
        onDismissProposal={onDismiss}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));
    expect(onApprove).toHaveBeenCalledWith(proposal);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onDismiss).toHaveBeenCalledWith(proposal);
  });

  it("offers only Dismiss when a proposed ticket no longer exists", () => {
    const onApprove = vi.fn();
    render(
      <AttentionQueue
        items={[{ ...proposal, unknown_issues: [99] }]}
        onApproveProposal={onApprove}
      />
    );
    expect(screen.getByTestId("attention-proposed_run").textContent).toContain(
      "Not found: #99. This proposal can only be dismissed."
    );
    const approve = screen.getByRole("button", { name: "Approve & Launch" }) as HTMLButtonElement;
    expect(approve.disabled).toBe(true);
  });

  it("files proposals under Tickets", () => {
    render(<AttentionQueue items={[proposal]} />);
    fireEvent.click(screen.getByRole("tab", { name: /Tickets/ }));
    expect(screen.getByTestId("attention-proposed_run")).toBeTruthy();
  });
});
