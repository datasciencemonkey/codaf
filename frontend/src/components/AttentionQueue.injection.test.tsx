import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AttentionQueue, type AttentionItem } from "./AttentionQueue";

/** pf-judge items (#157); bands and pill encoding: v1-worker-hardening-140, workstation-reskin-161. */
const blocked: AttentionItem = {
  kind: "injection",
  id: "injection:run-a:0",
  run_id: "run-a",
  factory_id: "codaf-demo",
  issue_number: 7,
  tool: "WebFetch",
  probability: 0.97,
  blocked: true,
};

const flagged: AttentionItem = {
  kind: "injection",
  id: "injection:run-b:0",
  run_id: "run-b",
  factory_id: "codaf-demo",
  issue_number: 8,
  tool: "Bash",
  probability: 0.8999,
  blocked: false,
};

describe("AttentionQueue pf-judge injection items (#157)", () => {
  it("shows blocked or flagged with the judge pill, tool, truncated score and a run link", () => {
    const onInspectRun = vi.fn();
    render(<AttentionQueue items={[blocked, flagged]} onInspectRun={onInspectRun} />);
    const [block, flag] = screen.getAllByTestId("attention-injection");

    expect(block.classList.contains("codaf-rr-judge")).toBe(true);
    expect(block.classList.contains("is-blocked")).toBe(true);
    expect(block.querySelector(".codaf-rr-pill")?.textContent).toBe("Blocked");
    expect(block.textContent).toContain("codaf-demo #7 (run-a)");
    expect(block.textContent).toContain("WebFetch · score 0.97");

    expect(flag.classList.contains("is-flagged")).toBe(true);
    expect(flag.querySelector(".codaf-rr-pill")?.textContent).toBe("Flagged, not blocked");
    // Truncated, never rounded up into the blocking band
    expect(flag.textContent).toContain("Bash · score 0.89");

    // Same provenance as the run card: the agent can rewrite the log these came from
    for (const card of [block, flag]) {
      expect(card.textContent).toContain("convenience copy from the run folder, not an audit record");
    }

    fireEvent.click(within(flag).getByRole("button", { name: "Open run" }));
    expect(onInspectRun).toHaveBeenCalledWith("run-b");
  });

  it("renders agent-written tool text as plain text: no markup, no links", () => {
    const hostile: AttentionItem = {
      ...blocked,
      id: "injection:run-x:0",
      run_id: "run-x",
      tool: '<img src=x onerror="alert(1)"> [open](https://evil.example) https://evil.example',
      probability: null,
    };
    render(<AttentionQueue items={[hostile]} workspaceHost="adb-1.azuredatabricks.net" />);
    const card = screen.getByTestId("attention-injection");
    expect(card.querySelector("img")).toBeNull();
    expect(card.querySelector("a")).toBeNull();
    expect(card.textContent).toContain('<img src=x onerror="alert(1)"> [open](https://evil.example)');
    expect(card.textContent).not.toContain("score");
  });

  it("files judge items under their own Judge filter so the counts still add up", () => {
    const needsHuman: AttentionItem = { kind: "needs_human", id: "run-h", run_id: "run-h" };
    render(<AttentionQueue items={[blocked, flagged, needsHuman]} />);
    const judgeTab = screen.getByRole("tab", { name: /Judge/ });
    expect(judgeTab.textContent).toContain("2");
    expect(screen.getByRole("tab", { name: /Runs & Auth/ }).textContent).toContain("1");
    fireEvent.click(judgeTab);
    expect(screen.getAllByTestId("attention-injection")).toHaveLength(2);
    expect(screen.queryByTestId("attention-needs_human")).toBeNull();
  });
});
