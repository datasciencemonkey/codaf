import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AgentComposer } from "./AgentComposer";

// Floorplan S2 (#210, spec §6.3): one composer, "Message to the agent", Send / Sending….

const box = () => screen.getByRole("textbox", { name: "Message to the agent" }) as HTMLTextAreaElement;

describe("AgentComposer", () => {
  it("sends on Enter or Send, keeps a new line on Shift+Enter, and clears only once sent", async () => {
    const onSend = vi.fn(async () => true);
    const onType = vi.fn();
    render(<AgentComposer busy={false} notReadyReason={null} onSend={onSend} onType={onType} />);
    expect(box().placeholder).toBe("Tell the agent what to validate…");

    fireEvent.change(box(), { target: { value: "validate acme/connector: check the User-Agent" } });
    expect(onType).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(box(), { key: "Enter", shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();
    await act(async () => void fireEvent.keyDown(box(), { key: "Enter" }));
    expect(onSend).toHaveBeenCalledWith("validate acme/connector: check the User-Agent");
    expect(box().value).toBe("");

    // A message the panel could not send stays in the box
    onSend.mockResolvedValueOnce(false);
    fireEvent.change(box(), { target: { value: "hello" } });
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: "Send" })));
    expect(box().value).toBe("hello");
  });

  it("waits for the turn in flight, and for an agent that isn't ready, without blocking typing", () => {
    const onSend = vi.fn(async () => true);
    const { rerender } = render(<AgentComposer busy notReadyReason={null} onSend={onSend} />);
    fireEvent.change(box(), { target: { value: "next question" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "Sending…" }) as HTMLButtonElement).disabled).toBe(true);
    expect(box().value).toBe("next question");

    // A follow-up a reply offers lands in the field for the owner to read and send, never on its own
    rerender(<AgentComposer busy={false} notReadyReason={null} onSend={onSend} prefill={{ text: "show the failing test", key: 1 }} />);
    expect(box().value).toBe("show the failing test");
    expect(document.activeElement).toBe(box());
    expect(onSend).not.toHaveBeenCalled();

    rerender(<AgentComposer busy={false} notReadyReason="The agent isn't set up on this install." onSend={onSend} />);
    expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(true);
    expect(box().getAttribute("aria-describedby")).toBeTruthy();
    expect(screen.getByText("The agent isn't set up on this install.")).toBeTruthy();
  });
});
