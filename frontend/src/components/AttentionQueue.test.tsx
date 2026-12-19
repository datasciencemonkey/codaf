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

const staleHeartbeat: AttentionItem = {
  kind: "stale_heartbeat",
  id: "heartbeat:worker-qa",
  worker_id: "worker-qa",
  fencing_epoch: 3,
  age_seconds: 612,
  last_seen: "2026-12-16T10:00:00+00:00",
  summary: "Factory worker heartbeat is 10 min old — queued runs will not start",
};

const failedRun: AttentionItem = {
  kind: "failed",
  id: "run-5-failed",
  run_id: "run-5-failed",
  factory_id: "codaf-demo",
  issue_number: 6,
  attempt: 2,
  summary: '<img src=x onerror="window.__xss=1"> Bundle checker rejected .github/workflows/ci.yml',
};

const gettingStarted: AttentionItem = {
  kind: "getting_started",
  id: "getting_started",
  github_signed_in: false,
  summary: "No factories yet. Ask Genie about your data, plan a coding task, or register a factory.",
};

function filterCounts(): Record<string, number> {
  return Object.fromEntries(
    screen.getAllByRole("tab").map((tab) => {
      const [label, count] = Array.from(tab.querySelectorAll("span")).map((s) => s.textContent);
      return [label ?? "", Number(count)];
    })
  );
}

