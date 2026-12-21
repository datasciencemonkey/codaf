import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fakeRunView } from "../api/fake/runView.fake";
import type { RunView } from "../api/types";
import { useRunAnnouncer } from "./useFloorRuns";

// Floorplan spec §4.2 (#228): the polite live region says each change the Floor animates.

describe("useRunAnnouncer", () => {
  it("says a run is added only the first time this session sees it", () => {
    const old = fakeRunView({ run_id: "run_03", seq: 3, state: "in_review" });
    const now = fakeRunView({ run_id: "run_08", seq: 8, state: "running" });
    const { result, rerender } = renderHook(({ runs }: { runs: RunView[] }) => useRunAnnouncer(runs), {
      initialProps: { runs: [now, old] },
    });
    // The old shipped run drops off the server's page, then comes back: it was never added
    rerender({ runs: [now] });
    rerender({ runs: [now, old] });
    expect(result.current).toBe("");
    rerender({ runs: [now, old, fakeRunView({ run_id: "run_11", seq: 11, state: "queued", repo: "acme/share" })] });
    expect(result.current).toBe("Run 11 added for acme/share.");
  });
});
