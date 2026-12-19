import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ThemeToggle } from "./ThemeToggle";

// One theme control for the workstation rail and the Home/Launch top bar (design spec O-6).

describe("ThemeToggle", () => {
  it("offers the opposite theme with the workstation's label, icon and test id", () => {
    const onToggle = vi.fn();
    const { rerender, container } = render(<ThemeToggle theme="light" onToggle={onToggle} />);
    const button = screen.getByTestId("theme-toggle");
    expect(button.getAttribute("type")).toBe("button");
    expect(button.getAttribute("aria-label")).toBe("Switch to dark theme");
    expect(button.getAttribute("title")).toBe("Switch to dark theme");
    expect(button.className).toBe("btn-icon");
    expect(container.querySelector("svg path")?.getAttribute("d")).toMatch(/^M12\.75 9\.8/);
    fireEvent.click(button);
    expect(onToggle).toHaveBeenCalledTimes(1);

    rerender(<ThemeToggle theme="dark" onToggle={onToggle} />);
    expect(button.getAttribute("aria-label")).toBe("Switch to light theme");
    expect(container.querySelector("svg circle")).toBeTruthy();
  });

  it("takes the host page's class", () => {
    render(<ThemeToggle theme="dark" onToggle={() => {}} className="pf-theme-toggle" />);
    expect(screen.getByTestId("theme-toggle").className).toBe("pf-theme-toggle");
  });
});
