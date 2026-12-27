import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HoldButton } from "./HoldButton";

// Floorplan S4 (#212, spec §2.8, §4.2 #9): allowing a blocked command is a 600 ms hold on the
// ring, with a two-step "Allow" → "Confirm allow" in place for every other way of pressing it
// (keyboard, assistive tech, reduced motion). Hold is never the only path.

function setReducedMotion(matches: boolean) {
  window.matchMedia = vi.fn().mockReturnValue({
    matches,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }) as unknown as typeof window.matchMedia;
}

function renderHold() {
  const onConfirm = vi.fn();
  render(<HoldButton label="Hold to allow" stepLabel="Allow" confirmLabel="Confirm allow" onConfirm={onConfirm} />);
  return { onConfirm, button: () => screen.getByRole("button") };
}

describe("HoldButton", () => {
  const original = window.matchMedia;
  beforeEach(() => {
    vi.useFakeTimers();
    setReducedMotion(false);
  });
  afterEach(() => {
    vi.useRealTimers();
    window.matchMedia = original;
  });

  it("confirms once when the pointer is held for the full 600 ms", () => {
    const { onConfirm, button } = renderHold();
    fireEvent.pointerDown(button(), { button: 0, pointerType: "mouse" });
    expect(button().dataset.holding).toBe("true");
    act(() => vi.advanceTimersByTime(599));
    expect(onConfirm).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    // The release and its click end the same gesture: they neither arm nor confirm again
    fireEvent.pointerUp(button());
    fireEvent.click(button(), { detail: 1 });
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(button().textContent).toContain("Hold to allow");
  });

  it("does not arm itself when the decision fails before the pointer is up (#379)", () => {
    const at = (busy: boolean) => <HoldButton label="Hold to send" stepLabel="Send" confirmLabel="Confirm send" onConfirm={() => {}} busy={busy} />;
    const view = render(at(false));
    const held = within(view.container).getByRole("button");
    fireEvent.pointerDown(held, { button: 0, pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(600));
    // Sent and refused at once: off, which takes the pointer and the focus away, and on again
    view.rerender(at(true));
    fireEvent.pointerLeave(held);
    fireEvent.blur(held);
    act(() => vi.advanceTimersByTime(100));
    view.rerender(at(false));
    fireEvent.pointerUp(held);
    fireEvent.click(held, { detail: 1 });
    expect(held.textContent).toBe("Hold to send");
    // The next press is its own
    act(() => vi.advanceTimersByTime(1));
    fireEvent.click(held, { detail: 1 });
    expect(held.textContent).toBe("Confirm send");
  });

  it("lets go without allowing when the pointer is released early, or the button turns off mid-hold", () => {
    const { onConfirm, button } = renderHold();
    fireEvent.pointerDown(button(), { button: 0, pointerType: "touch" });
    act(() => vi.advanceTimersByTime(400));
    fireEvent.pointerLeave(button());
    expect(button().dataset.holding).toBe("false");
    act(() => vi.advanceTimersByTime(1000));
    expect(onConfirm).not.toHaveBeenCalled();

    // Another decision on the card (Deny, tapped by a second finger) disables it: the hold ends
    const view = render(
      <HoldButton label="Hold" stepLabel="Allow" confirmLabel="Confirm" onConfirm={onConfirm} disabled={false} />
    );
    const other = within(view.container).getByRole("button");
    fireEvent.pointerDown(other, { button: 0, pointerType: "touch" });
    act(() => vi.advanceTimersByTime(300));
    view.rerender(<HoldButton label="Hold" stepLabel="Allow" confirmLabel="Confirm" onConfirm={onConfirm} disabled />);
    act(() => vi.advanceTimersByTime(1000));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(other.dataset.holding).toBe("false");
  });

  it("takes two presses from the keyboard: Allow, then Confirm allow; Escape steps back", () => {
    const { onConfirm, button } = renderHold();
    // A keyboard press is a click with no pointer behind it (detail 0)
    fireEvent.click(button(), { detail: 0 });
    expect(button().textContent).toContain("Confirm allow");
    expect(screen.getByRole("status").textContent).toBe("Press again to confirm.");
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.keyDown(button(), { key: "Escape" });
    expect(button().textContent).toContain("Hold to allow");

    fireEvent.click(button(), { detail: 0 });
    // Holding Enter down repeats the key: a repeat never counts as the second press
    expect(fireEvent.keyDown(button(), { key: "Enter", repeat: true })).toBe(false);
    fireEvent.click(button(), { detail: 0 });
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("under reduced motion offers Allow then Confirm allow, and a hold does nothing", () => {
    setReducedMotion(true);
    const { onConfirm, button } = renderHold();
    expect(button().textContent).toContain("Allow");
    expect(button().dataset.mode).toBe("two-step");
    fireEvent.pointerDown(button(), { button: 0, pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(1000));
    expect(onConfirm).not.toHaveBeenCalled();

    fireEvent.click(button(), { detail: 1 });
    expect(button().textContent).toContain("Confirm allow");
    fireEvent.click(button(), { detail: 1 });
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("never confirms on a double click", () => {
    const { onConfirm, button } = renderHold();
    fireEvent.click(button(), { detail: 1 });
    fireEvent.click(button(), { detail: 2 });
    expect(onConfirm).not.toHaveBeenCalled();
    expect(button().textContent).toContain("Confirm allow");
  });
});
