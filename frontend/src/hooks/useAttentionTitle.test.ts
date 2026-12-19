import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import {
  APP_TITLE,
  attentionTitle,
  countUrgentAttention,
  useAttentionTitle,
} from "./useAttentionTitle";

describe("attentionTitle", () => {
  it("prefixes the pending count only when something needs attention", () => {
    expect(APP_TITLE).toBe("PartyFact");
    expect(attentionTitle(0)).toBe("PartyFact");
    expect(attentionTitle(6)).toBe("(6) PartyFact");
  });
});

describe("countUrgentAttention (#113)", () => {
  it("counts everything waiting on the owner but not the informational Get started card", () => {
    expect(countUrgentAttention([])).toBe(0);
    expect(countUrgentAttention([{ kind: "getting_started" }])).toBe(0);
    expect(
      countUrgentAttention([
        { kind: "stale_heartbeat" },
        { kind: "awaiting_input" },
        { kind: "getting_started" },
        { kind: "ticket_approval" },
        { kind: "a_kind_from_a_newer_backend" },
      ])
    ).toBe(4);
  });

  it("counts an injection card only for the 24 h after its results were recorded (#175)", () => {
    // The judge already acted, so a card is news for a day; it stays listed for 7 days
    expect(
      countUrgentAttention([
        { kind: "injection", recent: true },
        { kind: "injection", recent: false },
        { kind: "injection" },
      ])
    ).toBe(1);
  });

  it("keeps a brand-new workstation's tab title free of a false (1) alarm", () => {
    expect(attentionTitle(countUrgentAttention([{ kind: "getting_started" }]))).toBe(APP_TITLE);
  });
});

describe("useAttentionTitle", () => {
  afterEach(() => {
    document.title = "";
  });

  it("tracks the pending count in the tab title and restores the base title on unmount", () => {
    document.title = APP_TITLE;
    const { rerender, unmount } = renderHook(({ count }) => useAttentionTitle(count), {
      initialProps: { count: 6 },
    });
    expect(document.title).toBe("(6) PartyFact");

    rerender({ count: 5 });
    expect(document.title).toBe("(5) PartyFact");

    rerender({ count: 0 });
    expect(document.title).toBe("PartyFact");

    rerender({ count: 2 });
    unmount();
    expect(document.title).toBe("PartyFact");
  });
});
