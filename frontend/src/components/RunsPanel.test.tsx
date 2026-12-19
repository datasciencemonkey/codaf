import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  RunsPanel,
  formatRelativeTime,
  formatTranscriptLine,
  parseSseTranscript,
  readEndState,
  type RunCardData,
  type RunsPanelProps,
  type RunTranscript,
} from "./RunsPanel";

const NOW = Date.parse("2026-12-16T12:00:00Z");
const minutesAgo = (m: number) => new Date(NOW - m * 60_000).toISOString();

/** HH:MM:SS of a timestamp in the runner's local zone, the way the transcript prints it. */
const clockOf = (iso: string) => {
  const d = new Date(iso);
  return [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
};

const FAILED: RunCardData = {
  run_id: "run-5-failed",
  factory_id: "codaf-demo",
  issue_number: 6,
  attempt: 2,
  target: "in_app",
  state: "failed",
  title: "Add Lakebase health metric",
  summary: "Bundle checker rejected .github/workflows/ci.yml change",
  report_json: { gate: { secret_scan: "FAILED" }, notes: "high-entropy string" },
  last_event_at: minutesAgo(5),
};

const REVIEW: RunCardData = {
  run_id: "run-7a-in-review",
  factory_id: "codaf-demo",
  issue_number: 3,
  attempt: 1,
  target: "sandbox",
  state: "in_review",
  title: "Wire pool min/max CU from env",
  summary: "PR opened and CI green; waiting for owner review.",
  pr_url: "https://github.com/datasciencemonkey/codaf/pull/94",
  ssh_command: "databricks sandbox ssh codaf-sbx-7a",
  last_event_at: minutesAgo(90),
};

const RUNNING: RunCardData = {
  run_id: "run-6-running",
  factory_id: "orphan-factory",
  issue_number: 4,
  attempt: 1,
  target: "sandbox",
  state: "running",
  title: null,
  summary: "should not be shown while running",
};

const FACTORIES = [{ factory_id: "codaf-demo", name: "CoDAF Demo Factory" }];

function renderPanel(overrides: Partial<RunsPanelProps> = {}) {
  const props: RunsPanelProps = {
    runs: [FAILED, REVIEW, RUNNING],
    factories: FACTORIES,
    workspaceHost: "ws.cloud.databricks.com",
    transcript: null,
    now: NOW,
    onViewTranscript: vi.fn(),
    onHideTranscript: vi.fn(),
    onCancelRun: vi.fn(),
    onRetryRun: vi.fn(),
    onOpenSsh: vi.fn(),
    ...overrides,
  };
  const utils = render(<RunsPanel {...props} />);
  return { ...utils, props };
}

const card = (runId: string) => screen.getByTestId(`run-${runId}`);

describe("RunsPanel run cards (#101)", () => {
  it("titles each card '<factory name> #N: <title>' and falls back to the id without a title", () => {
    renderPanel();
    expect(within(card(FAILED.run_id)).getByRole("heading").textContent).toBe(
      "CoDAF Demo Factory #6: Add Lakebase health metric"
    );
    expect(within(card(RUNNING.run_id)).getByRole("heading").textContent).toBe("orphan-factory #4");
    // Run id, target and attempt stay on the card for SSH / debugging
    const meta = card(FAILED.run_id).textContent ?? "";
    expect(meta).toContain("run-5-failed");
    expect(meta).toContain("in_app");
    expect(meta).toContain("attempt 2");
  });

  it("tones the state pill in the event display encoding (#161)", () => {
    // Landed solid, stopped amber, waiting on the owner dashed, in flight blue
    const WAITING = { ...RUNNING, run_id: "run-w", state: "awaiting_input" };
    renderPanel({ runs: [FAILED, REVIEW, RUNNING, WAITING] });
    const pill = (runId: string) => within(card(runId)).getByTestId("run-state");
    expect(pill(FAILED.run_id).textContent).toBe("failed");
    expect(pill(FAILED.run_id).className).toContain("is-stopped");
    expect(pill(REVIEW.run_id).textContent).toBe("in review");
    expect(pill(REVIEW.run_id).className).toContain("is-landed");
    expect(pill(RUNNING.run_id).className).toContain("is-info");
    expect(pill("run-w").className).toContain("is-drafted");
  });

  it("shows how long ago the run last moved, as a machine-readable <time>", () => {
    renderPanel();
    const time = card(FAILED.run_id).querySelector("time");
    expect(time?.textContent).toBe("5m ago");
    expect(time?.getAttribute("dateTime")).toBe(FAILED.last_event_at);
    expect(card(REVIEW.run_id).querySelector("time")?.textContent).toBe("1h ago");
    expect(card(RUNNING.run_id).querySelector("time")).toBeNull();
  });

  it("explains failed and needs_human runs in plain untrusted text and collapses the raw report", () => {
    const hostile = "<img src=x onerror=alert(1)> **bold** [phish](https://evil.example)";
    renderPanel({
      runs: [
        { ...FAILED, summary: hostile },
        { ...FAILED, run_id: "run-h", state: "needs_human", summary: "Gate check 4/6 failed" },
      ],
    });

    const reason = within(card(FAILED.run_id)).getByTestId(`run-summary-${FAILED.run_id}`);
    expect(reason.textContent).toContain(hostile);
    expect(card(FAILED.run_id).querySelector("img, strong, a[href*='evil']")).toBeNull();
    expect(within(card("run-h")).getByTestId("run-summary-run-h").textContent).toContain(
      "Gate check 4/6 failed"
    );

    const details = card(FAILED.run_id).querySelector("details");
    expect(details).not.toBeNull();
    expect(details!.open).toBe(false);
    expect(details!.querySelector("summary")?.textContent).toBe("Raw untrusted report");
    const pre = details!.querySelector("pre.codaf-code-pre");
    expect(pre?.getAttribute("data-testid")).toBe(`run-report-${FAILED.run_id}`);
    expect(JSON.parse(pre!.textContent ?? "")).toEqual(FAILED.report_json);
  });

  it("does not surface the summary on runs that have not stopped for a human", () => {
    renderPanel();
    expect(within(card(RUNNING.run_id)).queryByTestId(`run-summary-${RUNNING.run_id}`)).toBeNull();
    expect(card(RUNNING.run_id).textContent).not.toContain("should not be shown");
  });

  it("links an in_review run to its pull request only when the URL passes the allowlist", () => {
    renderPanel();
    const link = within(card(REVIEW.run_id)).getByRole("link", { name: "Open Pull Request ↗" });
    expect(link.getAttribute("href")).toBe(REVIEW.pr_url);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("never links a pull request that fails isAllowedOpenUrl or a run that is not in review", () => {
    for (const pr_url of [
      "https://evil.example/datasciencemonkey/codaf/pull/94",
      "http://github.com/datasciencemonkey/codaf/pull/94",
      "javascript:alert(1)",
      null,
    ]) {
      const { unmount } = renderPanel({ runs: [{ ...REVIEW, pr_url }] });
      expect(screen.queryByRole("link")).toBeNull();
      unmount();
    }
    renderPanel({ runs: [{ ...FAILED, pr_url: REVIEW.pr_url }] });
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("keeps the cancel, retry and sandbox SSH actions per state", () => {
    const { props } = renderPanel({ actionSuffix: " (Touch ID)" });
    fireEvent.click(within(card(FAILED.run_id)).getByRole("button", { name: "Retry Run (Touch ID)" }));
    expect(props.onRetryRun).toHaveBeenCalledWith(FAILED.run_id);
    fireEvent.click(
      within(card(RUNNING.run_id)).getByRole("button", { name: "Cancel Run (Touch ID)" })
    );
    expect(props.onCancelRun).toHaveBeenCalledWith(RUNNING.run_id);
    fireEvent.click(within(card(REVIEW.run_id)).getByRole("button", { name: "Open Sandbox SSH" }));
    expect(props.onOpenSsh).toHaveBeenCalledWith("databricks sandbox ssh codaf-sbx-7a");
    expect(within(card(REVIEW.run_id)).queryByRole("button", { name: /Cancel Run|Retry Run/ })).toBeNull();
  });
});

describe("RunsPanel inline transcript (#101)", () => {
  const at = minutesAgo(2);
  const LINES = [
    JSON.stringify({ type: "assistant", text: "Analyzing Lakebase schema..." }),
    JSON.stringify({
      event_id: 4,
      at,
      source: "worker",
      type: "run_launched",
      data: { message: "Gate passed 6/6" },
    }),
    "not json at all",
  ];

  const openOn = (runId: string, extra: Partial<RunTranscript> = {}): RunTranscript => ({
    runId,
    lines: LINES,
    live: true,
    ...extra,
  });

  it("offers View transcript, then Hide transcript on the run that is open", () => {
    const { props, rerender } = renderPanel();
    fireEvent.click(within(card(REVIEW.run_id)).getByRole("button", { name: "View transcript" }));
    expect(props.onViewTranscript).toHaveBeenCalledWith(REVIEW.run_id);

    rerender(<RunsPanel {...props} transcript={openOn(REVIEW.run_id)} />);
    const hide = within(card(REVIEW.run_id)).getByRole("button", { name: "Hide transcript" });
    expect(hide.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(hide);
    expect(props.onHideTranscript).toHaveBeenCalled();
    // Other cards still offer to open theirs
    expect(within(card(FAILED.run_id)).getByRole("button", { name: "View transcript" })).toBeTruthy();
  });

  it("renders the transcript inside the targeted run card, not at the bottom of the page", () => {
    renderPanel({ transcript: openOn(REVIEW.run_id) });
    const transcript = screen.getByTestId("run-sse-transcript");
    expect(card(REVIEW.run_id).contains(transcript)).toBe(true);
    expect(card(FAILED.run_id).contains(transcript)).toBe(false);
  });

  it("formats each SSE line as 'HH:MM:SS · type · text' with a raw fallback", () => {
    renderPanel({ transcript: openOn(REVIEW.run_id) });
    const rows = within(screen.getByTestId("run-sse-transcript"))
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(rows).toEqual([
      "assistant · Analyzing Lakebase schema...",
      `${clockOf(at)} · run_launched · Gate passed 6/6`,
      "not json at all",
    ]);
  });

  it("renders hostile transcript text strictly as text nodes", () => {
    const hostile = '<img src=x onerror="window.__x=1"><script>alert(1)</script>';
    const { container } = renderPanel({
      transcript: openOn(REVIEW.run_id, {
        lines: [JSON.stringify({ type: "assistant", text: hostile }), hostile],
      }),
    });
    const rows = within(screen.getByTestId("run-sse-transcript")).getAllByRole("listitem");
    expect(rows[0].textContent).toBe(`assistant · ${hostile}`);
    expect(rows[1].textContent).toBe(hostile);
    expect(container.querySelector("img, script")).toBeNull();
  });

  it("shows a Live chip while streaming and Ended (<state>) once the stream completes", () => {
    const { props, rerender } = renderPanel({ transcript: openOn(REVIEW.run_id) });
    const chip = () => within(screen.getByTestId("run-sse-transcript")).getByRole("status");
    expect(chip().textContent).toBe("Live");

    rerender(
      <RunsPanel {...props} transcript={openOn(REVIEW.run_id, { live: false, endState: "in_review" })} />
    );
    expect(chip().textContent).toBe("Ended (in_review)");

    rerender(<RunsPanel {...props} transcript={openOn(REVIEW.run_id, { live: false })} />);
    expect(chip().textContent).toBe("Disconnected");
  });

  it("shows a connecting placeholder before the first event arrives", () => {
    renderPanel({ transcript: openOn(REVIEW.run_id, { lines: [] }) });
    expect(screen.getByTestId("run-sse-transcript").textContent).toContain(
      "Connecting to the run stream…"
    );
  });

  it("follows the tail while live but stops once the user scrolls up", () => {
    const { props, rerender } = renderPanel({ transcript: openOn(REVIEW.run_id) });
    const log = screen.getByTestId("run-transcript-log");
    let scrollHeight = 900;
    Object.defineProperty(log, "scrollHeight", { configurable: true, get: () => scrollHeight });
    Object.defineProperty(log, "clientHeight", { configurable: true, get: () => 300 });

    const more = (n: number) =>
      openOn(REVIEW.run_id, {
        lines: [...LINES, ...Array.from({ length: n }, (_, i) => `line ${i}`)],
      });

    rerender(<RunsPanel {...props} transcript={more(1)} />);
    expect(log.scrollTop).toBe(900);

    // The user scrolls up to read: new lines must not yank them back down
    log.scrollTop = 100;
    fireEvent.scroll(log);
    scrollHeight = 1200;
    rerender(<RunsPanel {...props} transcript={more(2)} />);
    expect(log.scrollTop).toBe(100);

    // Back at the bottom, following resumes
    log.scrollTop = 900;
    fireEvent.scroll(log);
    scrollHeight = 1500;
    rerender(<RunsPanel {...props} transcript={more(3)} />);
    expect(log.scrollTop).toBe(1500);
  });

  it("still shows a transcript whose run is not in the listed runs", () => {
    renderPanel({ transcript: openOn("run-unlisted") });
    const transcript = screen.getByTestId("run-sse-transcript");
    expect(transcript.textContent).toContain("run-unlisted");
    expect(screen.queryByTestId("run-run-unlisted")).toBeNull();
  });
});

describe("RunsPanel Inspect Stream focus (#101)", () => {
  const scrollIntoView = vi.fn();

  beforeEach(() => {
    scrollIntoView.mockClear();
    Element.prototype.scrollIntoView = scrollIntoView;
  });

  afterEach(() => {
    // jsdom has no scrollIntoView; leave it undefined again for other suites
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it("scrolls the requested run card into view and focuses its heading", () => {
    renderPanel({
      transcript: { runId: REVIEW.run_id, lines: [], live: true },
      focusRequest: { runId: REVIEW.run_id, seq: 1 },
    });
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(scrollIntoView.mock.contexts[0]).toBe(card(REVIEW.run_id));
    // jsdom cannot animate, so reduced-motion rules apply and the jump is instant
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "auto", block: "nearest" });
    expect(document.activeElement).toBe(within(card(REVIEW.run_id)).getByRole("heading"));
  });

  it("re-runs for a repeated request on the same run but not on unrelated re-renders", () => {
    const { props, rerender } = renderPanel({ focusRequest: { runId: FAILED.run_id, seq: 1 } });
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    rerender(<RunsPanel {...props} runs={[...props.runs]} />);
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    rerender(<RunsPanel {...props} focusRequest={{ runId: FAILED.run_id, seq: 2 }} />);
    expect(scrollIntoView).toHaveBeenCalledTimes(2);
  });

  it("marks the card whose transcript is open so the landing spot is obvious", () => {
    renderPanel({ transcript: { runId: FAILED.run_id, lines: [], live: true } });
    expect(card(FAILED.run_id).className).toContain("is-active");
    expect(card(REVIEW.run_id).className).not.toContain("is-active");
  });
});

describe("run triage helpers (#101)", () => {
  it("formats relative times compactly and tolerates bad input", () => {
    expect(formatRelativeTime(minutesAgo(0.2), NOW)).toBe("just now");
    expect(formatRelativeTime(minutesAgo(1), NOW)).toBe("1m ago");
    expect(formatRelativeTime(minutesAgo(59), NOW)).toBe("59m ago");
    expect(formatRelativeTime(minutesAgo(61), NOW)).toBe("1h ago");
    expect(formatRelativeTime(minutesAgo(60 * 49), NOW)).toBe("2d ago");
    // Clock skew: a timestamp slightly in the future still reads as now
    expect(formatRelativeTime(new Date(NOW + 30_000).toISOString(), NOW)).toBe("just now");
    expect(formatRelativeTime("not-a-date", NOW)).toBeNull();
    expect(formatRelativeTime(null, NOW)).toBeNull();
  });

  it("reads text from the event shapes the run stream emits", () => {
    const at = "2026-12-16T09:05:07";
    expect(formatTranscriptLine(JSON.stringify({ type: "result", result: "Done", ts: at }))).toEqual({
      time: clockOf(at),
      type: "result",
      text: "Done",
    });
    expect(formatTranscriptLine(JSON.stringify({ type: "tool", command: "pytest -q" }))).toEqual({
      time: null,
      type: "tool",
      text: "$ pytest -q",
    });
    expect(
      formatTranscriptLine(
        JSON.stringify({
          type: "assistant",
          message: { content: [{ type: "text", text: "Part one" }, { type: "text", text: "two" }] },
        })
      ).text
    ).toBe("Part one two");
    expect(formatTranscriptLine(JSON.stringify({ type: "event", value: [1, 2] })).text).toBe("[1,2]");
    // DB events with an empty data payload keep just the type
    expect(
      formatTranscriptLine(JSON.stringify({ event_id: 9, type: "owner_input_answered", data: {} }))
    ).toEqual({ time: null, type: "owner_input_answered", text: "" });
    // Unknown leftovers are shown compactly rather than dropped
    expect(formatTranscriptLine(JSON.stringify({ type: "tool_use", name: "Bash", id: 3 })).text).toBe(
      '{"name":"Bash","id":3}'
    );
  });

  it("falls back to the raw line for anything that is not a typed JSON object", () => {
    for (const raw of ["plain text", "[1,2,3]", '"just a string"', '{"no_type": true}', "null"]) {
      expect(formatTranscriptLine(raw)).toEqual({ time: null, type: null, text: raw });
    }
  });

  it("parses a buffered SSE body into run_event payloads and the end state", () => {
    const body = [
      ": keepalive",
      "",
      "id: f:1",
      "event: run_event",
      'data: {"type":"assistant","text":"hi"}',
      "",
      "id: 4",
      "event: run_event",
      'data: {"event_id":4,"type":"run_launched","data":{}}',
      "",
      "event: end",
      'data: {"run_id":"r1","state":"failed"}',
      "",
    ].join("\n");
    expect(parseSseTranscript(body)).toEqual({
      lines: ['{"type":"assistant","text":"hi"}', '{"event_id":4,"type":"run_launched","data":{}}'],
      endState: "failed",
    });
    expect(parseSseTranscript("")).toEqual({ lines: [], endState: null });
  });

  it("reads the end state defensively", () => {
    expect(readEndState('{"run_id":"r1","state":"in_review"}')).toBe("in_review");
    for (const bad of ["", "not json", "[]", '{"state":7}', '{"state":""}', "null"]) {
      expect(readEndState(bad)).toBeNull();
    }
  });
});

describe("RunsPanel run results (#145)", () => {
  const RESULTS = {
    outcome: "pr_opened",
    recorded: true,
    result_status: "ok",
    summary: "Bumped VALUE.",
    reason: null,
    failure_reason: null,
    hook_denials: [],
    hook_denials_total: 0,
    judge_flags: [],
    judge_flags_total: 0,
    sign_in_required: false,
    convenience_only: true,
  };

  it("mounts the results view in a card whose run carries results", () => {
    renderPanel({ runs: [{ ...REVIEW, results: RESULTS }] });
    const box = within(card(REVIEW.run_id)).getByTestId(`run-results-${REVIEW.run_id}`);
    expect(within(box).getByText("Pull request opened")).toBeTruthy();
    // One PR link per card: the results view owns it
    const links = within(card(REVIEW.run_id)).getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual(["Open pull request #94 ↗"]);
  });

  it("lets the results view explain a failure instead of the legacy reason block", () => {
    renderPanel({
      runs: [{ ...FAILED, results: { ...RESULTS, outcome: "failed", reason: FAILED.summary } }],
    });
    const c = card(FAILED.run_id);
    expect(within(c).queryByTestId(`run-summary-${FAILED.run_id}`)).toBeNull();
    expect(within(c).getByText("Run failed")).toBeTruthy();
    expect(within(c).getByText(FAILED.summary!)).toBeTruthy();
    expect(within(c).getByRole("button", { name: "Retry Run" })).toBeTruthy();
  });

  it("keeps the legacy card when results are missing or malformed", () => {
    renderPanel({ runs: [{ ...FAILED, results: { outcome: 7 } }] });
    expect(within(card(FAILED.run_id)).getByTestId(`run-summary-${FAILED.run_id}`)).toBeTruthy();
    expect(screen.queryByTestId(`run-results-${FAILED.run_id}`)).toBeNull();
  });
});
