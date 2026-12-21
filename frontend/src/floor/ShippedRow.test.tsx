import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FAKE_NOW, fakeRunView } from "../api/fake/runView.fake";
import type { EvidencePackView, RunView } from "../api/types";
import { ShippedRow, StoppedRow } from "./ShippedRow";

// Floorplan S1 (#209), spec §2.3: Shipped is the history, one line per run: its pull request,
// its evidence pack and the pack's verdict. Expanded, it shows the finished Cell, the outcome,
// the evidence and the activity log.

const HOSTS = ["github.com", "partner.cloud.databricks.com"];

function pack(over: Partial<EvidencePackView> = {}): EvidencePackView {
  return {
    status: "built",
    reason: null,
    title: "Partner validation evidence",
    track: null,
    programme: "connected_isv",
    pr_url: null,
    pwaf: { overall: "WARN", summary: { PASS: 18, WARN: 2, FAIL: 0, SKIP: 1 } },
    user_agent: { found: true, hits_total: 3 },
    url_scan: { found: false, hits_total: 0 },
    build_report: "found",
    files: [{ name: "04-evidence.md", kind: "md", size: 2048, url: "/api/runs/run_04conn/evidence/1" }],
    zip_url: "/api/runs/run_04conn/evidence.zip",
    stored_in: null,
    ...over,
  };
}

function shippedRun(over: Partial<RunView> = {}): RunView {
  return fakeRunView({
    run_id: "run_04conn",
    seq: 4,
    state: "in_review",
    stage: "shipped",
    ended_at: new Date(FAKE_NOW - 2 * 3_600_000).toISOString(),
    last_event_at: new Date(FAKE_NOW - 2 * 3_600_000).toISOString(),
    sandbox: { name: "pf-run-04", state: "deleted", url: null, deleted_at: null, reusable: false },
    pr: { url: "https://github.com/acme/connector/pull/41", number: 41, state: null },
    outcome: { summary: "Opened PR #41 with the evidence pack", reason: null },
    evidence: pack(),
    can_cancel: false,
    ...over,
  });
}

function row(run: RunView, props: Partial<Parameters<typeof ShippedRow>[0]> = {}) {
  const onFocus = vi.fn();
  const view = render(
    <ApiProvider api={createFakeApi("prShipped", { now: FAKE_NOW })}>
      <ul>
        <ShippedRow run={run} now={FAKE_NOW} allowedHosts={HOSTS} focused={false} showRepo onFocus={onFocus} {...props} />
      </ul>
    </ApiProvider>
  );
  return { ...view, onFocus };
}

describe("ShippedRow", () => {
  it("is one line: the pull request, this run's evidence pack, its verdict and when", () => {
    const { container, onFocus } = row(shippedRun());
    const pr = screen.getByRole("link", { name: "PR #41 (opens in a new tab)" });
    expect(pr.getAttribute("href")).toBe("https://github.com/acme/connector/pull/41");
    const evidence = screen.getByRole("link", { name: "Evidence pack for run 04 (download)" });
    expect([evidence.getAttribute("href"), evidence.hasAttribute("download")]).toEqual(["/api/runs/run_04conn/evidence.zip", true]);
    expect(container.querySelector(".fp-verdict")?.textContent).toBe("WARN");
    expect(within(container).getByText("2h ago")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "acme/connector · check the User-Agent" }));
    expect(onFocus).toHaveBeenCalledWith("run_04conn");
    container.remove();

    // A download that is not this run's own evidence route is dropped, never linked
    const dropped = row(shippedRun({ evidence: pack({ zip_url: "https://evil.example/pack.zip" }) }));
    expect(screen.queryByRole("link", { name: /Evidence pack/ })).toBeNull();
    // GitHub's word on the PR (#220): said only once it is final, merged or closed
    expect(dropped.container.querySelector(".fp-pr-state")).toBeNull();
    dropped.container.remove();
    const pull = { url: "https://github.com/acme/connector/pull/41", number: 41 };
    const merged = row(shippedRun({ pr: { ...pull, state: "merged" } }));
    expect(merged.container.querySelector(".fp-row-links .fp-pr-state")?.textContent).toBe("Merged");
    merged.container.remove();
    // A stopped run that built a pack keeps its verdict on its row
    const stopped = render(
      <ApiProvider api={createFakeApi("prShipped", { now: FAKE_NOW })}>
        <ul>
          <StoppedRow run={shippedRun({ state: "failed", stage: "working", pr: null })} now={FAKE_NOW} allowedHosts={HOSTS} focused={false} showRepo onFocus={vi.fn()} />
        </ul>
      </ApiProvider>
    );
    expect(stopped.container.querySelector(".fp-row-links .fp-verdict")?.textContent).toBe("WARN");
    expect(stopped.container.querySelector(".fp-row-links a")).toBeNull();
    stopped.container.remove();
    const closed = row(shippedRun({ pr: { ...pull, state: "closed" } }), { focused: true });
    expect(within(screen.getByRole("region", { name: "Run 04" })).getByText("Closed without merging")).toBeTruthy();
    closed.container.remove();
  });

  it("expanded, shows the finished Cell, the outcome, the evidence facts and files, and the activity", async () => {
    row(shippedRun(), { focused: true });
    const detail = screen.getByRole("region", { name: "Run 04" });
    expect(within(detail).getByRole("img", { name: /Pull request #41 landed\./ })).toBeTruthy();
    expect(within(detail).getByText("Opened PR #41 with the evidence pack")).toBeTruthy();
    expect(within(detail).getByText("Agent-written text")).toBeTruthy();
    expect(within(detail).getByText("18 pass · 2 warn · 0 fail")).toBeTruthy();
    expect(within(detail).getByText("User-Agent found")).toBeTruthy();
    expect(within(detail).getByRole("link", { name: "04-evidence.md" }).getAttribute("href")).toBe("/api/runs/run_04conn/evidence/1");
    expect(within(detail).getByText("Sandbox deleted")).toBeTruthy();
    await act(async () => {});
    expect(within(detail).getByRole("status").textContent).toBe("Ended");
  });
});
