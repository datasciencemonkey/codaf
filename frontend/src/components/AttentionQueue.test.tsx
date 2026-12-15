import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AttentionQueue, type AttentionItem } from "./AttentionQueue";

const ticket: AttentionItem = {
  kind: "ticket_approval",
  id: "codaf-demo#95",
  factory_id: "codaf-demo",
  issue_number: 95,
  title: "Finish delivery loop in browser",
  est_usd: 4.5,
  body_hash: "9f2c4e1ab37d0c55e8a1",
  paths: ["backend/**"],
  depends_on: [],
  issue_url: "https://github.com/datasciencemonkey/codaf/issues/95",
};

const others: AttentionItem[] = [
  { kind: "awaiting_input", id: "run-q", run_id: "run-q", question: "Which option?" },
  {
    kind: "mcp_write_approval",
    id: "ap-1",
    approval_id: "ap-1",
    tool_name: "genie_create_space",
    args_sha256: "abc123",
  },
  { kind: "needs_human", id: "run-h", run_id: "run-h", factory_id: "codaf-demo", issue_number: 3 },
];

describe("AttentionQueue informed approvals (#95/#97)", () => {
  it("links the ticket card to its GitHub issue so the human can read what they sign", () => {
    render(<AttentionQueue items={[ticket]} />);
    const link = screen.getByRole("link", { name: "View issue #95 on GitHub ↗" });
    expect(link.getAttribute("href")).toBe("https://github.com/datasciencemonkey/codaf/issues/95");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("never renders an issue link that fails the open-URL allowlist", () => {
    for (const issue_url of [
      "https://evil.example/datasciencemonkey/codaf/issues/95",
      "http://github.com/datasciencemonkey/codaf/issues/95",
      "javascript:alert(1)",
      null,
    ]) {
      const { unmount } = render(<AttentionQueue items={[{ ...ticket, issue_url }]} />);
      expect(screen.queryByRole("link")).toBeNull();
      unmount();
    }
  });

  it("labels the primary ticket action Approve & Launch and drops the fake (WebAuthn) suffix", () => {
    const onApprove = vi.fn();
    const { container } = render(
      <AttentionQueue items={[ticket, ...others]} onApproveTicket={onApprove} />
    );
    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));
    expect(onApprove).toHaveBeenCalledWith(ticket);
    expect(screen.getByRole("button", { name: "Send Answer" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Approve & Execute" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry Run" })).toBeTruthy();
    expect(container.textContent).not.toContain("WebAuthn");
    expect(container.textContent).not.toContain("Touch ID");
  });

  it("appends (Touch ID) only when step-up is actually enforced", () => {
    const { container } = render(<AttentionQueue items={[ticket, ...others]} showTouchIdBadge />);
    expect(screen.getByRole("button", { name: "Approve & Launch (Touch ID)" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send Answer (Touch ID)" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Approve & Execute (Touch ID)" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry Run (Touch ID)" })).toBeTruthy();
    expect(container.textContent).not.toContain("WebAuthn");
  });
});
