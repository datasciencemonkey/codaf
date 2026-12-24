import type { ITerminalOptions } from "@xterm/xterm";

/**
 * The worker's screen in the browser (design 2026-12-23 must-have 11, R3 §5.7): xterm 6 on its
 * DOM renderer, with no addon at all, hardened for untrusted bytes. View-only takes no input and,
 * with `disableStdin`, sends none of the terminal's own answers (DA, CPR, OSC 10/11) either, so a
 * hostile query can't make the viewer type into the pane. The relay drops input as well. Only
 * Take control (#350) turns input on, for its grant: then the owner's keys go to the pane, and
 * the terminal's own answers are dropped before they are sent (`isTerminalAnswer`) and again by
 * the relay (tmux already gave them). The keyboard is never trapped (`screenKey`).
 */
export interface TerminalScreen {
  write(bytes: Uint8Array): void;
  /** Clear for a fresh seed (a new attach, a reseed). */
  reset(): void;
  /** The pane's size: the screen draws at it, never the other way round (viewers send no resize). */
  resize(cols: number, rows: number): void;
  /** Scale the font so the pane's columns fill `width` px (the phone's scaled view). */
  fit(width: number): void;
  /** Take control (#350): the owner's keys, one call per xterm `onData`; null: view-only again. */
  input(onData: ((data: string) => void) | null): void;
  /** Put the keyboard on the screen. */
  focus(): void;
  dispose(): void;
}

export interface ScreenSetup {
  cols: number;
  rows: number;
  /** A link the owner clicked in the screen, already checked to be http(s). */
  onLink(url: URL): void;
  /** In control, the owner pressed the key that leaves the screen (`screenKey`: F6). */
  onLeave?(): void;
}

/**
 * Who a key pressed in the screen is for (WCAG 2.1.2, no keyboard trap). Watching, Tab, Shift+Tab
 * and Escape are the page's (move on, close the panel); in control they are the worker's (Claude's
 * completion, its mode switch, the interrupt), so F6 is kept back to leave the screen: the panel
 * moves the keyboard to Hand back. The rest goes to the terminal.
 */
export function screenKey(e: Pick<KeyboardEvent, "type" | "key" | "shiftKey">, typing: boolean): "page" | "leave" | "terminal" {
  if (typing) return e.key === "F6" ? (e.type === "keydown" ? "leave" : "page") : "terminal";
  return e.key === "Tab" || e.key === "Escape" ? "page" : "terminal";
}

export type ScreenFactory = (host: HTMLElement, setup: ScreenSetup) => Promise<TerminalScreen>;

/** An http or https URL, else null: `javascript:`, `data:`, `file:` and the rest are never links. */
export function terminalLink(uri: string): URL | null {
  try {
    const url = new URL(uri);
    return url.protocol === "https:" || url.protocol === "http:" ? url : null;
  } catch {
    return null;
  }
}

/** The pane's colours on the console tokens (`--console-*`, the same in both themes). */
const THEME = {
  background: "#0b2026",
  foreground: "#f9f7f4",
  cursor: "#9fb1b8",
  cursorAccent: "#0b2026",
  selectionBackground: "rgba(159, 177, 184, 0.35)",
  // ANSI colours lifted to read on Navy (xterm's defaults put blue under 3.5:1 there)
  black: "#1b3139",
  red: "#ff7a66",
  green: "#2dbe8a",
  yellow: "#ffab00",
  blue: "#6bb6ec",
  magenta: "#d7a5f0",
  cyan: "#5fd3e0",
  white: "#c2ccd0",
  brightBlack: "#7d939b",
  brightRed: "#ff8f87",
  brightGreen: "#5fd8a8",
  brightYellow: "#ffc94d",
  brightBlue: "#9ccff5",
  brightMagenta: "#e8c4f7",
  brightCyan: "#8ee6ef",
  brightWhite: "#ffffff",
};

/** xterm's options for a view-only screen of untrusted output. */
export function screenOptions(onLink: (url: URL) => void): ITerminalOptions {
  return {
    disableStdin: true,
    allowProposedApi: false,
    // No window reports or moves (CSI t): the defaults, stated
    windowOptions: {},
    scrollback: 2000,
    cursorBlink: false,
    fontFamily: '"DM Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    fontSize: 13,
    lineHeight: 1.15,
    theme: THEME,
    // OSC 8 links: http(s) only, and the panel shows the real host before anything opens
    linkHandler: {
      allowNonHttpProtocols: false,
      activate: (_event, uri) => {
        const url = terminalLink(uri);
        if (url) onLink(url);
      },
    },
  };
}

/** The real screen, loaded on first use so xterm stays out of the Floor's own chunk. */
export const loadXtermScreen: ScreenFactory = async (host, setup) => (await import("./terminalXterm")).createXtermScreen(host, setup);
