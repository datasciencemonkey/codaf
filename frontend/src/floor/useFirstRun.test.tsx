import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";
import { createFakeApi } from "../api/fake";
import { useSession } from "../state/useSession";
import { ApiProvider } from "../api/context";
import { useFirstRun } from "./useFirstRun";

it("reads nothing while paused, and the conversation once it is not (#378)", async () => {
  const api = createFakeApi("firstRun");
  const runs = await api.views.listRuns();
  const connections = await api.views.getConnections();
  const { result, rerender } = renderHook(
    ({ paused }) => {
      const session = useSession({ live: true });
      return { session, first: useFirstRun(session, { runs, runsFailed: false, pending: [], connections, paused }) };
    },
    { initialProps: { paused: true }, wrapper: ({ children }) => <ApiProvider api={api}>{children}</ApiProvider> }
  );
  await act(() => result.current.session.refreshAll());
  await waitFor(() => expect(result.current.session.loadState).toBe("ready"));
  // Its place is kept all the same: the tutorial is still the one on screen when it comes back
  expect(result.current.first.active).toBe(true);
  expect(api.fake.requests).not.toContain("GET /api/conversation");
  rerender({ paused: false });
  await waitFor(() => expect(api.fake.requests.filter((r) => r === "GET /api/conversation").length).toBe(1));
});
