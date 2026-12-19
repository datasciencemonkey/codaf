import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { initialPageTheme, THEME_STORAGE_KEY, useThemeMode } from "./theme";

// Design spec §5: Home and Launch read and write the workstation's `codaf-theme` key and
// `data-theme` attribute; with nothing stored they follow prefers-color-scheme.

function preferDark(dark: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(prefers-color-scheme: dark)" ? dark : false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

describe("page theme", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("uses the stored workstation theme over the system preference", () => {
    expect(THEME_STORAGE_KEY).toBe("codaf-theme");
    preferDark(true);
    window.localStorage.setItem("codaf-theme", "light");
    expect(initialPageTheme()).toBe("light");
    preferDark(false);
    window.localStorage.setItem("codaf-theme", "dark");
    expect(initialPageTheme()).toBe("dark");
  });

  it("follows prefers-color-scheme when nothing is stored", () => {
    preferDark(true);
    expect(initialPageTheme()).toBe("dark");
    preferDark(false);
    expect(initialPageTheme()).toBe("light");
  });

  it("ignores a stored value that is not a theme", () => {
    preferDark(true);
    window.localStorage.setItem("codaf-theme", "sepia");
    expect(initialPageTheme()).toBe("dark");
  });

  it("falls back to light without matchMedia or storage (jsdom, locked-down browsers)", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    expect(initialPageTheme()).toBe("light");
  });

  it("applies data-theme and stores it, the same as the workstation does on mount", () => {
    preferDark(true);
    const { result } = renderHook(() => useThemeMode());
    expect(result.current.theme).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    // Stored so the workstation opens in the same theme the owner just saw
    expect(window.localStorage.getItem("codaf-theme")).toBe("dark");
  });

  it("toggles both the attribute and the stored key", () => {
    window.localStorage.setItem("codaf-theme", "light");
    const { result } = renderHook(() => useThemeMode());
    act(() => result.current.toggleTheme());
    expect(result.current.theme).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.getItem("codaf-theme")).toBe("dark");
    act(() => result.current.toggleTheme());
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("codaf-theme")).toBe("light");
  });

  it("still toggles when storage writes fail", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    const { result } = renderHook(() => useThemeMode());
    act(() => result.current.toggleTheme());
    expect(document.documentElement.dataset.theme).toBe("dark");
  });
});
