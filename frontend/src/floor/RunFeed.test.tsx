import { act, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { RunFeed } from "./RunFeed";
import { useRunEvents } from "./useRunEvents";

// Floorplan S1 (#209): a focused bay's activity, live from `api.runs.openStream`. The backlog
// arrives first, then each new event as it happens; the run's end closes the stream; a dropped
// stream says "Reconnecting…" and reopens, and the replayed backlog adds nothing twice.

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

  it("reconnects a dropped stream without repeating what it already showed, and closes when unfocused", async () => {
    vi.useFakeTimers();
    const api = createFakeApi("runsInFlight");
    const opened: EventSource[] = [];
    const open = api.runs.openStream;
    api.runs.openStream = (id) => {
      const es = open(id)!;
      opened.push(es);
      return es;
    };
    const { rerenderWith } = renderFeed(api);
    await act(async () => {});
    expect(rows()).toHaveLength(3);

    await act(async () => (opened[0] as unknown as { fail(): void }).fail());
    expect(status()).toBe("Reconnecting…");
    expect(opened[0].readyState).toBe(2);
    await act(async () => vi.advanceTimersByTime(1_000));
    await act(async () => {});
    expect(opened).toHaveLength(2);
    expect(rows()).toHaveLength(3);
    expect(status()).toBe("Live");

    rerenderWith(null);
    expect(opened[1].readyState).toBe(2);
  });
});
