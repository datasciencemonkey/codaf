import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  RunResults,
  parseRunResults,
  type EvidencePackData,
  type RunResultsData,
} from "./RunResults";

const PR = "https://github.com/acme/connector/pull/7";

const BASE: RunResultsData = {
  outcome: "pr_opened",
  recorded: true,
  result_status: "ok",
  summary: "Bumped VALUE to 99 and added a test.",
  reason: null,
  failure_reason: null,
  hook_denials: [],
  hook_denials_total: 0,
  judge_flags: [],
  judge_flags_total: 0,
  judge_blocked_total: 0,
  sign_in_required: false,
  convenience_only: true,
  evidence: null,
};

const EVIDENCE: EvidencePackData = {
  status: "built",
  reason: null,
  title: "Connected ISV evidence pack (PIRR)",
  programme: "PIRR",
  pr_url: PR,
  pwaf: { overall: "WARN", summary: { PASS: 10, FAIL: 0, WARN: 2, SKIP: 0 } },
  user_agent: { found: true, hits_total: 3 },
  url_scan: { found: true, hits_total: 2 },
  build_report: "found",
  files: [
    {
      name: "04 — acme — Integration Overview — TPS-42.md",
      kind: "overview",
      size: 2048,
      url: "/api/runs/run_1/evidence/0",
    },
    {
      name: "04a — acme — PWAF Validation — TPS-42.json",
      kind: "validate_pwaf",
      size: 900,
      url: "/api/runs/run_1/evidence/1",
    },
  ],
  zip_url: "/api/runs/run_1/evidence.zip",
  stored_in: "/Workspace/Users/o/.partyfact/runs/run_1/evidence",
};

