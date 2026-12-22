import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { createFakeApi } from "../api/fake";
import { useFloorStatsView } from "./useFloorStatsView";
import type { Session } from "./useSession";

describe("useFloorStatsView (#320)", () => {
  it("keeps a failed poll to itself: the chart says it could not read, the Floor does not go to Reconnecting", async () => {
    const api = createFakeApi("statusWeek");
    api.fake.world.failures["GET /api/floor/stats"] = { status: 503, body: { detail: "The run store is not answering." } };
    const { result } = renderHook(() => useFloorStatsView({ api } as unknown as Session));
    // The session's poll awaits every slice together: a rejection here would drop the runs' read too
    const commit = await result.current.slice.poll!();
    act(() => commit());
    expect([result.current.view, result.current.error?.status]).toEqual([null, 503]);
  });
});
