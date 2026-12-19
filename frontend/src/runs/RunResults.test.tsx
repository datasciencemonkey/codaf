import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RunResults, parseRunResults, type RunResultsData } from "./RunResults";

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
  sign_in_required: false,
  convenience_only: true,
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
    });
    const guard = screen.getByTestId("run-guardrails-run_1");
    expect(within(guard).getByText(/convenience copy from the run folder, not an audit record/i))
      .toBeTruthy();
    expect(within(guard).getByText("Hook denials (3)")).toBeTruthy();
    expect(within(guard).getByText("databricks apps delete codaf")).toBeTruthy();
    expect(within(guard).getByText("PartyFact protects its own app and data")).toBeTruthy();
    expect(within(guard).getByText("+ 2 more in the run folder")).toBeTruthy();
    expect(within(guard).getByText("Judge flags (1)")).toBeTruthy();
    expect(within(guard).getByText(/score 0\.99 · blocked/)).toBeTruthy();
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