function renderResults(over: Partial<RunResultsData> = {}, prUrl: string | null = PR) {
  return render(
    <RunResults
      runId="run_1"
      state={over.outcome === "pr_opened" || !over.outcome ? "in_review" : "needs_human"}
      results={{ ...BASE, ...over }}
      prUrl={prUrl}
      workspaceHost="ws.example.com"
    />
  );
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("parseRunResults", () => {
  it("accepts the API shape and rejects anything else", () => {
    expect(parseRunResults(BASE)).toEqual(BASE);
    expect(parseRunResults(undefined)).toBeNull();
    expect(parseRunResults({})).toBeNull();
    expect(parseRunResults({ outcome: 3 })).toBeNull();
    expect(parseRunResults("pr_opened")).toBeNull();
  });

  it("drops malformed list items and non-string text", () => {
    const parsed = parseRunResults({
      ...BASE,
      summary: { html: "<b>x</b>" },
      hook_denials: [{ tool: "Bash", layer: 1, reason: "r", command: null }, "junk", null],
      judge_flags: [{ tool: "Read", probability: "high", blocked: "yes" }],
      hook_denials_total: "9",
    });
    expect(parsed?.summary).toBeNull();
    expect(parsed?.hook_denials).toEqual([
      { tool: "Bash", layer: null, reason: "r", command: null },
    ]);
    expect(parsed?.judge_flags).toEqual([{ tool: "Read", probability: null, blocked: false }]);
    expect(parsed?.hook_denials_total).toBe(1);
  });

  it("bounds the blocked count by the listed flags, and falls back for older events", () => {
    const flags = [
      { tool: "Bash", probability: 0.8, blocked: false },
      { tool: "Read", probability: 0.97, blocked: true },
    ];
    const parse = (extra: Record<string, unknown>) =>
      parseRunResults({ ...BASE, judge_flags: flags, judge_flags_total: 2, ...extra });
    expect(parse({ judge_blocked_total: 1 })?.judge_blocked_total).toBe(1);
    expect(parse({ judge_blocked_total: 9 })?.judge_blocked_total).toBe(1);
    expect(parse({ judge_blocked_total: 0 })?.judge_blocked_total).toBe(1);
    expect(parse({ judge_blocked_total: undefined })?.judge_blocked_total).toBe(1);
    // Older events (no field): every judge flag then was a block, so unlisted ones count blocked.
    expect(
      parse({ judge_flags_total: 25, judge_blocked_total: undefined })?.judge_blocked_total
    ).toBe(24);
    expect(parse({ judge_flags_total: 30, judge_blocked_total: 12 })?.judge_blocked_total).toBe(
      12
    );
  });
});

describe("parseRunResults evidence", () => {
  it("keeps the evidence pack and drops any link that is not this run's download", () => {
    const hostile = {
      ...EVIDENCE,
      pwaf: { overall: "<b>PASS</b>", summary: { PASS: "9" } },
      files: [
        ...EVIDENCE.files,
        { name: "evil", kind: "overview", size: 1, url: "https://evil.example/x" },
        { name: "js", kind: "overview", size: 1, url: "javascript:alert(1)" },
        { name: "other run", kind: "overview", size: 1, url: "/api/runs/run_2/evidence/0" },
      ],
      zip_url: "//evil.example/pack.zip",
    };
    const parsed = parseRunResults({ ...BASE, evidence: hostile }, "run_1");
    expect(parsed?.evidence?.files.map((f) => f.name)).toEqual(EVIDENCE.files.map((f) => f.name));
    expect(parsed?.evidence?.zip_url).toBeNull();
    expect(parsed?.evidence?.pwaf).toEqual({
      overall: null,
      summary: { PASS: 0, FAIL: 0, WARN: 0, SKIP: 0 },
    });
    expect(parseRunResults({ ...BASE, evidence: "pack" })?.evidence).toBeNull();
  });
});

describe("RunResults", () => {
  it("shows a completed run with its PR link and summary", () => {
    renderResults();
    const box = screen.getByTestId("run-results-run_1");
    expect(within(box).getByText("Pull request opened")).toBeTruthy();
    expect(within(box).getByText("Bumped VALUE to 99 and added a test.")).toBeTruthy();
    const link = within(box).getByRole("link", { name: "Open pull request #7 ↗" });
    expect(link.getAttribute("href")).toBe(PR);
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(within(box).getByText("result.json: ok")).toBeTruthy();
  });

  it("shows the evidence pack with its validate_pwaf result and downloads", () => {
    renderResults({ evidence: EVIDENCE });
    const pack = screen.getByTestId("run-evidence-run_1");
    expect(within(pack).getByText("Connected ISV evidence pack (PIRR)")).toBeTruthy();
    expect(within(pack).getByTestId("evidence-pwaf").textContent).toBe("validate_pwaf: WARN");
    expect(within(pack).getByText("10 pass · 2 warn · 0 fail")).toBeTruthy();
    expect(within(pack).getByText("User-Agent found")).toBeTruthy();
    expect(within(pack).getByText("2 hard-coded URL or warehouse lines")).toBeTruthy();
    expect(within(pack).getByText("Build report found")).toBeTruthy();
    const links = within(pack).getAllByRole("link");
    expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      ["Download pack (.zip)", "/api/runs/run_1/evidence.zip"],
      ["04 — acme — Integration Overview — TPS-42.md", "/api/runs/run_1/evidence/0"],
      ["04a — acme — PWAF Validation — TPS-42.json", "/api/runs/run_1/evidence/1"],
    ]);
    expect(links.every((a) => a.hasAttribute("download"))).toBe(true);
    expect(within(pack).getByText(EVIDENCE.stored_in as string)).toBeTruthy();
  });

  it("never links a PR URL off the allowlist", () => {
    renderResults({}, "javascript:alert(1)");
    expect(screen.queryByRole("link")).toBeNull();
    renderResults({}, "https://evil.example/pull/7");
    expect(screen.queryAllByRole("link")).toHaveLength(0);
  });

  it("renders agent text as plain text, never HTML", () => {
    renderResults({ summary: "<img src=x onerror=alert(1)> **bold** [x](https://evil.example)" });
    const box = screen.getByTestId("run-results-run_1");
    expect(box.querySelector("img")).toBeNull();
    expect(box.querySelectorAll("a")).toHaveLength(1); // only the PR link
    expect(box.textContent).toContain("<img src=x onerror=alert(1)>");
  });

  it("explains no changes", () => {
    renderResults({ outcome: "no_changes", reason: "No changes: nothing to publish." }, null);
    expect(screen.getByText("No changes")).toBeTruthy();
    expect(screen.getByText("No changes: nothing to publish.")).toBeTruthy();
  });

  it("shows the failure and hardening reasons", () => {
    renderResults({ outcome: "failed", reason: "Launch failed: boom" }, null);
    expect(screen.getByText("Run failed")).toBeTruthy();
    expect(screen.getByText("Launch failed: boom")).toBeTruthy();
    document.body.innerHTML = "";
    renderResults(
      {
        outcome: "hardening_failed",
        reason: "hardening_failed: sudo still allowed",
        failure_reason: "hardening_failed",
      },
      null
    );
    expect(screen.getByText("Worker hardening failed")).toBeTruthy();
    expect(screen.getByText("hardening_failed: sudo still allowed")).toBeTruthy();
  });

  it("lists hook denials and judge flags, labelled convenience not audit", () => {
    renderResults({
      hook_denials: [
        {
          tool: "Bash",
          layer: "mandatory",
          reason: "PartyFact protects its own app and data",
          command: "databricks apps delete codaf",
        },
      ],
      hook_denials_total: 3,
      judge_flags: [{ tool: "Read", probability: 0.99, blocked: true }],
      judge_flags_total: 1,
      judge_blocked_total: 1,
    });
    const guard = screen.getByTestId("run-guardrails-run_1");
    expect(within(guard).getByText(/convenience copy from the run folder, not an audit record/i))
      .toBeTruthy();
    expect(within(guard).getByText("Hook denials (3)")).toBeTruthy();
    expect(within(guard).getByText("databricks apps delete codaf")).toBeTruthy();
    expect(within(guard).getByText("PartyFact protects its own app and data")).toBeTruthy();
    expect(within(guard).getByText("+ 2 more in the run folder")).toBeTruthy();
    expect(within(guard).getByText("Judge flags (1)")).toBeTruthy();
    expect(within(guard).getByText(/Read · score 0\.99/)).toBeTruthy();
    expect(within(guard).getByText("Blocked")).toBeTruthy();
  });

  it("tells a judge flag that did not block apart from a block", () => {
    // Owner decision 2026-12-19: >= 0.9 blocks; 0.8 <= score < 0.9 flags and lets it through.
    renderResults({
      judge_flags: [
        { tool: "Bash", probability: 0.8, blocked: false },
        { tool: "Read", probability: 0.97, blocked: true },
      ],
      judge_flags_total: 2,
      judge_blocked_total: 1,
    });
    const guard = screen.getByTestId("run-guardrails-run_1");
    expect(within(guard).getByText("Judge flags (2)")).toBeTruthy();
    expect(within(guard).getByText("1 blocked · 1 flagged, not blocked")).toBeTruthy();
    const items = within(guard).getAllByTestId("judge-flag");
    expect(items).toHaveLength(2);
    const [flagged, blocked] = items;
    expect(flagged.className).toContain("is-flagged");
    expect(within(flagged).getByText("Flagged, not blocked")).toBeTruthy();
    expect(within(flagged).getByText("Bash · score 0.80")).toBeTruthy();
    expect(within(flagged).getByText(/reached the agent with an untrusted-content warning/i))
      .toBeTruthy();
    expect(within(flagged).queryByText("Blocked")).toBeNull();
    expect(blocked.className).toContain("is-blocked");
    expect(within(blocked).getByText("Blocked")).toBeTruthy();
    expect(within(blocked).getByText("Read · score 0.97")).toBeTruthy();
    expect(within(blocked).getByText(/told not to act on it/i)).toBeTruthy();
    expect(within(blocked).queryByText("Flagged, not blocked")).toBeNull();
  });

  it("never shows a flag that did not block with a blocking score", () => {
    renderResults({
      judge_flags: [
        { tool: "Bash", probability: 0.8999, blocked: false },
        { tool: "Read", probability: 0.29, blocked: false },
      ],
      judge_flags_total: 2,
      judge_blocked_total: 0,
    });
    expect(screen.getByText("Bash · score 0.89")).toBeTruthy();
    expect(screen.getByText("Read · score 0.29")).toBeTruthy();
    expect(screen.queryByText(/score 0\.90/)).toBeNull();
  });

  it("counts flags beyond the listed ones from the totals", () => {
    renderResults({
      judge_flags: [{ tool: "Bash", probability: 0.85, blocked: false }],
      judge_flags_total: 5,
      judge_blocked_total: 3,
    });
    const guard = screen.getByTestId("run-guardrails-run_1");
    expect(within(guard).getByText("3 blocked · 2 flagged, not blocked")).toBeTruthy();
    expect(within(guard).getByText("+ 4 more in the run folder")).toBeTruthy();
  });

  it("shows a judge-failure block without a score", () => {
    renderResults({
      judge_flags: [{ tool: "WebFetch", probability: null, blocked: true }],
      judge_flags_total: 1,
      judge_blocked_total: 1,
    });
    const item = screen.getByTestId("judge-flag");
    expect(within(item).getByText("WebFetch")).toBeTruthy();
    expect(within(item).getByText("Blocked")).toBeTruthy();
    expect(screen.getByText("1 blocked")).toBeTruthy();
  });

  it("says why the evidence pack could not be built, with nothing to download", () => {
    // Through the parser: a failed pack keeps its reason and drops any files or links it lists.
    const parsed = parseRunResults(
      {
        ...BASE,
        evidence: { ...EVIDENCE, status: "failed", reason: "evidence build timed out after 120 s" },
      },
      "run_1"
    );
    expect(parsed?.evidence?.files).toEqual([]);
    expect(parsed?.evidence?.zip_url).toBeNull();
    renderResults({ evidence: parsed?.evidence ?? null });
    const pack = screen.getByTestId("run-evidence-run_1");
    expect(within(pack).getByTestId("evidence-failed").textContent).toBe(
      "The evidence pack could not be built: evidence build timed out after 120 s"
    );
    expect(within(pack).queryAllByRole("link")).toEqual([]);
    expect(within(pack).queryByTestId("evidence-pwaf")).toBeNull();
  });

  it("shows no evidence block for a run without a pack", () => {
    renderResults();
    expect(screen.queryByTestId("run-evidence-run_1")).toBeNull();
  });

  it("hides the guardrail section when nothing was denied or flagged", () => {
    renderResults();
    expect(screen.queryByTestId("run-guardrails-run_1")).toBeNull();
  });

  it("asks to sign in with secure code instead of waiting silently", () => {
    const trigger = document.createElement("button");
    trigger.dataset.testid = "secure-code-sign-in";
    const onClick = vi.fn();
    trigger.addEventListener("click", onClick);
    document.body.appendChild(trigger);
    render(
      <RunResults
        runId="run_1"
        state="running"
        results={{ ...BASE, outcome: "sign_in_required", sign_in_required: true, recorded: false }}
        prUrl={null}
        workspaceHost="ws.example.com"
      />
    );
    const alert = screen.getByRole("status");
    expect(alert.textContent).toContain("Sign in with secure code to continue");
    fireEvent.click(screen.getByRole("button", { name: "Sign in with secure code" }));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("shows a running run as in progress without inventing a result", () => {
    render(
      <RunResults
        runId="run_1"
        state="running"
        target="sandbox"
        results={{ ...BASE, outcome: "in_progress", recorded: false, summary: null, result_status: null }}
        prUrl={null}
        workspaceHost="ws.example.com"
      />
    );
    expect(screen.getByText("Running in a guarded Sandbox")).toBeTruthy();
    expect(screen.queryByText(/result\.json/)).toBeNull();
  });

  it("labels queued and in-app runs truthfully", () => {
    const { rerender } = render(
      <RunResults
        runId="run_q"
        state="queued"
        target="sandbox"
        results={{ ...BASE, outcome: "queued", recorded: false, summary: null, result_status: null }}
        prUrl={null}
        workspaceHost="ws.example.com"
      />
    );
    expect(screen.getByText("Queued for the 6-check Gate")).toBeTruthy();
    rerender(
      <RunResults
        runId="run_q"
        state="running"
        target="in_app"
        results={{ ...BASE, outcome: "in_progress", recorded: false, summary: null, result_status: null }}
        prUrl={null}
        workspaceHost="ws.example.com"
      />
    );
    expect(screen.getByText("Running")).toBeTruthy();
    expect(screen.queryByText("Running in a guarded Sandbox")).toBeNull();
  });

  it("does not close an already open sign-in panel, and refreshes a stale header", () => {
    const panel = document.createElement("div");
    panel.className = "codaf-sc-panel";
    const trigger = document.createElement("button");
    trigger.dataset.testid = "secure-code-sign-in";
    const onClick = vi.fn();
    trigger.addEventListener("click", onClick);
    document.body.append(trigger, panel);
    render(
      <RunResults
        runId="run_1"
        state="running"
        target="sandbox"
        results={{ ...BASE, outcome: "sign_in_required", sign_in_required: true, recorded: false }}
        prUrl={null}
        workspaceHost="ws.example.com"
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Sign in with secure code" }));
    expect(onClick).not.toHaveBeenCalled();
    panel.remove();
    trigger.remove();
    const onVisible = vi.fn();
    document.addEventListener("visibilitychange", onVisible);
    fireEvent.click(screen.getByRole("button", { name: "Sign in with secure code" }));
    expect(onVisible).toHaveBeenCalledTimes(1);
    document.removeEventListener("visibilitychange", onVisible);
  });
});
