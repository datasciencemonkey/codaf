import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FactoryCanvas3D } from "./FactoryCanvas3D";

const healthy = {
  workerPaused: false,
  authState: "RUNNING",
  githubLogin: "datasciencemonkey",
  runs: [{ run_id: "run-ask-cuj", target: "in_app", state: "awaiting_input" }],
};

describe("FactoryCanvas3D", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders the crisp SVG topology with real text labels when WebGL is unavailable", () => {
    // jsdom has no WebGL2: the component must never even ask a canvas for a context
    const getContext = vi.spyOn(HTMLCanvasElement.prototype, "getContext");
    const { container } = render(<FactoryCanvas3D {...healthy} />);

    const strip = screen.getByTestId("factory-topology");
    expect(strip.getAttribute("aria-label")).toBe("Factory topology");
    expect(strip.dataset.renderer).toBe("svg");
    expect(strip.dataset.flow).toBe("live");
    expect(getContext).not.toHaveBeenCalled();
    expect(container.querySelector("canvas")).toBeNull();

    // One drawn wire per branch plus the trunk; one glyph per node plus the hub
    expect(container.querySelectorAll("svg .codaf-fabric-wire")).toHaveLength(5);
    expect(container.querySelectorAll("svg .codaf-fabric-glyph")).toHaveLength(5);
    expect(container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");

    const nodes = within(screen.getByRole("list", { name: "Topology nodes" }));
    expect(nodes.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Control PlaneWorker active",
      "Genie OneConnected",
      "Unity GatewayConnected",
      "GitHubdatasciencemonkey",
      "run-ask-cujin_app · awaiting input",
    ]);
    expect(screen.getByTestId("fabric-node-run:run-ask-cuj").className).toContain("is-warn");
  });

  it("reflects a paused worker and unlinked services in the drawing and the labels", () => {
    const { container } = render(
      <FactoryCanvas3D {...healthy} workerPaused authState="EXPIRED" githubLogin={null} runs={[]} />
    );

    expect(screen.getByTestId("factory-topology").dataset.flow).toBe("paused");
    expect(screen.getByTestId("fabric-node-hub").textContent).toBe("Control PlaneWorker paused");
    expect(screen.getByTestId("fabric-node-genie").textContent).toBe(
      "Genie OneNeeds Databricks sign-in"
    );
    expect(screen.getByTestId("fabric-node-runs-idle").textContent).toBe(
      "No runs in flightSandboxes idle"
    );
    // Unlinked branches are drawn dashed
    expect(container.querySelectorAll("svg .codaf-fabric-wire.is-pending")).toHaveLength(4);
  });

  it("shows an offline worker on the hub and holds the flow at rest (#107)", () => {
    const { rerender } = render(<FactoryCanvas3D {...healthy} workerOnline={false} />);

    const hub = screen.getByTestId("fabric-node-hub");
    expect(hub.textContent).toBe("Control PlaneWorker offline");
    expect(hub.className).toContain("is-warn");
    // Work is not moving, so the strip rests (and warns its ring) just as it does for a pause
    expect(screen.getByTestId("factory-topology").dataset.flow).toBe("paused");

    rerender(<FactoryCanvas3D {...healthy} workerOnline={null} />);
    expect(screen.getByTestId("fabric-node-hub").textContent).toBe("Control PlaneWorker active");
    expect(screen.getByTestId("factory-topology").dataset.flow).toBe("live");
  });

  it("collapses to a one-line summary and hands the toggle back to its owner", () => {
    const onToggle = vi.fn();
    const { rerender, container } = render(
      <FactoryCanvas3D {...healthy} onToggleCollapsed={onToggle} />
    );

    const hide = screen.getByRole("button", { name: "Hide factory topology" });
    expect(hide.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(hide);
    expect(onToggle).toHaveBeenCalledTimes(1);

    rerender(<FactoryCanvas3D {...healthy} collapsed onToggleCollapsed={onToggle} />);
    expect(container.querySelector("svg.codaf-fabric-svg")).toBeNull();
    expect(screen.getByTestId("factory-topology").dataset.renderer).toBe("none");
    expect(screen.getByTestId("factory-topology-summary").textContent).toBe(
      "Factory topologyWorker active · 1 run in flight · Genie One, Unity Gateway and GitHub connected"
    );
    expect(
      screen.getByRole("button", { name: "Show factory topology" }).getAttribute("aria-expanded")
    ).toBe("false");
  });
});
