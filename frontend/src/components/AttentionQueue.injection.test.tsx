import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AttentionQueue, type AttentionItem } from "./AttentionQueue";

/** pf-judge cards, one per run (#157, #175); bands and pill encoding: v1-worker-hardening-140, workstation-reskin-161. */
const blocked: AttentionItem = {
  kind: "injection",
  id: "injection:run-a",
  run_id: "run-a",
  factory_id: "codaf-demo",
  issue_number: 7,
  blocked_total: 3,
  flagged_total: 2,
  top: [
    { tool: "WebFetch", probability: 0.97, blocked: true },
    { tool: "Read", probability: 0.91, blocked: true },
    { tool: "mcp__gh__get_file", probability: null, blocked: true },
  ],
  recent: true,
};

const flagged: AttentionItem = {
  kind: "injection",
  id: "injection:run-b",
  run_id: "run-b",
  factory_id: "codaf-demo",
  issue_number: 8,
  blocked_total: 0,
  flagged_total: 2,
  top: [
    { tool: "Bash", probability: 0.8999, blocked: false },
    { tool: "Grep", probability: 0.81, blocked: false },
  ],
  recent: true,
};

const entries = (card: HTMLElement) =>
  within(card)
    .getAllByTestId("attention-injection-entry")
    .map((e) => [e.querySelector(".codaf-rr-pill")?.textContent, e.querySelector(".codaf-rr-item-meta")?.textContent]);

describe("AttentionQueue pf-judge injection cards (#157, #175)", () => {
  it("shows one card per run: the pill, the counts, the top entries and a run link", () => {
    const onInspectRun = vi.fn();
    render(<AttentionQueue items={[blocked, flagged]} onInspectRun={onInspectRun} />);
    const [block, flag] = screen.getAllByTestId("attention-injection");

    expect(block.classList.contains("codaf-rr-judge")).toBe(true);
    expect(block.classList.contains("is-blocked")).toBe(true);
    expect(block.querySelector(".codaf-item-row .codaf-rr-pill")?.textContent).toBe("Blocked");
    expect(block.textContent).toContain("codaf-demo #7 (run-a)");
    expect(block.querySelector(".codaf-rr-counts")?.textContent).toBe("3 blocked · 2 flagged, not blocked");
    expect(entries(block)).toEqual([
      ["Blocked", "WebFetch · score 0.97"],
      ["Blocked", "Read · score 0.91"],
      // A fail-closed judge failure has no score
      ["Blocked", "mcp__gh__get_file"],
    ]);
    expect(block.querySelector(".codaf-rr-more")?.textContent).toBe("+ 2 more: open the run");

    expect(flag.classList.contains("is-flagged")).toBe(true);
    expect(flag.querySelector(".codaf-item-row .codaf-rr-pill")?.textContent).toBe("Flagged, not blocked");
    expect(flag.querySelector(".codaf-rr-counts")?.textContent).toBe("2 flagged, not blocked");
    // Truncated, never rounded up into the blocking band
    expect(entries(flag)).toEqual([
      ["Flagged, not blocked", "Bash · score 0.89"],
      ["Flagged, not blocked", "Grep · score 0.81"],
    ]);
    expect(flag.querySelector(".codaf-rr-more")).toBeNull();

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
      id: "injection:run-x",
      run_id: "run-x",
      top: [
        {
          tool: '<img src=x onerror="alert(1)"> [open](https://evil.example) https://evil.example',
          probability: null,
          blocked: true,
        },
      ],
    };
    render(<AttentionQueue items={[hostile]} workspaceHost="adb-1.azuredatabricks.net" />);
    const card = screen.getByTestId("attention-injection");
    expect(card.querySelector("img")).toBeNull();
    expect(card.querySelector("a")).toBeNull();
    expect(card.textContent).toContain('<img src=x onerror="alert(1)"> [open](https://evil.example)');
    expect(card.textContent).not.toContain("score");
  });

  it("files judge cards under their own Judge filter so the counts still add up", () => {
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
