import { act, render, screen } from "@testing-library/react";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { CommandPalette, type PaletteCommand } from "../components/CommandPalette";
import { StepUpSheet } from "../components/StepUpSheet";
import { getGsap, loadGsap } from "./gsapMotion";

let reduceMotion = false;

/** Lands every tween on the overlay, firing the exit's onComplete inside React's act(). */
function finishTweens(...targets: Element[]): void {
  act(() => {
    getGsap()!
      .getTweensOf(targets)
      .forEach((tween) => tween.progress(1));
  });
}

const commands: PaletteCommand[] = [
  { id: "a", group: "View", label: "Attention Queue", run: () => undefined },
  { id: "b", group: "View", label: "Setup & Auth", run: () => undefined },
];

describe("overlay presence with a live motion runtime", () => {
  beforeAll(async () => {
    // A real browser has matchMedia; with it stubbed, GSAP loads and overlays animate in jsdom
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: reduceMotion && query.includes("prefers-reduced-motion"),
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    }));
    await loadGsap();
  });

  afterAll(() => {
    vi.unstubAllGlobals();
  });

  beforeEach(() => {
    reduceMotion = false;
  });

  it("keeps the Command Palette mounted but inert while its exit plays, then unmounts", () => {
    const { rerender } = render(<CommandPalette open onClose={() => undefined} commands={commands} />);
    const backdrop = screen.getByTestId("command-palette");
    const panel = backdrop.querySelector(".codaf-palette")!;

    // Entrance is in flight: only inline opacity/transform, and the dialog is interactive
    expect(panel.getAttribute("style")).toContain("opacity");
    expect(backdrop.hasAttribute("inert")).toBe(false);
    finishTweens(backdrop, panel, ...panel.querySelectorAll(".codaf-palette-item"));
    expect(panel.getAttribute("style") ?? "").toBe("");

    rerender(<CommandPalette open={false} onClose={() => undefined} commands={commands} />);
    // Still in the DOM for the exit, but it no longer takes focus, clicks or pointer hits
    expect(screen.getByTestId("command-palette")).toBe(backdrop);
    expect(backdrop.hasAttribute("inert")).toBe(true);
    expect(backdrop.style.pointerEvents).toBe("none");

    finishTweens(backdrop, panel);
    expect(screen.queryByTestId("command-palette")).toBeNull();
  });

  it("re-opening during the exit keeps the same dialog and makes it interactive again", () => {
    const { rerender } = render(<CommandPalette open onClose={() => undefined} commands={commands} />);
    const backdrop = screen.getByTestId("command-palette");
    const panel = backdrop.querySelector(".codaf-palette")!;
    finishTweens(backdrop, panel);

    rerender(<CommandPalette open={false} onClose={() => undefined} commands={commands} />);
    rerender(<CommandPalette open onClose={() => undefined} commands={commands} />);
    expect(screen.getByTestId("command-palette")).toBe(backdrop);
    expect(backdrop.hasAttribute("inert")).toBe(false);
    expect(backdrop.style.pointerEvents).toBe("");

    // The interrupted exit must not unmount the re-opened palette when the new reveal lands
    finishTweens(backdrop, panel, ...panel.querySelectorAll(".codaf-palette-item"));
    expect(screen.getByTestId("command-palette")).toBe(backdrop);
    expect(backdrop.style.opacity).toBe("");
  });

  it("holds the last passkey prompt on screen while the Step-Up sheet exits", () => {
    const state = { status: "waiting" as const, actionLabel: "Approve ticket #1" };
    const { rerender } = render(<StepUpSheet state={state} onDismiss={() => undefined} />);
    const sheet = screen.getByTestId("stepup-sheet");
    const card = sheet.querySelector(".codaf-stepup-card")!;
    finishTweens(sheet, card);

    rerender(<StepUpSheet state={null} onDismiss={() => undefined} />);
    expect(screen.getByTestId("stepup-sheet").textContent).toContain("Approve ticket #1");
    expect(sheet.hasAttribute("inert")).toBe(true);

    finishTweens(sheet, card);
    expect(screen.queryByTestId("stepup-sheet")).toBeNull();
  });

  it("closes overlays in the same render under prefers-reduced-motion", () => {
    reduceMotion = true;
    const { rerender } = render(<CommandPalette open onClose={() => undefined} commands={commands} />);
    const backdrop = screen.getByTestId("command-palette");
    // No reveal either: nothing was written inline
    expect(backdrop.querySelector(".codaf-palette")!.getAttribute("style")).toBeNull();

    rerender(<CommandPalette open={false} onClose={() => undefined} commands={commands} />);
    expect(screen.queryByTestId("command-palette")).toBeNull();
  });
});
