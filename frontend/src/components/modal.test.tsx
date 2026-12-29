import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Overlay } from "../floor/Overlay";
import { CommandPalette } from "./CommandPalette";

// What every dialog of both apps shares (#503): `useModal` under `Overlay` and the command palette.
// jsdom gives inert no effect, so these look at who has it; the CUJs press Tab in real Chrome.

const inert = (el: Element) => el.closest("[inert]") !== null;
const dialog = (name: string) => screen.getByRole("dialog", { name });
const button = (name: string) => screen.getByRole("button", { name });
const escape = (at: Element | Document = document.activeElement ?? document) => fireEvent.keyDown(at, { key: "Escape" });
/** A press as a browser does it: the focus goes to the button first. */
const press = (name: string) => {
  const it = button(name);
  act(() => it.focus());
  fireEvent.click(it);
};

let ran: string[] = [];
function Page({ opener = true, start = null }: { opener?: boolean; start?: string | null }) {
  const [open, setOpen] = useState<string | null>(start);
  const [second, setSecond] = useState(false);
  const [palette, setPalette] = useState(false);
  return (
    <main>
      {opener && <button onClick={() => setOpen("first")}>Open first</button>}
      <button onClick={() => setPalette(true)}>Open palette</button>
      <input aria-label="On the page" />
      <Overlay open={open === "first"} kind="sheet" title="First" onClose={() => setOpen(null)}>
        <button onClick={() => setOpen("other")}>Go to other</button>
        {opener && <button onClick={() => setSecond(true)}>Open second</button>}
        <button onClick={() => setPalette(true)}>Palette from first</button>
        <button onKeyDown={(e) => e.key === "Escape" && e.stopPropagation()}>Steps back</button>
        <button disabled>Not now</button>
      </Overlay>
      <Overlay open={open === "other"} kind="popover" title="Other" onClose={() => setOpen(null)}>words</Overlay>
      <Overlay open={second} kind="sheet" title="Second" onClose={() => setSecond(false)}>words</Overlay>
      <CommandPalette
        open={palette}
        onClose={() => setPalette(false)}
        commands={[
          { id: "a", group: "Go to", label: "Write", run: () => {
            ran.push(inert(screen.getByLabelText("On the page")) ? "while inert" : "on a free page");
            screen.getByLabelText("On the page").focus();
          } },
          { id: "b", group: "Go to", label: "To first", run: () => setOpen("first") },
        ]}
      />
    </main>
  );
}

beforeEach(() => void (ran = []));
afterEach(() => {
  cleanup();
  document.querySelectorAll("[data-stranger]").forEach((el) => el.remove());
});

describe("a dialog", () => {
  it("makes the page behind it inert, takes the focus, and gives both back on Escape", () => {
    const stranger = document.body.appendChild(document.createElement("div"));
    stranger.dataset.stranger = "";
    stranger.setAttribute("inert", "");
    render(<Page />);
    press("Open first");
    expect(inert(button("Open first"))).toBe(true);
    expect(inert(dialog("First"))).toBe(false);
    expect(document.activeElement).toBe(dialog("First"));
    escape();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(inert(button("Open first"))).toBe(false);
    expect(document.activeElement).toBe(button("Open first"));
    expect(stranger.hasAttribute("inert")).toBe(true); // what was inert before is not ours to free
  });

  it("sends Tab round at both ends, past what cannot take the focus", () => {
    render(<Page />);
    press("Open first");
    const [start, end] = document.querySelectorAll<HTMLElement>("[data-modal-edge]");
    act(() => end.focus());
    expect(document.activeElement).toBe(button("Close First"));
    act(() => start.focus());
    expect(document.activeElement).toBe(button("Steps back"));
  });

  it("closes the upper one only, and the lower one has the focus and the keys again", () => {
    render(<Page />);
    press("Open first");
    for (const [open, name] of [["Open second", "Second"], ["Palette from first", "Command Palette"]] as const) {
      press(open);
      expect([inert(dialog("First")), inert(dialog(name)), inert(button("Open first"))]).toEqual([true, false, true]);
      escape();
      expect(screen.queryByRole("dialog", { name })).toBeNull();
      expect([inert(dialog("First")), inert(button("Open first"))]).toEqual([false, true]);
      expect(document.activeElement).toBe(button(open));
    }
    escape();
    expect(document.activeElement).toBe(button("Open first"));
  });

  it("leaves Escape to a control inside that uses it", () => {
    render(<Page />);
    press("Open first");
    escape(button("Steps back"));
    expect(dialog("First")).toBeTruthy();
  });

  it("that gives way to another one hands on where the first came from", () => {
    render(<Page />);
    press("Open first");
    press("Go to other");
    expect(document.activeElement).toBe(dialog("Other"));
    expect(inert(button("Open first"))).toBe(true);
    escape();
    expect(document.activeElement).toBe(button("Open first"));
  });

  it("closes in peace when its opener is gone, or when it had none", () => {
    const { rerender, unmount } = render(<Page />);
    press("Open first");
    rerender(<Page opener={false} />);
    escape();
    expect(document.activeElement).toBe(document.body);
    expect(inert(button("Open palette"))).toBe(false);
    rerender(<Page />);
    press("Open first");
    press("Open second");
    rerender(<Page opener={false} />);
    escape();
    expect(document.activeElement).toBe(dialog("First")); // never on nothing while a dialog is open
    unmount();
    render(<Page start="first" />);
    escape();
    expect(inert(button("Open first"))).toBe(false);
  });

  it("that leaves with its screen frees the page", () => {
    const outside = render(<button>Outside</button>);
    const { unmount } = render(<Page start="first" />);
    expect(inert(outside.getByText("Outside"))).toBe(true);
    unmount();
    expect(inert(outside.getByText("Outside"))).toBe(false);
  });

  it("does not take the focus from something that has it by the time it closes", () => {
    const other = vi.fn();
    render(<Page />);
    press("Open first");
    act(() => screen.getByLabelText("On the page").focus()); // jsdom lets it, as a page's own code could
    screen.getByLabelText("On the page").addEventListener("blur", other);
    escape();
    expect(other).not.toHaveBeenCalled();
  });

  it("keeps the focus where closing puts it when the backdrop is pressed", () => {
    render(<Page />);
    press("Open first");
    expect(fireEvent.mouseDown(dialog("First").parentElement!)).toBe(false); // the press moves no focus
    expect(document.activeElement).toBe(button("Open first"));
  });
});

describe("the command palette", () => {
  it("is gone before its command runs, so the command can move the focus or open a dialog", () => {
    render(<Page />);
    press("Open palette");
    expect(document.activeElement).toBe(screen.getByLabelText("Filter commands"));
    fireEvent.click(within(dialog("Command Palette")).getByRole("option", { name: /Write/ }));
    expect(ran).toEqual(["on a free page"]);
    expect(document.activeElement).toBe(screen.getByLabelText("On the page"));
    press("Open palette");
    fireEvent.click(within(dialog("Command Palette")).getByRole("option", { name: /To first/ }));
    expect(document.activeElement).toBe(dialog("First"));
    escape();
    expect(document.activeElement).toBe(button("Open palette"));
  });
});