describe("AttentionQueue truthfulness (#102)", () => {
  it("explains a stale heartbeat as a Worker offline warning that opens Settings", () => {
    const onOpenSetup = vi.fn();
    render(<AttentionQueue items={[staleHeartbeat]} onOpenSetup={onOpenSetup} />);
    const card = screen.getByTestId("attention-stale_heartbeat");
    expect(card.querySelector(".codaf-pill.is-warn")?.textContent).toBe("Worker offline");
    expect(card.textContent).toContain(
      "Factory worker heartbeat is 10 min old — queued runs will not start"
    );
    expect(card.textContent).toContain("worker-qa");
    fireEvent.click(screen.getByRole("button", { name: "Open Settings" }));
    expect(onOpenSetup).toHaveBeenCalledTimes(1);
  });

  it("derives the offline explanation from age_seconds when the server sent no summary", () => {
    render(<AttentionQueue items={[{ ...staleHeartbeat, summary: undefined, age_seconds: 7260 }]} />);
    expect(screen.getByTestId("attention-stale_heartbeat").textContent).toContain(
      "Factory worker heartbeat is 2 h old — queued runs will not start"
    );
  });

  it("renders a failed run with its identity, plain-text summary, Inspect Stream and Retry Run", () => {
    const onInspectRun = vi.fn();
    const onRetryRun = vi.fn();
    const { container } = render(
      <AttentionQueue items={[failedRun]} onInspectRun={onInspectRun} onRetryRun={onRetryRun} />
    );
    const card = screen.getByTestId("attention-failed");
    expect(card.querySelector(".codaf-pill.is-stopped")?.textContent).toBe("failed");
    expect(card.textContent).toContain("codaf-demo #6 (run-5-failed)");
    expect(card.textContent).toContain("attempt 2");
    // Untrusted run summary is a text node, never HTML
    expect(card.querySelector(".codaf-item-summary")?.textContent).toBe(failedRun.summary);
    expect(container.querySelector("img")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Inspect Stream" }));
    expect(onInspectRun).toHaveBeenCalledWith("run-5-failed");
    fireEvent.click(screen.getByRole("button", { name: "Retry Run" }));
    expect(onRetryRun).toHaveBeenCalledWith("run-5-failed");
  });

  it("marks the failed-run retry with (Touch ID) only when step-up is enforced", () => {
    render(<AttentionQueue items={[failedRun]} showTouchIdBadge />);
    expect(screen.getByRole("button", { name: "Retry Run (Touch ID)" })).toBeTruthy();
  });

  it("explains a failed run that has no summary instead of leaving the card bare", () => {
    render(<AttentionQueue items={[{ ...failedRun, summary: "" }]} />);
    expect(screen.getByTestId("attention-failed").textContent).toContain(
      "Attempt 2 failed without a summary. Inspect the stream to see why."
    );
  });

  it("greets a brand-new workstation with hash links to Chat, Factories and Settings", () => {
    const { container } = render(<AttentionQueue items={[gettingStarted]} />);
    const card = screen.getByTestId("attention-getting_started");
    expect(card.textContent).toContain("Get started");
    expect(card.textContent).toContain(gettingStarted.summary);
    expect(container.textContent).not.toContain("All clear");
    const href = (name: string) => screen.getByRole("link", { name }).getAttribute("href");
    expect(href("Ask Genie")).toBe("#workspace");
    expect(card.textContent).toContain("plan a coding task");
    expect(href("Register a factory")).toBe("#factories");
    expect(href("Connect GitHub")).toBe("#settings");
    for (const link of screen.getAllByRole("link")) {
      expect(link.getAttribute("target")).toBeNull();
    }
  });

  it("drops the Connect GitHub step once GitHub is signed in", () => {
    render(<AttentionQueue items={[{ ...gettingStarted, github_signed_in: true }]} />);
    expect(screen.queryByRole("link", { name: "Connect GitHub" })).toBeNull();
    expect(screen.getByRole("link", { name: "Ask Genie" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Register a factory" })).toBeTruthy();
  });

  it("files worker, failed, first-run and unknown kinds under Runs & Auth so counts add up", () => {
    const future = { kind: "sandbox_quota", id: "quota:1", summary: "Sandbox quota at 95%" };
    const items: AttentionItem[] = [
      ticket,
      ...others,
      staleHeartbeat,
      failedRun,
      gettingStarted,
      future,
    ];
    render(<AttentionQueue items={items} />);
    const counts = filterCounts();
    expect(counts["Runs & Auth"]).toBe(5);
    const { All, ...buckets } = counts;
    expect(Object.values(buckets).reduce((a, b) => a + b, 0)).toBe(All);

    fireEvent.click(screen.getByRole("tab", { name: /Runs & Auth/ }));
    for (const kind of ["needs_human", "stale_heartbeat", "failed", "getting_started"]) {
      expect(screen.getByTestId(`attention-${kind}`)).toBeTruthy();
    }
    expect(screen.getByTestId("attention-sandbox_quota")).toBeTruthy();
    expect(screen.queryByTestId("attention-ticket_approval")).toBeNull();
  });

  it("renders a readable generic card for an unknown future kind, never an empty article", () => {
    const items: AttentionItem[] = [
      { kind: "sandbox_quota", id: "quota:1", summary: "Sandbox quota at 95%" },
      { kind: "lakebase_cold", id: "lb:1", title: "Lakebase is scaling up" },
      { kind: "mystery", id: "mystery:42" },
    ];
    const { container } = render(<AttentionQueue items={items} />);
    expect(screen.getByTestId("attention-sandbox_quota").textContent).toContain(
      "Sandbox quota at 95%"
    );
    expect(
      screen.getByTestId("attention-sandbox_quota").querySelector(".codaf-pill")?.textContent
    ).toBe("sandbox quota");
    expect(screen.getByTestId("attention-lakebase_cold").textContent).toContain(
      "Lakebase is scaling up"
    );
    expect(screen.getByTestId("attention-mystery").textContent).toContain("mystery:42");
    for (const article of container.querySelectorAll("article")) {
      expect(article.textContent?.trim()).not.toBe("");
    }
  });

  it("never leaves a known kind's article empty either", () => {
    const { container } = render(
      <AttentionQueue items={[ticket, ...others, staleHeartbeat, failedRun, gettingStarted]} />
    );
    for (const article of container.querySelectorAll("article")) {
      expect(article.textContent?.trim()).not.toBe("");
    }
  });
});
