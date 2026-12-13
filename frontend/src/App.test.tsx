import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "./App";

describe("CoDAF Shell App", () => {
  it("renders CoDAF control plane shell heading and marketplace-safe status", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: /CoDAF/i })).toBeTruthy();
    expect(screen.getByText(/Control Plane Shell/i)).toBeTruthy();
  });
});
