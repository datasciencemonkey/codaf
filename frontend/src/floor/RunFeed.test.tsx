import { act, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { RunFeed } from "./RunFeed";
import { useRunEvents } from "./useRunEvents";

// Floorplan S1 (#209): a focused bay's activity, live from the contract's run stream
// (`/api/floor/runs/{id}/stream`, #220: `run_event` frames, then `run_end`). The backlog arrives
// first, then each new event as it happens; the run's end closes the stream; a dropped stream
// says "Reconnecting…" and reopens, and the replayed backlog adds nothing twice.

/** An EventSource whose events carry SSE ids, as the real stream's do (`id: <event_id>` / `f:<n>`). */
class StubSource {
  readyState = 1;
  onerror: (() => void) | null = null;
  onopen: (() => void) | null = null;
  private listeners = new Map<string, ((ev: MessageEvent) => void)[]>();
  addEventListener(type: string, fn: (ev: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  close() {
    this.readyState = 2;
  }
  emit(type: string, data: string, lastEventId: string) {
    for (const fn of this.listeners.get(type) ?? []) fn(new MessageEvent(type, { data, lastEventId }));
  }
}

function Feed({ runId }: { runId: string | null }) {
  return <RunFeed {...useRunEvents(runId)} />;
}

function renderFeed(api: FakeApi, runId: string | null = "run_08conn") {
  const view = render(
    <ApiProvider api={api}>
      <Feed runId={runId} />
    </ApiProvider>
  );
  return {
    ...view,
    rerenderWith: (id: string | null) =>
      view.rerender(
        <ApiProvider api={api}>
          <Feed runId={id} />
        </ApiProvider>
      ),
  };
}

const rows = () => [...document.querySelectorAll(".fp-feed-row")].map((r) => r.querySelector(".fp-feed-text")?.textContent);
const status = () => screen.getByRole("status").textContent;

describe("RunFeed", () => {
  afterEach(() => vi.useRealTimers());

  it("shows the backlog, then each new event live, until the run ends", async () => {
    const api = createFakeApi("runsInFlight");
    renderFeed(api);
    expect(status()).toBe("Connecting…");
    await act(async () => {});
    expect(api.fake.requests).toContain("STREAM /api/floor/runs/run_08conn/stream");
    expect(rows()).toEqual(["Sandbox pf-run-8 started", "$ git clone --depth 1 acme/connector", "Cloned; reading the repository"]);
    expect(status()).toBe("Live");
    expect(within(screen.getByRole("log", { name: "Activity" })).getAllByRole("listitem")).toHaveLength(3);

    await act(async () => api.fake.advance(3_000));
    expect(rows().at(-1)).toBe("$ pytest -q");

    // The run opens its pull request at 22 s: the stream ends with it
    await act(async () => api.fake.advance(19_000));
    expect(rows().at(-1)).toBe("Opened PR #42");
    expect(status()).toBe("Ended");
  });

  it("ends cleanly for a run that no longer exists", async () => {
    // The stream answers `run_end` with no state: an EventSource can't see a 404, it only retries
    renderFeed(createFakeApi("runsInFlight"), "run_gone");
    await act(async () => {});
    expect([status(), rows()]).toEqual(["Ended", []]);
    expect(screen.getByText("Nothing was recorded for this run.")).toBeTruthy();
  });

  it("reconnects without repeating itself, keeps distinct lines that read the same, and gives up on a dead stream", async () => {
    vi.useFakeTimers();
    const api = createFakeApi("runsInFlight");
    const opened: StubSource[] = [];
    api.views.openRunStream = () => {
      const source = new StubSource();
      opened.push(source);
      return source as unknown as EventSource;
    };
    const { rerenderWith } = renderFeed(api);
    const frame = (seq: number, kind: string, text: string) =>
      JSON.stringify({ seq, at: "2026-12-21T14:00:00Z", kind, text, guardrail: null });
    const line = frame(1, "heartbeat", "still here");
    const row = frame(7, "tool_call", "$ pytest -q");
    // Two events.jsonl lines that read the same are two events: the SSE id tells them apart
    await act(async () => {
      opened[0].emit("run_event", line, "f:1");
      opened[0].emit("run_event", line, "f:2");
      opened[0].emit("run_event", row, "");
    });
    expect(rows()).toEqual(["still here", "still here", "$ pytest -q"]);

    await act(async () => opened[0].onerror?.());
    expect([status(), opened[0].readyState]).toEqual(["Reconnecting…", 2]);
    await act(async () => vi.advanceTimersByTime(1_000));
    // The reopened stream replays from the start: nothing shows twice
    await act(async () => {
      opened[1].emit("run_event", line, "f:1");
      opened[1].emit("run_event", line, "f:2");
      opened[1].emit("run_event", row, "");
    });
    expect([rows().length, status()]).toEqual([3, "Live"]);

    // A stream that never opens again (a 404 or 401 looks the same to EventSource) stops trying
    for (const wait of [1_000, 2_000, 4_000, 8_000]) {
      await act(async () => opened.at(-1)!.onerror?.());
      await act(async () => vi.advanceTimersByTime(wait));
    }
    await act(async () => opened.at(-1)!.onerror?.());
    await act(async () => vi.advanceTimersByTime(60_000));
    expect([opened.length, status()]).toEqual([6, "Couldn't connect"]);

    rerenderWith(null);
    expect(opened.every((o) => o.readyState === 2)).toBe(true);
  });
});
