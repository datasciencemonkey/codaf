import { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { screenKey, screenOptions, type ScreenSetup, type TerminalScreen } from "./terminalScreen";

/**
 * The real screen (`terminalScreen.loadXtermScreen` imports this on first use): xterm 6 with the
 * hardened options and no addon. It draws at the pane's size and scales its font to the width it
 * has; it never resizes the pane. It takes the owner's keys only while `input` has a handler
 * (Take control, #350), and is deaf again the moment it is cleared.
 */

const MIN_FONT = 6;
const MAX_FONT = 14;
// Rounded down, so the columns never spill past the width they were fitted to
const font = (px: number) => Math.min(MAX_FONT, Math.max(MIN_FONT, Math.floor(px * 10) / 10));

export async function createXtermScreen(host: HTMLElement, setup: ScreenSetup): Promise<TerminalScreen> {
  const term = new Terminal({ ...screenOptions(setup.onLink), cols: setup.cols, rows: setup.rows });
  term.open(host);
  const drawn = () => host.querySelector<HTMLElement>(".xterm-screen")?.getBoundingClientRect().width ?? 0;
  let typing: { dispose(): void } | null = null;
  // false: xterm leaves the key alone, so the page acts on it (never a keyboard trap)
  term.attachCustomKeyEventHandler((e) => {
    const goes = screenKey(e, typing !== null);
    if (goes === "leave") {
      e.preventDefault();
      setup.onLeave?.();
    }
    return goes === "terminal";
  });
  return {
    write: (bytes) => term.write(bytes),
    reset: () => term.reset(),
    resize: (cols, rows) => term.resize(cols, rows),
    fit(width) {
      if (width <= 0) return;
      // DM Mono advances 0.6 em: a first guess, then corrected by the width xterm really drew
      const guess = font(width / (term.cols * 0.6));
      term.options.fontSize = guess;
      const actual = drawn();
      if (actual > 0) term.options.fontSize = font((guess * width) / actual);
    },
    input(onData) {
      typing?.dispose();
      typing = null;
      term.options.disableStdin = onData === null;
      if (onData) typing = term.onData(onData);
    },
    focus: () => term.focus(),
    dispose: () => {
      typing?.dispose();
      term.dispose();
    },
  };
}
