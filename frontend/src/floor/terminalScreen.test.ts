import { describe, expect, it, vi } from "vitest";
import xtermSource from "./terminalXterm.ts?raw";
import { screenKey, screenOptions, terminalLink } from "./terminalScreen";

// The worker's screen is untrusted bytes (R3 §5.7, design must-have 11): the xterm that draws
// it takes no input, answers no query, opens only http(s) links and only after the owner sees
// the real host, and loads no addon (the image addon needs wasm-unsafe-eval; the clipboard addon
// turns an agent's OSC 52 into a clipboard write). The CSP stays as it is.

describe("the terminal's screen", () => {
  it("takes no input and answers no query: no proposed API, no window reports, a capped scrollback", () => {
    const opts = screenOptions(() => {});
    expect(opts).toMatchObject({ disableStdin: true, allowProposedApi: false, windowOptions: {} });
    expect(opts.linkHandler?.allowNonHttpProtocols).toBe(false);
    expect(opts.scrollback).toBeLessThanOrEqual(5000);
  });

  it("hands on only an http or https link, for the owner to open after seeing its real host", () => {
    expect(terminalLink("https://github.com/acme/connector/pull/9")?.host).toBe("github.com");
    expect(terminalLink("http://127.0.0.1:8080/x")?.href).toBe("http://127.0.0.1:8080/x");
    for (const bad of ["javascript:alert(1)", "data:text/html,<script>1</script>", "file:///etc/passwd", "/relative", "not a url", "vbscript:x"]) {
      expect(terminalLink(bad), bad).toBeNull();
    }
    const onLink = vi.fn();
    const activate = screenOptions(onLink).linkHandler!.activate;
    activate(new MouseEvent("click"), "javascript:alert(1)", { start: { x: 1, y: 1 }, end: { x: 1, y: 1 } });
    activate(new MouseEvent("click"), "https://evil.example/login", { start: { x: 1, y: 1 }, end: { x: 1, y: 1 } });
    expect(onLink.mock.calls.map(([url]) => (url as URL).href)).toEqual(["https://evil.example/login"]);
  });

  it("loads no xterm addon, and never wires the pane's title, bell or a paste", () => {
    expect(xtermSource).toMatch(/from "@xterm\/xterm"/);
    expect(xtermSource).not.toMatch(/@xterm\/addon-|onTitleChange|onBell|\.paste\(|loadAddon/);
  });

  it("never traps the keyboard: watching, Tab and Escape act as anywhere; in control, F6 leaves the screen", () => {
    const key = (k: string, over: Partial<KeyboardEvent> = {}) => ({ type: "keydown", key: k, shiftKey: false, ...over });
    for (const k of [key("Tab"), key("Tab", { shiftKey: true }), key("Escape")]) expect(screenKey(k, false), k.key).toBe("page");
    expect(screenKey(key("a"), false)).toBe("terminal");
    // In control Tab, Shift+Tab and Esc are the worker's (completion, modes, the interrupt)
    for (const k of [key("Tab"), key("Tab", { shiftKey: true }), key("Escape")]) expect(screenKey(k, true), k.key).toBe("terminal");
    expect(screenKey(key("F6"), true)).toBe("leave");
    expect(screenKey({ ...key("F6"), type: "keyup" }, true)).toBe("page");
  });
});
