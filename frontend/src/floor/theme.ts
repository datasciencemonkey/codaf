import { useCallback, useEffect, useState } from "react";

export type ThemeMode = "light" | "dark";

/** Where the owner's theme is kept (the key the retired workstation used, so it carries over). */
export const THEME_STORAGE_KEY = "codaf-theme";

function storedTheme(): ThemeMode | null {
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    return saved === "light" || saved === "dark" ? saved : null;
  } catch {
    return null;
  }
}

function systemTheme(): ThemeMode {
  if (typeof window.matchMedia !== "function") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** The stored theme, or the system preference when nothing is stored (design spec §5). */
export function initialPageTheme(): ThemeMode {
  if (typeof window === "undefined") return "light";
  return storedTheme() ?? systemTheme();
}

/**
 * The Floor's theme. It sets `data-theme` on <html> and stores the value under `codaf-theme`
 * whenever it changes, mount included, so a reload keeps the theme the owner was looking at.
 */
export function useThemeMode(): { theme: ThemeMode; toggleTheme: () => void } {
  const [theme, setTheme] = useState<ThemeMode>(initialPageTheme);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Storage unavailable: the attribute still switches
    }
  }, [theme]);

  const toggleTheme = useCallback(() => setTheme((t) => (t === "light" ? "dark" : "light")), []);
  return { theme, toggleTheme };
}
