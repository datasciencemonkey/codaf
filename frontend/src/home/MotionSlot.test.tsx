import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MOTION_SLOTS, MotionSlot } from "./MotionSlot";

// Design spec §10: code-first. The Rive path is not wired (O-5), so a slot is its coded fallback.

describe("MotionSlot (§10)", () => {
  it("renders its coded fallback unchanged, marked with the slot it stands in for", () => {
    const { container } = render(
      <MotionSlot name="vertex" inputs={{ armed: true }}>
        <button type="submit" className="pf-vertex" aria-label="Launch the agent" />
      </MotionSlot>,
    );
    const button = container.querySelector("button")!;
    expect(container.children).toHaveLength(1);
    expect(button.className).toBe("pf-vertex");
    expect(button.dataset.motionSlot).toBe("vertex");
    // Nothing loads a runtime or a .riv file
    expect(container.querySelector("canvas")).toBeNull();
    expect(Object.keys(MOTION_SLOTS)).toEqual(["vertex", "signin-seal", "run-record"]);
  });
});
