import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { handOffToAgent, useAgentReceiver, type AgentReceiver } from "./agentHandoff";

// The S6 ↔ S2 seam (#224): the first-run composer hands its text to whichever agent panel is
// mounted, which sends it through its own conversation.

function Panel({ receive }: { receive: AgentReceiver }) {
  useAgentReceiver(receive);
  return null;
}

describe("agentHandoff", () => {
  it("hands the text to the mounted panel, and to no one once it is gone", async () => {
    const receive = vi.fn<AgentReceiver>(async () => true);
    const { unmount } = render(<Panel receive={receive} />);
    await expect(handOffToAgent({ text: "validate acme/connector: check the User-Agent", from: null })).resolves.toBe(true);
    expect(receive).toHaveBeenCalledWith({ text: "validate acme/connector: check the User-Agent", from: null });

    unmount();
    await expect(handOffToAgent({ text: "hello", from: null })).resolves.toBe(false);
    expect(receive).toHaveBeenCalledTimes(1);
  });
});
