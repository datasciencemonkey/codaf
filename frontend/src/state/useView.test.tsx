import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useView } from "./useView";

// #223 review: a write re-reads its view at once while a pinned-tab poll may already be in
// flight. A read that started earlier must never overwrite one that started later.

describe("useView", () => {
  it("never lets a read that started earlier overwrite a newer one", async () => {
    const pending: Array<(v: string) => void> = [];
    const read = () => new Promise<string>((resolve) => pending.push(resolve));
    const { result } = renderHook(() => useView(read, { poll: true }));

    const older = result.current.slice.poll!();
    const newer = result.current.slice.load();
    pending[1]("after the write");
    await act(async () => (await newer)());
    pending[0]("before the write");
    await act(async () => (await older)());

    expect(result.current.view).toBe("after the write");
  });
});
