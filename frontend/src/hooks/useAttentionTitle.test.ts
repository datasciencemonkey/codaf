import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { APP_TITLE, attentionTitle, useAttentionTitle } from "./useAttentionTitle";

describe("attentionTitle", () => {
  it("prefixes the pending count only when something needs attention", () => {
    expect(APP_TITLE).toBe("CoDAF — CoDA Factory");
    expect(attentionTitle(0)).toBe("CoDAF — CoDA Factory");
    expect(attentionTitle(6)).toBe("(6) CoDAF — CoDA Factory");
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
    expect(document.title).toBe("(6) CoDAF — CoDA Factory");

    rerender({ count: 5 });
    expect(document.title).toBe("(5) CoDAF — CoDA Factory");

    rerender({ count: 0 });
    expect(document.title).toBe("CoDAF — CoDA Factory");

    rerender({ count: 2 });
    unmount();
    expect(document.title).toBe("CoDAF — CoDA Factory");
  });
});
