import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DeviceFlowView } from "../api/views";
import { DeviceCodeCard, type DeviceCodeCardProps } from "./DeviceCodeCard";

// Floorplan S3 (#211): one card per sign-in. The device-code moment: a big code, one-click copy,
// "Open … ↗", a clear waiting step, the expiry, and the success reveal.

const GITHUB_FLOW: DeviceFlowView = {
  flow_id: "gh_flow_1",
  user_code: "C461-CF3C",
  verification_uri: "https://github.com/login/device",
  expires_at: "2026-12-21T14:15:00.000Z",
  step: "waiting",
  error: null,
};

function card(props: Partial<DeviceCodeCardProps> = {}): DeviceCodeCardProps {
  return {
    provider: "github",
    title: "GitHub",
    site: "GitHub",
    mark: "pending",
    lines: ["Not connected"],
    flow: GITHUB_FLOW,
    primary: null,
    secondary: null,
    error: null,
    confirming: false,
    onCancel: vi.fn(),
    allowedHosts: ["github.com", "partner.cloud.databricks.com"],
    ...props,
  };
}

describe("DeviceCodeCard", () => {
  let writeText: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    writeText = vi.fn(() => Promise.resolve());
    Object.assign(navigator, { clipboard: { writeText } });
  });
  afterEach(() => vi.useRealTimers());

  it("puts the code first, copies it in one click, and opens GitHub (copying too) while it waits", async () => {
    render(<DeviceCodeCard {...card()} />);
    const steps = screen.getByRole("list", { name: "Connect GitHub" });
    expect(within(steps).getByText("C461-CF3C").className).toContain("fp-dcc-code");
    expect(within(steps).getByText("Waiting for you to approve on GitHub.")).toBeTruthy();
    expect(screen.getByText(/^Code expires at/).textContent).toMatch(/^Code expires at \d\d:\d\d\.$/);

    const copy = screen.getByRole("button", { name: "Copy the code C461-CF3C" });
    await act(async () => fireEvent.click(copy));
    expect(writeText).toHaveBeenCalledWith("C461-CF3C");
    expect(copy.textContent).toBe("Copied");
    expect(copy.closest("li")?.dataset.done).toBe("true");
    await act(async () => vi.advanceTimersByTime(2_000));
    expect(copy.textContent).toBe("Copy");

    const open = screen.getByRole("link", { name: "Open GitHub" });
    expect([open.getAttribute("href"), open.getAttribute("target"), open.getAttribute("rel")]).toEqual([
      "https://github.com/login/device",
      "_blank",
      "noopener noreferrer",
    ]);
    expect(screen.getByText("github.com/login/device")).toBeTruthy();
    await act(async () => fireEvent.click(open));
    expect(writeText).toHaveBeenCalledTimes(2);
    expect(open.closest("li")?.dataset.done).toBe("true");
  });

  it("never links to a host off the allow-list: the address is plain text", () => {
    render(<DeviceCodeCard {...card({ flow: { ...GITHUB_FLOW, verification_uri: "https://evil.example/device" } })} />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("evil.example/device")).toBeTruthy();
  });

  it("takes the Databricks confirmation code once the owner has opened Databricks", async () => {
    const onConfirm = vi.fn();
    const flow = { ...GITHUB_FLOW, step: "enter_confirmation" as const, user_code: "QWRT-7XKD", verification_uri: "https://partner.cloud.databricks.com/oidc/v1/device" };
    const { rerender } = render(
      <DeviceCodeCard {...card({ provider: "databricks", title: "Databricks", site: "Databricks", flow, onConfirm })} />
    );
    await act(async () => fireEvent.click(screen.getByRole("link", { name: "Open Databricks" })));
    const input = screen.getByLabelText("Enter the confirmation code");
    expect(document.activeElement).toBe(input);
    fireEvent.change(input, { target: { value: "AB12-CD34" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(onConfirm).toHaveBeenCalledWith("AB12-CD34");

    rerender(
      <DeviceCodeCard
        {...card({ provider: "databricks", title: "Databricks", site: "Databricks", flow, onConfirm, confirming: true, error: "That code didn't match. 2 tries left." })}
      />
    );
    expect((screen.getByRole("button", { name: "Confirming…" }) as HTMLButtonElement).disabled).toBe(true);
    // A confirmation already on its way can't be thrown away by Cancel
    expect((screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("That code didn't match. 2 tries left.")).toBeTruthy();
  });

  it("reveals a connection made here once: the steps go, the dot fills, the new status draws in", () => {
    const { container, rerender } = render(<DeviceCodeCard {...card()} />);
    const section = container.querySelector("section.fp-dcc") as HTMLElement;
    expect(section.dataset.just).toBeUndefined();
    rerender(<DeviceCodeCard {...card({ mark: "on", flow: null, lines: ["Connected as partner-dev"] })} />);
    expect(screen.queryByRole("list")).toBeNull();
    expect([section.dataset.mark, section.dataset.just]).toEqual(["on", "connected"]);
    expect(screen.getByText("Connected as partner-dev")).toBeTruthy();
    fireEvent.animationEnd(section.querySelector(".fp-dcc-status") as HTMLElement);
    expect(section.dataset.just).toBeUndefined();

    // Already connected when the card first draws: nothing to reveal
    const { container: again } = render(<DeviceCodeCard {...card({ mark: "on", flow: null, lines: ["Connected"] })} />);
    expect((again.querySelector("section.fp-dcc") as HTMLElement).dataset.just).toBeUndefined();
  });
});
